"""A local stand-in for the API: no test reaches the network.

The fixtures in ``fixtures/`` are synthetic answers in the shape documented at
https://tailhex.com/docs/reference/ and https://tailhex.com/docs/errors/.
"""

from __future__ import annotations

import gzip
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
PREFIX = "/api/aircraft/v2"

Reply = Tuple[int, Dict[str, str], bytes]

PLAN_HEADERS = {
    "X-Tailhex-Plan": "free",
    "X-Tailhex-Limit-Per-Min": "20",
    "X-Tailhex-Quota-Month": "200000",
    "X-Tailhex-Used-Month": "1234",
}


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def reply(status: int = 200, body: Any = None, *, name: Optional[str] = None,
          headers: Optional[Dict[str, str]] = None, raw: Optional[bytes] = None,
          plan_headers: bool = True, compress: bool = False) -> Reply:
    if name is not None:
        body = fixture(name)
    data = raw if raw is not None else json.dumps(body).encode()
    h = {"Content-Type": "application/json"}
    if plan_headers:
        h.update(PLAN_HEADERS)
    h.update(headers or {})
    if compress:
        data = gzip.compress(data)
        h["Content-Encoding"] = "gzip"
    return status, h, data


class FakeApi:
    """Answers ``GET <path>`` with queued replies (the last one repeats) and records every request."""

    def __init__(self) -> None:
        self.routes: Dict[str, List[Reply]] = {}
        self.requests: List[Dict[str, Any]] = []
        self.origin = ""

    @property
    def url(self) -> str:
        return self.origin + PREFIX

    def add(self, path: str, *replies: Reply) -> None:
        self.routes.setdefault(PREFIX + path, []).extend(replies)

    def take(self, path: str) -> Reply:
        queue = self.routes.get(path)
        if not queue:
            return reply(404, {"msg": f"no fake route for {path}"}, plan_headers=False)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    @property
    def last(self) -> Dict[str, Any]:
        return self.requests[-1]

    @property
    def paths(self) -> List[str]:
        return [r["path"][len(PREFIX):] for r in self.requests]


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeApi]:
    for name in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                 "TAILHEX_API_KEY", "TAILHEX_BASE_URL", "TAILHEX_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    fake = FakeApi()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (http.server's name)
            fake.requests.append({"method": "GET", "path": self.path,
                                  "headers": {k.lower(): v for k, v in self.headers.items()}})
            status, headers, data = fake.take(self.path)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    fake.origin = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()

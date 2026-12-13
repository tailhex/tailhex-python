from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

import tailhex
from tailhex import cli

from conftest import FakeApi, fixture, reply

KEY = "th_cli_test_key_9f8e7d"


class Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def run(api: FakeApi, *argv: str, env: Optional[Dict[str, str]] = None, stdin: str = "",
        tmp: Optional[Path] = None, tty: bool = False, stdin_tty: bool = False) -> Tuple[int, str, str, List[float]]:
    base = {"TAILHEX_BASE_URL": api.url, "TAILHEX_API_KEY": KEY}
    if tmp is not None:
        base["TAILHEX_CONFIG_DIR"] = str(tmp / "cfg")
    base.update(env or {})
    out: io.StringIO = Tty() if tty else io.StringIO()
    err = io.StringIO()
    inp: io.StringIO = Tty(stdin) if stdin_tty else io.StringIO(stdin)
    waits: List[float] = []
    code = cli.main(list(argv), env={k: v for k, v in base.items() if v is not None}, stdout=out, stderr=err,
                    stdin=inp, sleep=waits.append)
    return code, out.getvalue(), err.getvalue(), waits


# ------------------------------------------------------------------ data

def test_near_table_nearest_first(api: FakeApi) -> None:
    api.add("/lat/40.6413/lon/-73.7781/dist/25", reply(name="near_jfk"))
    code, out, err, _ = run(api, "near", "40.6413", "-73.7781")
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0].startswith("3 aircraft within 25 nm of 40.6413, -73.7781 · data 2026-12-")
    assert lines[1].split() == ["HEX", "CALLSIGN", "REG", "TYPE", "ALT_FT", "GS_KT", "TRK", "DIST_NM", "DIR", "SEEN_S"]
    assert [ln.split()[0] for ln in lines[2:5]] == ["add376", "a1ecfd", "a33eb5"]
    assert lines[2].split() == ["add376", "JBU182", "N990JL", "A321", "0", "134", "211", "1.4", "66", "33"]
    assert lines[-1] == "plan free · 1,234 of 200,000 requests used this month"
    headers = api.last["headers"]
    assert headers["api-auth"] == KEY
    assert headers["user-agent"] == f"tailhex-cli/{tailhex.__version__} tailhex-python/{tailhex.__version__}"
    assert KEY not in out + err


def test_near_radius_and_json_is_the_raw_answer(api: FakeApi) -> None:
    api.add("/lat/33.9416/lon/-118.4085/dist/10", reply(name="near_jfk"))
    code, out, err, _ = run(api, "near", "33.9416", "-118.4085", "--radius", "10", "--json")
    assert code == 0 and err == ""
    assert out.count("\n") == 1 and json.loads(out) == fixture("near_jfk")


def test_wide_columns(api: FakeApi) -> None:
    api.add("/closest/33.9416/-118.4085/25", reply(name="owner"))
    code, out, _, _ = run(api, "closest", "33.9416", "-118.4085", "--wide")
    assert code == 0
    head, row = out.splitlines()[1], out.splitlines()[2]
    for col in ("LAT", "LON", "YEAR", "DESC", "OWNER", "SRC", "SQK"):
        assert col in head.split()
    assert "EXAMPLE FLIGHT SCHOOL LLC" in row and "CESSNA 172S" in row and "2004" in row


def test_flags_and_ground(api: FakeApi) -> None:
    api.add("/mil", reply(name="mil"))
    code, out, _, _ = run(api, "mil")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].startswith("2 aircraft flagged as military")
    assert "FLAGS" in lines[1].split()
    assert "ground" in lines[2] and lines[2].rstrip().endswith("mil")
    assert lines[3].rstrip().endswith("mil,general") and "7700" in lines[3]


@pytest.mark.parametrize("argv, path", [
    (["hex", "A33EB5"], "/hex/a33eb5"),
    (["hex", "a33eb5", "add376"], "/hex/a33eb5,add376"),
    (["callsign", "JBU182", "AAL2557"], "/callsign/JBU182,AAL2557"),
    (["reg", "N990JL"], "/registration/N990JL"),
    (["registration", "n990jl"], "/registration/N990JL"),
    (["squawk", "7700"], "/sqk/7700"),
    (["sqk", "7500,7600"], "/sqk/7500,7600"),
    (["type", "B38M"], "/type/B38M"),
    (["mil"], "/mil"),
    (["ladd"], "/ladd"),
    (["pia"], "/pia"),
    (["closest", "41.9742", "-87.9073", "--radius", "5"], "/closest/41.9742/-87.9073/5"),
])
def test_commands_call_their_route(api: FakeApi, argv: List[str], path: str) -> None:
    api.add(path, reply(name="empty"))
    code, out, err, _ = run(api, *argv)
    assert code == 0 and err == ""
    assert api.paths == [path]
    assert out.startswith("no aircraft ")


def test_callsign_padding_is_stripped_in_the_table(api: FakeApi) -> None:
    api.add("/callsign/JBU182,AAL2557", reply(name="callsign_two"))
    code, out, _, _ = run(api, "callsign", "JBU182", "AAL2557")
    assert code == 0
    assert out.splitlines()[0].startswith("2 aircraft for callsign JBU182, AAL2557")
    assert out.splitlines()[2].split()[1] == "JBU182"


def test_limit_cuts_the_table_not_the_json(api: FakeApi) -> None:
    api.add("/lat/40.6413/lon/-73.7781/dist/25", reply(name="near_jfk"))
    code, out, _, _ = run(api, "near", "40.6413", "-73.7781", "--limit", "1")
    assert code == 0
    assert len(out.splitlines()) == 5  # title, header, one row, "showing", plan
    assert "showing 1 of 3" in out
    code, out, _, _ = run(api, "near", "40.6413", "-73.7781", "--limit", "1", "--json")
    assert len(json.loads(out)["ac"]) == 3


def test_more_than_100_values_is_a_usage_error(api: FakeApi) -> None:
    code, _, err, _ = run(api, "hex", *[f"a{i:05x}" for i in range(101)])
    assert code == cli.EXIT_USAGE and "at most 100" in err
    assert api.requests == []


# --------------------------------------------------------------- watch

def test_watch_refreshes_count_times(api: FakeApi) -> None:
    api.add("/sqk/7700", reply(name="empty"), reply(name="mil"), reply(name="empty"))
    code, out, err, waits = run(api, "squawk", "7700", "--watch", "5", "--count", "3", "--json")
    assert code == 0 and waits == [5.0, 5.0]
    docs = [json.loads(line) for line in out.splitlines()]
    assert [d["total"] for d in docs] == [0, 2, 0]
    assert err == ""


def test_watch_on_a_terminal_clears_the_screen(api: FakeApi) -> None:
    api.add("/mil", reply(name="mil"))
    code, out, _, _ = run(api, "mil", "--watch", "2", "--count", "2", tty=True)
    assert code == 0 and out.count("\x1b[H\x1b[2J") == 2 and "every 2 s" in out


def test_watch_warns_when_faster_than_the_plan(api: FakeApi) -> None:
    api.add("/mil", reply(name="empty"))
    code, _, err, _ = run(api, "mil", "--watch", "1", "--count", "2")
    assert code == 0 and "60 a minute; your plan allows 20" in err


def test_watch_keeps_going_after_a_temporary_error(api: FakeApi) -> None:
    api.add("/mil", reply(503, name="error_503_busy"), reply(name="mil"))
    code, out, err, _ = run(api, "mil", "--watch", "3", "--count", "2", "--retries", "0")
    assert code == 0 and "busy" in err and "2 aircraft" in out


def test_watch_temporary_error_is_json_with_json(api: FakeApi) -> None:
    api.add("/mil", reply(503, name="error_503_priority"), reply(name="empty"))
    code, out, err, _ = run(api, "mil", "--watch", "3", "--count", "2", "--retries", "0", "--json")
    assert code == 0 and json.loads(err)["error"]["code"] == "plan-priority"
    assert json.loads(out)["total"] == 0


def test_watch_stops_on_a_permanent_error(api: FakeApi) -> None:
    api.add("/ladd", reply(403, name="error_403_addon"))
    code, _, err, waits = run(api, "ladd", "--watch", "3", "--count", "5")
    assert code == cli.EXIT_PLAN and waits == []
    assert "LADD/PIA add-on" in err


@pytest.mark.parametrize("argv, message", [
    (["mil", "--count", "2"], "--count goes with --watch"),
    (["mil", "--watch", "0.5"], "at least 1 second"),
    (["mil", "--watch", "0"], "above 0"),
])
def test_watch_usage(api: FakeApi, argv: List[str], message: str) -> None:
    code, _, err, _ = run(api, *argv)
    assert code == cli.EXIT_USAGE and message in err


# ------------------------------------------------------------- errors

@pytest.mark.parametrize("status, name, code, text", [
    (400, "error_400", cli.EXIT_USAGE, "the API refused a value (HTTP 400)"),
    (401, "error_401", cli.EXIT_AUTH, "refused the key from TAILHEX_API_KEY"),
    (403, "error_403_radius", cli.EXIT_PLAN, "your plan allows up to 250 nm: use --radius 250 or less"),
    (403, "error_403_addon", cli.EXIT_PLAN, "Crew and Operator"),
    (404, "error_404", cli.EXIT_ERROR, "unknown route"),
    (429, "error_429_month", cli.EXIT_PLAN, "refused until 2027-01-01"),
    (429, "error_429_minute", cli.EXIT_RETRY_LATER, "20 requests/minute"),
    (503, "error_503_priority", cli.EXIT_RETRY_LATER, "deferred by plan priority"),
    (500, "error_500", cli.EXIT_ERROR, "server error (HTTP 500)"),
])
def test_errors_exit_codes_and_text(api: FakeApi, status: int, name: str, code: int, text: str) -> None:
    api.add("/lat/40.6413/lon/-73.7781/dist/400", reply(status, name=name))
    rc, out, err, _ = run(api, "near", "40.6413", "-73.7781", "--radius", "400", "--retries", "0")
    assert rc == code and out == ""
    assert err.startswith("tailhex: ") and text in err
    assert "docs: https://tailhex.com/docs/errors" in err


def test_error_as_json_on_stderr(api: FakeApi) -> None:
    api.add("/lat/40/lon/-73/dist/400", reply(403, name="error_403_radius"))
    rc, out, err, _ = run(api, "near", "40", "-73", "--radius", "400", "--json")
    assert rc == cli.EXIT_PLAN and out == ""
    error = json.loads(err)["error"]
    assert error["type"] == "RadiusError" and error["status"] == 403 and error["exit_code"] == cli.EXIT_PLAN
    assert error["docs"] == "https://tailhex.com/docs/errors/#403-radius"
    assert error["details"]["max_radius_nm"] == 250


def test_rate_limit_retries_are_reported_on_stderr(api: FakeApi) -> None:
    api.add("/mil", reply(429, name="error_429_minute", headers={"Retry-After": "3"}), reply(name="mil"))
    rc, out, err, waits = run(api, "mil")
    assert rc == 0 and waits == [3.0] and "retry 1 in 3 s" in err and "2 aircraft" in out


def test_network_error_exit_code(api: FakeApi) -> None:
    rc, _, err, _ = run(api, "mil", "--retries", "0", env={"TAILHEX_BASE_URL": "http://127.0.0.1:9/api/aircraft/v2"})
    assert rc == cli.EXIT_NETWORK and "no answer from the API" in err


@pytest.mark.parametrize("argv, text", [
    (["near", "91", "0"], "latitude must be within -90..90"),
    (["near", "40", "abc"], "longitude must be a number"),
    (["near", "40", "-73", "--radius", "0"], "above 0"),
    (["hex", "xyz"], "6 hex characters"),
    (["squawk", "7800"], "octal"),
    (["type", "TOOLONG"], "type designator"),
    (["nope"], "invalid choice"),
    (["near", "40"], "required"),
])
def test_usage_errors(api: FakeApi, argv: List[str], text: str) -> None:
    rc, out, err, _ = run(api, *argv)
    assert rc == cli.EXIT_USAGE and out == "" and text in err
    assert api.requests == []


def test_usage_error_as_json(api: FakeApi) -> None:
    rc, _, err, _ = run(api, "hex", "xyz", "--json")
    assert rc == cli.EXIT_USAGE and json.loads(err)["error"]["type"] == "usage"


def test_no_key_anywhere(api: FakeApi, tmp_path: Path) -> None:
    rc, _, err, _ = run(api, "mil", env={"TAILHEX_API_KEY": ""}, tmp=tmp_path)
    assert rc == cli.EXIT_AUTH and "tailhex login" in err and "https://tailhex.com/api/#key" in err
    assert api.requests == []


def test_help_and_version(api: FakeApi, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, _, _ = run(api)
    assert rc == 0 and "near" in out and "40.6413 -73.7781" in out and "Exit codes" in out
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["--version"])
    assert capsys.readouterr().out.strip() == f"tailhex-python {tailhex.__version__} (Tailhex API client)"


# -------------------------------------------------------------- account

def test_login_from_stdin_checks_and_saves_0600(api: FakeApi, tmp_path: Path) -> None:
    api.add("/icao/000000", reply(name="empty"))
    rc, out, err, _ = run(api, "login", "--stdin", stdin=KEY + "\n", env={"TAILHEX_API_KEY": ""}, tmp=tmp_path)
    assert rc == 0, err
    path = tmp_path / "cfg" / "config.json"
    assert json.loads(path.read_text()) == {"api_key": KEY}
    assert api.last["headers"]["api-auth"] == KEY and api.paths == ["/icao/000000"]
    assert KEY not in out and KEY not in err
    assert "Plan        free" in out and str(path) in out
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700

    # The saved key is used when TAILHEX_API_KEY is not set.
    api.add("/mil", reply(name="empty"))
    rc, _, _, _ = run(api, "mil", env={"TAILHEX_API_KEY": ""}, tmp=tmp_path)
    assert rc == 0 and api.last["headers"]["api-auth"] == KEY


def test_login_prompts_hidden_on_a_terminal(api: FakeApi, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prompts: List[str] = []

    def fake_getpass(prompt: str, stream: Any = None) -> str:
        prompts.append(prompt)
        return KEY

    monkeypatch.setattr(cli.getpass, "getpass", fake_getpass)
    api.add("/icao/000000", reply(name="empty"))
    rc, out, _, _ = run(api, "login", env={"TAILHEX_API_KEY": ""}, tmp=tmp_path, stdin_tty=True)
    assert rc == 0 and prompts == ["Tailhex API key (input hidden): "] and KEY not in out


def test_login_refused_key_is_not_saved(api: FakeApi, tmp_path: Path) -> None:
    api.add("/icao/000000", reply(401, name="error_401", plan_headers=False))
    rc, out, err, _ = run(api, "login", "--stdin", stdin="th_wrong\n", env={"TAILHEX_API_KEY": ""}, tmp=tmp_path)
    assert rc == cli.EXIT_AUTH and "nothing was saved" in err and "th_wrong" not in out + err
    assert not (tmp_path / "cfg" / "config.json").exists()


def test_login_no_verify_and_foreign_key_warning(api: FakeApi, tmp_path: Path) -> None:
    rc, out, err, _ = run(api, "login", "--stdin", "--no-verify", stdin="abc123\n", tmp=tmp_path)
    assert rc == 0 and api.requests == []
    assert "start with th_" in err and "--no-verify" in out
    assert "TAILHEX_API_KEY is set" in out  # the environment key still wins
    assert json.loads((tmp_path / "cfg" / "config.json").read_text())["api_key"] == "abc123"


def test_login_rejects_garbage(api: FakeApi, tmp_path: Path) -> None:
    rc, _, err, _ = run(api, "login", "--stdin", stdin="th_a b\n", tmp=tmp_path)
    assert rc == cli.EXIT_USAGE and "does not look like an API key" in err
    rc, _, err, _ = run(api, "login", "--stdin", stdin="\n", tmp=tmp_path)
    assert rc == cli.EXIT_USAGE and "no key given" in err


def test_login_has_no_key_argument(api: FakeApi, tmp_path: Path) -> None:
    rc, out, err, _ = run(api, "login", KEY, tmp=tmp_path)
    assert rc == cli.EXIT_USAGE and "takes no key argument" in err and KEY not in out + err
    assert not (tmp_path / "cfg" / "config.json").exists()


def test_login_json(api: FakeApi, tmp_path: Path) -> None:
    api.add("/icao/000000", reply(name="empty"))
    rc, out, _, _ = run(api, "login", "--stdin", "--json", stdin=KEY, env={"TAILHEX_API_KEY": ""}, tmp=tmp_path)
    data = json.loads(out)
    assert rc == 0 and data["saved"] and data["verified"] and data["plan"] == "free" and KEY not in out


def test_logout(api: FakeApi, tmp_path: Path) -> None:
    run(api, "login", "--stdin", "--no-verify", stdin=KEY, tmp=tmp_path)
    path = tmp_path / "cfg" / "config.json"
    assert path.exists()
    rc, out, _, _ = run(api, "logout", tmp=tmp_path, env={"TAILHEX_API_KEY": ""})
    assert rc == 0 and "Removed the saved key" in out and not path.exists()
    rc, out, _, _ = run(api, "logout", tmp=tmp_path, env={"TAILHEX_API_KEY": ""})
    assert rc == 0 and "No saved key" in out


def test_logout_keeps_other_settings(api: FakeApi, tmp_path: Path) -> None:
    path = tmp_path / "cfg" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"api_key": KEY, "other": 1}))
    rc, _, _, _ = run(api, "logout", tmp=tmp_path)
    assert rc == 0 and json.loads(path.read_text()) == {"other": 1}


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_a_readable_config_file_is_warned_about(api: FakeApi, tmp_path: Path) -> None:
    path = tmp_path / "cfg" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"api_key": KEY}))
    os.chmod(path, 0o644)
    api.add("/mil", reply(name="empty"))
    rc, _, err, _ = run(api, "mil", env={"TAILHEX_API_KEY": ""}, tmp=tmp_path)
    assert rc == 0 and "readable by other users" in err and "chmod 600" in err


def test_whoami(api: FakeApi, tmp_path: Path) -> None:
    api.add("/icao/000000", reply(name="empty"))
    rc, out, _, _ = run(api, "whoami")
    assert rc == 0 and out.splitlines()[0] == "Key from    TAILHEX_API_KEY"
    assert "Limits      20 requests/minute, 200,000 requests/month" in out
    assert "Used        1,234 this month (0.6%), 198,766 left" in out
    rc, out, _, _ = run(api, "whoami", "--json")
    assert json.loads(out) == {"key_source": "TAILHEX_API_KEY", "plan": "free", "limit_per_min": 20,
                               "quota_month": 200000, "used_month": 1234, "remaining_month": 198766,
                               "used_percent": 0.62}
    assert KEY not in out


def test_whoami_with_the_saved_key(api: FakeApi, tmp_path: Path) -> None:
    run(api, "login", "--stdin", "--no-verify", stdin=KEY, tmp=tmp_path)
    api.add("/icao/000000", reply(name="empty"))
    rc, out, _, _ = run(api, "whoami", env={"TAILHEX_API_KEY": ""}, tmp=tmp_path)
    assert rc == 0 and str(tmp_path / "cfg" / "config.json") in out.splitlines()[0]


def test_usage(api: FakeApi) -> None:
    api.add("/icao/000000", reply(name="empty", headers={"X-Tailhex-Used-Month": "190000"}))
    rc, out, _, _ = run(api, "usage")
    assert rc == 0 and "Used        190,000 this month (95.0%), 10,000 left" in out
    assert "Over 80%" in out and "https://tailhex.com/pricing/" in out and "counts as one request" in out
    rc, out, _, _ = run(api, "usage", "--json")
    assert json.loads(out)["used_percent"] == 95.0


def test_python_dash_m_in_process(api: FakeApi, capsys: pytest.CaptureFixture[str]) -> None:
    import runpy

    argv = sys.argv
    sys.argv = ["tailhex", "--version"]
    try:
        with pytest.raises(SystemExit) as done:
            runpy.run_module("tailhex", run_name="__main__")
    finally:
        sys.argv = argv
    assert done.value.code == 0
    assert capsys.readouterr().out.strip() == cli.VERSION_TEXT


def test_importing_main_does_not_run_the_cli() -> None:
    import importlib

    importlib.import_module("tailhex.__main__")  # no SystemExit: the guard holds


def _python_m(api: FakeApi, *argv: str) -> "subprocess.CompletedProcess[str]":
    env = {k: v for k, v in os.environ.items() if not k.startswith("TAILHEX_")}
    env.update({"TAILHEX_BASE_URL": api.url, "TAILHEX_API_KEY": KEY, "PYTHONIOENCODING": "utf-8"})
    return subprocess.run([sys.executable, "-m", "tailhex", *argv], capture_output=True, text=True,
                          env=env, timeout=60)


def test_python_dash_m_runs_the_same_cli(api: FakeApi) -> None:
    api.add("/mil", reply(name="mil"))
    done = _python_m(api, "mil", "--json")
    assert done.returncode == 0 and done.stderr == ""
    assert json.loads(done.stdout) == fixture("mil")
    assert api.last["headers"]["user-agent"].startswith(f"tailhex-cli/{tailhex.__version__} ")

    code, out, err, _ = run(api, "mil", "--json")
    assert (code, out, err) == (done.returncode, done.stdout, done.stderr)

    version = _python_m(api, "--version")
    assert version.returncode == 0 and version.stdout.strip() == cli.VERSION_TEXT

    wrong = _python_m(api, "hex", "xyz")
    assert wrong.returncode == cli.EXIT_USAGE and "6 hex characters" in wrong.stderr

    api.add("/ladd", reply(403, name="error_403_addon"))
    refused = _python_m(api, "ladd")
    assert refused.returncode == cli.EXIT_PLAN and "LADD/PIA add-on" in refused.stderr

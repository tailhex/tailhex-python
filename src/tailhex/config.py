"""Where the command line keeps the key saved by ``tailhex login``.

``$TAILHEX_CONFIG_DIR/config.json`` if set, else ``%APPDATA%\\tailhex\\config.json`` on
Windows, else ``$XDG_CONFIG_HOME/tailhex/config.json`` (``~/.config/tailhex/config.json``).
The folder is created 0700 and the file 0600: readable by you only. The library itself
never reads this file; ``Client()`` takes the key as an argument or from ``TAILHEX_API_KEY``.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

CONFIG_DIR_ENV = "TAILHEX_CONFIG_DIR"
CONFIG_FILE = "config.json"


def config_dir(env: Mapping[str, str]) -> Path:
    if env.get(CONFIG_DIR_ENV):
        return Path(env[CONFIG_DIR_ENV]).expanduser()
    if os.name == "nt" and env.get("APPDATA"):
        return Path(env["APPDATA"]) / "tailhex"
    base = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base).expanduser() / "tailhex"


def config_path(env: Mapping[str, str]) -> Path:
    return config_dir(env) / CONFIG_FILE


def _read(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ConfigError(f"can't read {path}: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path} is not a JSON object")
    return data


class ConfigError(Exception):
    """The config file can't be read or written."""


def load_key(env: Mapping[str, str]) -> Optional[str]:
    """The saved key, or None."""
    key = _read(config_path(env)).get("api_key")
    return key.strip() if isinstance(key, str) and key.strip() else None


def readable_by_others(path: Path) -> bool:
    """True when the file's mode lets the group or others read it (never on Windows)."""
    if os.name == "nt":
        return False
    try:
        return bool(stat.S_IMODE(path.stat().st_mode) & 0o077)
    except OSError:
        return False


def _write(path: Path, data: Mapping[str, Any]) -> None:
    folder = path.parent
    folder.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    tmp = path.with_name(path.name + ".tmp")
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dict(data), f, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def save_key(env: Mapping[str, str], key: str) -> Path:
    """Save the key (mode 0600); returns the file's path. Other settings in the file are kept."""
    path = config_path(env)
    data = _read(path)
    data["api_key"] = key
    try:
        _write(path, data)
    except OSError as e:
        raise ConfigError(f"can't write {path}: {e.strerror or e}") from e
    return path


def remove_key(env: Mapping[str, str]) -> bool:
    """Remove the saved key; True if there was one. Other settings in the file are kept."""
    path = config_path(env)
    data = _read(path)
    if "api_key" not in data:
        return False
    del data["api_key"]
    try:
        if data:
            _write(path, data)
        else:
            path.unlink()
    except OSError as e:
        raise ConfigError(f"can't write {path}: {e.strerror or e}") from e
    return True

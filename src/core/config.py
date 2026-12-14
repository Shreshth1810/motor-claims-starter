"""Config loading: YAML files in config/ with ${VAR} and ${VAR:-default} env interpolation, and .env.local."""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_env_loaded = False


def load_env() -> None:
    """Load .env.local once. Existing environment variables win, so tests can override them."""
    global _env_loaded
    if not _env_loaded:
        env_file = ROOT / ".env.local"
        if env_file.exists():
            load_dotenv(env_file, override=False)
        _env_loaded = True


def _interpolate(value: Any) -> Any:
    if isinstance(value, str):
        def repl(match: re.Match) -> str:
            name, default = match.group(1), match.group(2)
            return os.environ.get(name) or (default if default is not None else "")
        return _ENV_PATTERN.sub(repl, value)
    if isinstance(value, dict):
        return {k: _interpolate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_interpolate(v) for v in value]
    return value


@lru_cache(maxsize=None)
def _read_yaml(name: str) -> Any:
    path = CONFIG_DIR / name
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_yaml(name: str, interpolate: bool = True) -> Any:
    """Read config/<name>. Env interpolation is applied on every call so env changes take effect."""
    load_env()
    data = _read_yaml(name)
    return _interpolate(data) if interpolate else data


def raw_yaml_text(name: str) -> str:
    """The YAML file as text, for the read-only Rules & config page."""
    return (CONFIG_DIR / name).read_text(encoding="utf-8")


def clear_cache() -> None:
    _read_yaml.cache_clear()


def settings() -> dict:
    return load_yaml("settings.yaml")


def flow_config() -> dict:
    return load_yaml("flow.yaml")


def rules_config() -> dict:
    return load_yaml("rules.yaml")


def llm_config() -> dict:
    return load_yaml("llm_providers.yaml")


def db_path() -> Path:
    """SQLite path: CLAIMS_DB_PATH env var (tests) or settings.yaml."""
    load_env()
    override = os.environ.get("CLAIMS_DB_PATH")
    path = Path(override) if override else ROOT / settings()["database"]
    return path


def uploads_dir() -> Path:
    """Upload folder: CLAIMS_UPLOADS_DIR env var (tests) or settings.yaml."""
    load_env()
    override = os.environ.get("CLAIMS_UPLOADS_DIR")
    return Path(override) if override else ROOT / settings()["uploads_dir"]

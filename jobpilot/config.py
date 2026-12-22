from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

_ENV = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def _expand(v):
    if isinstance(v, str):
        return _ENV.sub(lambda m: os.environ.get(m.group(1)) or m.group(2) or "", v)
    if isinstance(v, dict):
        return {k: _expand(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_expand(x) for x in v]
    return v


def load_yaml(path: str | Path, default=None):
    p = Path(path)
    if not p.exists():
        if default is not None:
            return default
        raise FileNotFoundError(f"{p} not found (copy the .example file and fill it in)")
    return _expand(yaml.safe_load(p.read_text(encoding="utf-8")) or {})


def load(config_path: str = "config.yaml") -> dict:
    cfg = load_yaml(config_path)
    root = Path(config_path).resolve().parent
    cfg["_root"] = str(root)
    cfg.setdefault("paths", {})
    for key, default in (("resume", "resume.pdf"), ("answers", "answers.yaml"), ("companies", "companies.yaml"),
                         ("database", "data/jobpilot.db"), ("screenshots", "data/screens")):
        cfg["paths"][key] = str(root / cfg["paths"].get(key, default))
    # private.yaml (email, phone, ...) is decrypted at run time and never committed; it overrides the profile
    private = load_yaml(root / "private.yaml", default={})
    cfg.setdefault("profile", {}).update({k: v for k, v in (private.get("profile") or {}).items() if v})
    cfg["companies"] = load_yaml(cfg["paths"]["companies"])
    cfg["answers"] = load_yaml(cfg["paths"]["answers"], default={}).get("answers", [])
    return cfg

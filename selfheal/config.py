"""Loads config.yaml plus secrets from .env / the environment."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: str | Path | None = None, overrides: dict | None = None) -> dict:
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    gh = cfg["runner"]["github"]
    gh["repo"] = os.environ.get("GITHUB_REPO") or gh.get("repo") or ""
    aws = cfg.setdefault("aws", {})
    aws["queue_url"] = os.environ.get("SELFHEAL_QUEUE_URL") or aws.get("queue_url") or ""
    for dotted, value in (overrides or {}).items():
        node = cfg
        *parents, leaf = dotted.split(".")
        for part in parents:
            node = node.setdefault(part, {})
        node[leaf] = value
    return cfg


def path_of(cfg: dict, key: str) -> Path:
    p = Path(cfg["paths"][key])
    return p if p.is_absolute() else ROOT / p

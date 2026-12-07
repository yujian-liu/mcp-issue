from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

SOURCE_DIR = Path(__file__).resolve().parent
ROOT = SOURCE_DIR.parent
FRAMEWORKS = frozenset({"fastmcp", "python-sdk", "typescript-sdk"})
RUN_MANIFEST_VERSION = 4


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def identifier_digest(value: str) -> str:
    """Derive stable identifiers for issue folders and documentation entries."""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def read_manifest(directory: Path) -> dict:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("format_version") != RUN_MANIFEST_VERSION:
        raise ValueError("This command requires a run created with the current RQ5 workbook format")
    return manifest


@dataclass(frozen=True)
class Issue:
    id: str
    framework: str
    title: str
    body: str
    version: str | None = None

    @property
    def folder(self) -> str:
        safe = re.sub(r"[^a-zA-Z0-9_-]", "_", self.id)[:60]
        return f"{safe}_{identifier_digest(self.id)[:10]}"

    def payload(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Settings:
    api_key: str
    base_url: str
    model: str
    timeout: float
    retries: int
    json_mode: str
    parameters: dict

    @classmethod
    def load(cls, env_file: Path = ROOT / ".env", required: bool = True) -> Settings:
        # Explicit path: never discover or modify the parent project's .env.
        load_dotenv(env_file, override=False)
        key = os.getenv("RQ5_API_KEY", "").strip()
        model = os.getenv("RQ5_MODEL", "").strip()
        base = os.getenv("RQ5_BASE_URL", "https://api.chatanywhere.tech/v1").rstrip("/")
        mode = os.getenv("RQ5_JSON_MODE", "prompt_json")
        if mode not in {"prompt_json", "json_object"}:
            raise ValueError("RQ5_JSON_MODE must be prompt_json or json_object")
        if required and (not key or not model):
            raise ValueError("Fill RQ5_API_KEY and RQ5_MODEL in the experiment .env")
        params = {}
        for env, name, converter in [
            ("RQ5_REASONING_EFFORT", "reasoning_effort", str),
            ("RQ5_MAX_COMPLETION_TOKENS", "max_completion_tokens", int),
        ]:
            value = os.getenv(env, "").strip()
            if value:
                params[name] = converter(value)
        temperature = os.getenv("RQ5_TEMPERATURE", "").strip()
        model_family = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", model)
        if temperature and temperature != "default":
            params["temperature"] = float(temperature)
        elif not temperature and (
            model_family == "qwen3.5-plus"
            or (model_family == "gpt-5.4" and params.get("reasoning_effort", "none") == "none")
        ):
            params["temperature"] = 0.0
        timeout = float(os.getenv("RQ5_TIMEOUT_SECONDS", "180"))
        retries = int(os.getenv("RQ5_MAX_RETRIES", "2"))
        if timeout <= 0 or retries < 0:
            raise ValueError("Timeout must be positive and retries nonnegative")
        return cls(key, base, model, timeout, retries, mode, params)

    def public(self) -> dict:
        return {"base_url": self.base_url, "model": self.model, "timeout": self.timeout,
                "retries": self.retries, "json_mode": self.json_mode, "parameters": self.parameters}


def load_config(path: Path = ROOT / "config/experiment.json") -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    frameworks = set(config["frameworks"])
    if not {"fastmcp", "python-sdk"} <= frameworks <= FRAMEWORKS:
        raise ValueError("Configuration requires fastmcp and python-sdk and may include typescript-sdk")
    for framework, spec in config["frameworks"].items():
        entry_url = spec.get("link_entry_url")
        if not isinstance(entry_url, str) or not entry_url.strip():
            raise ValueError(f"{framework} requires a Link documentation entry URL")
    if "typescript-sdk" in frameworks:
        ts = config["frameworks"]["typescript-sdk"]
        if set(ts["index_urls"]) != {"v1", "v2"} or ts.get("index_formats") != {
                "v1": "sitemap_xml", "v2": "llms_txt"}:
            raise ValueError("TypeScript SDK requires a v1 sitemap and a v2 llms.txt index")
    fastmcp = config["frameworks"]["fastmcp"]
    if type(fastmcp.get("current_doc_major")) is not int or fastmcp["current_doc_major"] < 1:
        raise ValueError("FastMCP current_doc_major must identify the unversioned documentation major")
    if "current" not in fastmcp["index_urls"] or any(
            label != "current" and not re.fullmatch(r"v[1-9]\d*", label) for label in fastmcp["index_urls"]):
        raise ValueError("FastMCP indexes must use current or vN labels")
    limits = config["mcpfix_limits"]
    for field in ("max_hypotheses", "max_pages_per_hypothesis", "max_followup_pages_per_issue"):
        if type(limits[field]) is not int or limits[field] < 1:
            raise ValueError(f"Invalid limit: {field}")
    if type(limits.get("max_direct_pages")) is not int or limits["max_direct_pages"] < 0:
        raise ValueError("Invalid limit: max_direct_pages")
    if limits["max_followup_rounds"] not in (0, 1) or limits["final_solutions_per_issue"] != 1:
        raise ValueError("This implementation supports 0/1 followup rounds and one final solution")
    return config

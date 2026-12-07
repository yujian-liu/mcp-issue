from __future__ import annotations

import re
from dataclasses import replace
from importlib import import_module
from pathlib import Path

from .core import Issue, write_json
from .docs import Documents
from .model import Model
from .modes import mode_spec


def require_text(data: dict, key: str, nonempty: bool = True) -> None:
    if not isinstance(data, dict) or not isinstance(data.get(key), str) or (nonempty and not data[key].strip()):
        raise ValueError(f"{key} must be {'nonempty ' if nonempty else ''}text")


def strings(data: dict, key: str, allowed: set[str] | None = None, maximum: int | None = None) -> list[str]:
    values = data.get(key)
    if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
        raise ValueError(f"{key} must be a list of strings")
    if len(values) != len(set(values)) or (maximum is not None and len(values) > maximum):
        raise ValueError(f"{key} contains duplicates or exceeds limit {maximum}")
    if allowed is not None and not set(values) <= allowed:
        raise ValueError(f"{key} refers to unavailable ids")
    return values


def validate_answer(data: dict) -> None:
    require_text(data, "final_answer")


def resolve_version(issue: Issue, model: Model, directory: Path) -> Issue:
    if issue.version and issue.version.strip():
        resolution = {"source": "input", "status": "provided", "version": issue.version,
                      "evidence_quotes": [], "reason": "Preserved the explicitly supplied version."}
    else:
        def validate_version(data: dict) -> None:
            status = data.get("status")
            if status not in {"identified", "unknown", "ambiguous"}:
                raise ValueError("Invalid version status")
            require_text(data, "reason")
            quotes = strings(data, "evidence_quotes")
            if any(not quote.strip() or quote not in issue.body for quote in quotes):
                raise ValueError("Version evidence must be an exact, nonempty quote from the issue body")
            if status in {"identified", "ambiguous"} and not quotes:
                raise ValueError("Identified or ambiguous versions require issue-body evidence")
            if "version" not in data:
                raise ValueError("version must be present, using null when unknown or ambiguous")
            version = data["version"]
            if status == "identified":
                if not isinstance(version, str) or not re.fullmatch(r"[vV]?\d+(?:\.[0-9A-Za-z+_-]+)*", version):
                    raise ValueError("Identified version must be an explicit version token, not a range")
                # Ignore only one optional v/V prefix; preserve all other version text.
                comparable_version = version[1:] if version.startswith(("v", "V")) else version
                token = r"(?<![0-9A-Za-z_.+*-])[vV]?" + re.escape(comparable_version) + r"(?![0-9A-Za-z_+*-]|\.[0-9A-Za-z_+*-])"
                if not any(re.search(token, quote) for quote in quotes):
                    raise ValueError("Identified version must appear as a complete token in its evidence")
            elif version is not None:
                raise ValueError("Unknown or ambiguous versions must remain null")

        analysis = model.generate("version_analysis", "version.identify", {"issue": issue.payload()},
                                  validate_version, directory)
        resolution = {**analysis, "source": "issue_body"}
    resolved = replace(issue, version=resolution["version"])
    write_json(directory / "version_resolution.json", resolution)
    write_json(directory / "resolved_input.json", resolved.payload())
    return resolved


def prepare_catalog(issue: Issue, model: Model, docs: Documents, directory: Path) -> tuple[Issue, list[dict], set[str]]:
    issue = resolve_version(issue, model, directory)
    docs.issue = issue
    catalog = docs.catalog()
    return issue, catalog, {page["id"] for page in catalog}


def run_issue(issue: Issue, config: dict, model: Model, docs: Documents | None, directory: Path, mode: str) -> dict:
    spec = mode_spec(mode)
    directory.mkdir(parents=True, exist_ok=True)
    write_json(directory / "input.json", issue.payload())
    if spec["docs"] and docs is None:
        raise ValueError("Documentation reader required")
    return import_module(spec["module"]).run(issue, config, model, docs, directory)

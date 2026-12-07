"""Base execution using the issue report."""
from __future__ import annotations

from pathlib import Path

from .core import Issue
from .docs import Documents
from .model import Model
from .pipeline import validate_answer


def run(issue: Issue, _config: dict, model: Model, _docs: Documents | None, directory: Path) -> dict:
    return model.generate("final", "base.final", {"issue": issue.payload()}, validate_answer, directory)

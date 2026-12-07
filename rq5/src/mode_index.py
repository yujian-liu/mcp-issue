"""Index execution using a single pass over the documentation index."""
from __future__ import annotations

from pathlib import Path

from .core import Issue, write_json
from .docs import Documents
from .model import Model
from .pipeline import prepare_catalog, strings, validate_answer


def run(issue: Issue, _config: dict, model: Model, docs: Documents, directory: Path) -> dict:
    issue, catalog, all_ids = prepare_catalog(issue, model, docs, directory)
    max_pages = 10

    def validate_selection(data: dict) -> None:
        strings(data, "doc_ids", all_ids, max_pages)

    selection = model.generate("catalog_select", "index.select",
                               {"issue": issue.payload(), "catalog": catalog, "max_pages": max_pages},
                               validate_selection, directory)
    evidence = docs.read(selection["doc_ids"])
    write_json(directory / "evidence_used.json", evidence)
    return model.generate("final", "index.final", {"issue": issue.payload(), "evidence": evidence},
                          validate_answer, directory)

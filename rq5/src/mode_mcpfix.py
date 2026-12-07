"""MCPFix execution using independent hypotheses and documentation evidence."""
from __future__ import annotations

from pathlib import Path

from .core import Issue, write_json
from .docs import Documents
from .model import Model
from .pipeline import prepare_catalog, require_text, strings, validate_answer


def run(issue: Issue, config: dict, model: Model, docs: Documents, directory: Path) -> dict:
    issue, catalog, all_ids = prepare_catalog(issue, model, docs, directory)
    limits = config["mcpfix_limits"]

    def validate_analysis(data: dict) -> None:
        if not isinstance(data.get("facts"), list):
            raise ValueError("facts must be a list")
        for fact in data["facts"]:
            require_text(fact, "fact")
            require_text(fact, "issue_quote")
        strings(data, "unknowns")
        hypotheses = data.get("hypotheses")
        if not isinstance(hypotheses, list) or not 1 <= len(hypotheses) <= limits["max_hypotheses"]:
            raise ValueError("Invalid hypothesis count")
        for i, h in enumerate(hypotheses, 1):
            if not isinstance(h, dict) or h.get("id") != f"H{i}":
                raise ValueError("Hypothesis ids must be sequential H1, H2, ...")
            require_text(h, "mechanism")
            for key in ("explains", "assumptions", "verify_questions"):
                strings(h, key)
            strings(h, "doc_ids", all_ids, limits["max_pages_per_hypothesis"])
        strings(data, "direct_doc_ids", all_ids, limits["max_direct_pages"])

    analysis = model.generate("analysis", "mcpfix.analyze", {
        "issue": issue.payload(), "catalog": catalog, "max_hypotheses": limits["max_hypotheses"],
        "max_pages_per_hypothesis": limits["max_pages_per_hypothesis"],
        "max_direct_pages": limits["max_direct_pages"]}, validate_analysis, directory)
    initial_ids, evidence = [], []
    candidates = []
    for hypothesis in analysis["hypotheses"]:
        branch_ids = list(dict.fromkeys(analysis["direct_doc_ids"] + hypothesis["doc_ids"]))
        # Every branch receives its complete selection. Documents.read reuses pages
        # already attempted in this issue without exposing other branch candidates.
        branch_docs = docs.read(branch_ids)
        write_json(directory / f"branch_{hypothesis['id']}_evidence.json", branch_docs)
        for page in branch_docs:
            if page["id"] not in initial_ids:
                initial_ids.append(page["id"])
                evidence.append(page)
        successful = {e["id"] for e in branch_docs if e["status"] == "ok"}

        def validate_candidate(data: dict) -> None:
            if data.get("hypothesis_id") != hypothesis["id"]:
                raise ValueError(
                    f"Wrong hypothesis id: expected {hypothesis['id']!r}, received {data.get('hypothesis_id')!r}. "
                    "Copy hypothesis.id from the supplied input without renumbering")
            if data.get("status") not in {"supported", "uncertain", "contradicted"}:
                raise ValueError("Invalid candidate status")
            require_text(data, "diagnosis")
            require_text(data, "code_or_config", nonempty=False)
            for key in ("repair_steps", "required_conditions", "unexplained"):
                strings(data, key)
            strings(data, "evidence_ids", successful)

        candidate = model.generate(f"branch_{hypothesis['id']}", "mcpfix.branch", {
            "issue": issue.payload(), "facts": analysis["facts"], "unknowns": analysis["unknowns"],
            "hypothesis": hypothesis, "evidence": branch_docs}, validate_candidate, directory)
        candidates.append(candidate)

    disagreement = None
    if limits["max_followup_rounds"]:
        def validate_disagreement(data: dict) -> None:
            if not isinstance(data.get("disagreements"), list):
                raise ValueError("disagreements must be a list")
            for entry in data["disagreements"]:
                require_text(entry, "question")
                require_text(entry, "why_it_matters")
                if type(entry.get("resolvable_by_docs")) is not bool:
                    raise ValueError("resolvable_by_docs must be boolean")
            strings(data, "followup_doc_ids", all_ids - set(initial_ids), limits["max_followup_pages_per_issue"])
            strings(data, "unresolvable_unknowns")
            require_text(data, "selection_rationale")
        disagreement = model.generate("disagreement", "mcpfix.disagreement", {
            "issue": issue.payload(), "candidates": candidates, "evidence": evidence,
            "catalog": catalog, "already_attempted_ids": initial_ids,
            "max_followup_pages": limits["max_followup_pages_per_issue"]}, validate_disagreement, directory)
        evidence += docs.read(disagreement["followup_doc_ids"])
    result = model.generate("final", "mcpfix.final", {"issue": issue.payload(), "candidates": candidates,
        "disagreement": disagreement, "evidence": evidence}, validate_answer, directory)
    write_json(directory / "evidence_used.json", evidence)
    return result

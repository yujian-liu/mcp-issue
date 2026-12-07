from __future__ import annotations

import json
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from openpyxl import load_workbook

from .core import ROOT, Issue, read_manifest
from .modes import mode_spec


INPUT_COLUMNS = ("URL", "Title", "Body")
MODE_COLUMNS = {
    "base": ("Base Answer", "Base Judge"),
    "link": ("Link Answer", "Link Judge"),
    "index": ("Index Answer", "Index Judge"),
    "mcpfix": ("MCPFix Answer", "MCPFix Judge"),
}
WORKBOOK_COLUMNS = (
    "URL", "Number", "Title", "Symptom", "Root Cause", "Notes", "Body",
    "Comments", "Duration (days)", "Labels", "Comment Count",
    *(name for pair in MODE_COLUMNS.values() for name in pair),
)


@dataclass(frozen=True)
class WorkbookInput:
    path: str
    sheet: str
    content: bytes


def result_workbook_path(input_path: Path, mode: str) -> Path:
    output = ROOT / "runs" / mode / input_path.name
    if input_path.resolve() == output.resolve():
        raise ValueError("Use the experiment workbook in data/ as input. The result path is replaced on export.")
    return output


def read_workbook_input(path: Path, mode: str, sheet_name: str | None = None) -> tuple[list[Issue], WorkbookInput]:
    """Read issue data and capture the workbook for the result export."""
    if path.suffix.lower() != ".xlsx":
        raise ValueError("RQ5 input must be an .xlsx workbook")
    result_workbook_path(path, mode)
    content = path.read_bytes()
    workbook = load_workbook(BytesIO(content))
    try:
        sheet = workbook[sheet_name] if sheet_name else workbook.active
        issues = list(selected_issues(sheet, columns(sheet), mode).values())
        return issues, WorkbookInput(str(path.resolve()), sheet.title, content)
    finally:
        workbook.close()


def export_run_workbook(run_dir: Path) -> Path:
    """Create a new result workbook from the input snapshot."""
    manifest = read_manifest(run_dir)
    source = manifest.get("workbook_input")
    if source is None:
        raise ValueError("Run is missing its input workbook record")
    workbook = load_workbook(run_dir / "input.xlsx")
    try:
        sheet = workbook[source["sheet"]]
        cols = columns(sheet)
        mode = manifest["mode"]
        rows = {issue.id: row for row, issue in selected_issues(sheet, cols, mode).items()}
        answer_col, judge_col = MODE_COLUMNS[mode]
        for item in manifest["issues"]:
            identifier = item["id"]
            if identifier not in rows:
                raise ValueError(f"Run issue is missing from workbook: {identifier}")
            row = rows[identifier]
            answer = None
            result_path = run_dir / item["folder"] / "result.json"
            if result_path.exists():
                result = json.loads(result_path.read_text(encoding="utf-8"))
                if result.get("issue_id") != identifier:
                    raise ValueError("Result identity does not match run manifest")
                if result.get("status") == "complete":
                    answer = result["final_answer"]
                    if not isinstance(answer, str) or not answer.strip():
                        raise ValueError(f"Empty completed answer: {identifier}")
                    if len(answer) > 32767 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", answer):
                        raise ValueError(f"Answer cannot be stored losslessly in Excel: {identifier}; see answer.md")
            cell = sheet.cell(row, cols[answer_col])
            cell.value = answer
            cell.data_type = "s"
            sheet.cell(row, cols[judge_col]).value = None
        target = result_workbook_path(Path(source["source"]), mode)
        atomic_save(workbook, target)
        return target
    finally:
        workbook.close()


def framework_from_link(link: str) -> str | None:
    parsed = urlsplit(link)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        return None
    parts = parsed.path.strip("/").lower().split("/")
    if len(parts) != 4 or parts[2] != "issues" or not parts[3].isdigit():
        return None
    repo = "/".join(parts[:2])
    if repo in {"prefecthq/fastmcp", "jlowin/fastmcp"}:
        return "fastmcp"
    if repo in {"modelcontextprotocol/python-sdk", "modelcontextprotocol/typescript-sdk"}:
        return parts[1]
    return None


def columns(sheet) -> dict[str, int]:
    if tuple(cell.value for cell in sheet[1]) != WORKBOOK_COLUMNS:
        raise ValueError("Workbook headers must match the 19 columns in data/RQ5_*.xlsx, in the same order")
    return {name: column for column, name in enumerate(WORKBOOK_COLUMNS, 1)}


def selected_issues(sheet, cols: dict[str, int], mode: str) -> dict[int, Issue]:
    frameworks = mode_spec(mode)["frameworks"]
    selected, seen = {}, set()
    for row, cells in enumerate(sheet.iter_rows(min_row=2), 2):
        if all(cell.value is None for cell in cells):
            continue
        fields = [cells[cols[name] - 1] for name in INPUT_COLUMNS]
        if any(cell.data_type == "f" for cell in fields):
            raise ValueError(f"Row {row}: generation input must be plain text")
        url, title, body = (cell.value for cell in fields)
        framework = framework_from_link(url) if isinstance(url, str) else None
        if framework not in frameworks:
            raise ValueError(f"Row {row}: URL must identify an issue in an RQ5 framework")
        number = urlsplit(url).path.rstrip("/").split("/")[-1]
        if cells[cols["Number"] - 1].value != f"{framework}#{number}":
            raise ValueError(f"Row {row}: Number does not match URL")
        if not isinstance(title, str) or not title.strip() or not isinstance(body, str) or not body.strip():
            raise ValueError(f"Row {row}: missing title or body")
        identifier = f"{framework}-{number}"
        if identifier in seen:
            raise ValueError(f"Duplicate issue id: {identifier}")
        seen.add(identifier)
        selected[row] = Issue(identifier, framework, title, body)
    if not selected:
        raise ValueError(f"No supported issues found for {mode}")
    return selected


def atomic_save(workbook, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as staging:
        temp = Path(staging) / path.name
        workbook.save(temp)
        temp.replace(path)

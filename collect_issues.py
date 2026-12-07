"""Collect MCP issue candidates and export a workbook and raw JSONL.

Install the dependencies and run from the repository root.

    python -m pip install -r requirements.txt
    python collect_issues.py

The default cutoff includes all of 2026-09-20 in UTC. GitHub credentials are
read from GH_TOKEN/GITHUB_TOKEN/GITHUB_PAT, the root .env, or GitHub CLI.
To use a file, copy .env.example to .env and fill in GITHUB_TOKEN.
The workbook leaves Accepted, Symptom, Root Cause, and Notes blank for manual annotation.
Full API responses are also saved as JSONL because Excel cells have a text limit.
The outputs are data/issue_candidates.xlsx and data/issue_candidates.jsonl.
A successful collection replaces existing output files.
GitHub API responses are cached in initial_data_collection/cache/.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
from typing import Any

from openpyxl import Workbook
import requests


ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "data"
CACHE_DIR = ROOT / "initial_data_collection" / "cache"
DEFAULT_CUTOFF = date(2026, 9, 20)
DEFAULT_REPOS = (
    "PrefectHQ/fastmcp",
    "modelcontextprotocol/python-sdk",
    "modelcontextprotocol/typescript-sdk",
    "modelcontextprotocol/csharp-sdk",
)
KEYWORDS = (
    "fix", "error", "problem", "bug", "fault", "fail", "exception",
    "crash", "Traceback", "wrong", "invalid",
)
HEADERS = (
    "URL", "Number", "Title", "Accepted", "Symptom", "Root Cause", "Notes",
    "Body", "Comments", "Duration (days)", "Labels", "Comment Count",
    "Created At (UTC)", "Closed At (UTC)",
)
REPO_PATTERN = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
EXCEL_TEXT_LIMIT = 32_767
COMMENT_SEPARATOR = "-" * 15


def github_token() -> str:
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GITHUB_PAT"):
        token = os.environ.get(name, "").strip()
        if token:
            return token
    env_file = ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            if "=" not in line or line.lstrip().startswith("#"):
                continue
            name, value = line.split("=", 1)
            if name.strip() in ("GH_TOKEN", "GITHUB_TOKEN", "GITHUB_PAT"):
                token = value.strip().strip("\"'").strip()
                if token:
                    return token
    try:
        result = subprocess.run(
            ["gh", "auth", "token"], capture_output=True, text=True, timeout=15,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        result = None
    if result and result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    raise RuntimeError("No GitHub token found. Set GITHUB_TOKEN or authenticate with the GitHub CLI.")


class GitHub:
    def __init__(self, token: str, cache_dir: Path, refresh_cache: bool = False) -> None:
        self.token = token
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "mcp-initial-issue-collector",
        })
        self.cache_dir = cache_dir
        self.refresh_cache = refresh_cache
        self.last_search_at = 0.0

    def fork(self) -> GitHub:
        """Give each detail worker its own HTTP session."""
        return GitHub(self.token, self.cache_dir, self.refresh_cache)

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        signature = json.dumps([path, params], sort_keys=True)
        cache_path = self.cache_dir / (hashlib.sha256(signature.encode()).hexdigest() + ".json")
        if cache_path.is_file() and not self.refresh_cache:
            return json.loads(cache_path.read_text(encoding="utf-8"))["data"]

        for attempt in range(6):
            if path == "/search/issues":
                time.sleep(max(0.0, 2.2 - (time.monotonic() - self.last_search_at)))
                self.last_search_at = time.monotonic()
            try:
                response = self.session.get(
                    "https://api.github.com" + path, params=params, timeout=60,
                )
            except requests.RequestException:
                if attempt == 5:
                    raise
                time.sleep(min(30, 2**attempt))
                continue
            if response.status_code in (403, 429) and (
                response.headers.get("X-RateLimit-Remaining") == "0"
                or response.status_code == 429
            ):
                reset = int(response.headers.get("X-RateLimit-Reset", "0"))
                delay = max(int(response.headers.get("Retry-After", "0")), reset - int(time.time()) + 2, 1)
                if delay > 180:
                    raise RuntimeError(f"GitHub API rate limit reached. Retry in about {delay} seconds. Completed responses are cached.")
                time.sleep(delay)
                continue
            if response.status_code >= 500:
                time.sleep(min(30, 2**attempt))
                continue
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict) and data.get("incomplete_results"):
                if attempt == 5:
                    raise RuntimeError(f"GitHub returned incomplete search results for {path} {params}")
                time.sleep(3)
                continue
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            temporary = cache_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({"path": path, "params": params, "data": data}, ensure_ascii=False),
                encoding="utf-8",
            )
            temporary.replace(cache_path)
            return data
        raise RuntimeError(f"GitHub request failed after multiple attempts for {path} {params}")

    def search(self, base: str, start: date, end: date) -> list[dict[str, Any]]:
        query = f"{base} closed:{start.isoformat()}..{end.isoformat()}"
        params = {"q": query, "per_page": 100, "page": 1, "sort": "created", "order": "asc"}
        first = self.get("/search/issues", params)
        total = first["total_count"]
        if total > 1000:
            if start == end:
                raise RuntimeError(f"GitHub search exceeded the 1,000-result limit for a single day: {query}")
            middle = start + (end - start) // 2
            return self.search(base, start, middle) + self.search(base, middle + timedelta(days=1), end)
        items = list(first["items"])
        for page in range(2, (total + 99) // 100 + 1):
            items.extend(self.get("/search/issues", {**params, "page": page})["items"])
        if len(items) != total or len({item["id"] for item in items}) != total:
            raise RuntimeError(f"Search pagination mismatch for {query}: expected {total} results, got {len(items)}")
        return items

    def comments(self, repo: str, number: int) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        page = 1
        while True:
            chunk = self.get(
                f"/repos/{repo}/issues/{number}/comments", {"per_page": 100, "page": page},
            )
            result.extend(chunk)
            if len(chunk) < 100:
                break
            page += 1
        if len({comment["id"] for comment in result}) != len(result):
            raise RuntimeError(f"Duplicate comments returned during pagination for {repo}#{number}")
        return result


def utc_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def collect(api: GitHub, repos: list[str], cutoff: date) -> list[dict[str, Any]]:
    end_exclusive = datetime.combine(cutoff + timedelta(days=1), datetime.min.time(), timezone.utc)
    collected: list[dict[str, Any]] = []
    local = threading.local()
    for repo in repos:
        print(f"Searching {repo} through {cutoff.isoformat()} UTC", flush=True)
        matches: dict[int, dict[str, Any]] = {}
        matched_by: dict[int, set[str]] = {}
        common = f"repo:{repo} is:issue state:closed -linked:pr comments:>=1"
        for term in ("label:bug", *KEYWORDS):
            query = f"{common} label:bug" if term == "label:bug" else f"{term} {common} -label:bug"
            for item in api.search(query, date(1970, 1, 1), cutoff):
                if "pull_request" in item:
                    continue
                matches[item["id"]] = item
                matched_by.setdefault(item["id"], set()).add(term)
        def fetch_record(item: dict[str, Any]) -> dict[str, Any]:
            if not hasattr(local, "api"):
                local.api = api.fork()
            client: GitHub = local.api
            number = item["number"]
            issue = client.get(f"/repos/{repo}/issues/{number}")
            if "pull_request" in issue or issue["state"] != "closed" or not issue.get("closed_at"):
                raise RuntimeError(f"Issue state changed for {repo}#{number}. Use --refresh-cache and try again.")
            if utc_datetime(issue["closed_at"]) >= end_exclusive:
                raise RuntimeError(f"Issue {repo}#{number} was closed after the cutoff. Use --refresh-cache and try again.")
            comments = client.comments(repo, number)
            if not comments:
                raise RuntimeError(f"Issue {repo}#{number} has no comments. Use --refresh-cache and try again.")
            if len(comments) != issue["comments"]:
                print(
                    f"GitHub reports {issue['comments']} comments for {repo}#{number}, "
                    f"but {len(comments)} were fetched. Both are preserved in the raw output.",
                    flush=True,
                )
            return {
                "repository": repo,
                "matched_by": sorted(matched_by[item["id"]]),
                "issue": issue,
                "comments": comments,
            }

        ordered = sorted(matches.values(), key=lambda row: row["number"], reverse=True)
        with ThreadPoolExecutor(max_workers=6) as executor:
            for index, record in enumerate(executor.map(fetch_record, ordered), 1):
                collected.append(record)
                if index % 20 == 0 or index == len(ordered):
                    print(f"  Fetched details for {index}/{len(ordered)} issues", flush=True)
    return collected


def excel_text(value: str) -> str:
    clean = INVALID_XML.sub("", value)
    if len(clean) <= EXCEL_TEXT_LIMIT:
        return clean
    return clean[: EXCEL_TEXT_LIMIT - 1] + "…"


def write_workbook(records: list[dict[str, Any]], output: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    sheet.append(HEADERS)
    for column in ("M", "N"):
        sheet.column_dimensions[column].width = 22

    for row_index, record in enumerate(records, 2):
        issue = record["issue"]
        comments = record["comments"]
        created = utc_datetime(issue["created_at"])
        closed = utc_datetime(issue["closed_at"])
        comment_text = f"\n{COMMENT_SEPARATOR}\n".join(
            f"Comment {i}: [{comment['created_at']}] {comment['user']['login']}\n{comment['body'] or ''}\n"
            for i, comment in enumerate(comments, 1)
        )
        values: list[Any] = [
            issue["html_url"], f"{record['repository'].split('/')[1]}#{issue['number']}",
            excel_text(issue["title"]), None, None, None, None,
            excel_text(issue["body"] or ""), excel_text(comment_text),
            round((closed - created).total_seconds() / 86400, 2),
            excel_text(", ".join(label["name"] for label in issue["labels"])),
            len(comments), created.replace(tzinfo=None), closed.replace(tzinfo=None),
        ]
        for column, value in enumerate(values, 1):
            cell = sheet.cell(row_index, column, value)
            if isinstance(value, str):
                cell.data_type = "s"  # Treat GitHub text as data, never as an Excel formula.
            if isinstance(value, datetime):
                cell.number_format = "yyyy-mm-dd hh:mm:ss"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.freeze_panes = "D2"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.stem + ".tmp.xlsx")
    workbook.save(temporary)
    workbook.close()
    temporary.replace(output)


def write_raw(records: list[dict[str, Any]], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    temporary.replace(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", action="append", help="Repository in owner/name format. Repeat to select multiple repositories. Defaults to the four study repositories.")
    parser.add_argument("--cutoff", type=date.fromisoformat, default=DEFAULT_CUTOFF,
                        help="Inclusive UTC closure date cutoff. Defaults to 2026-09-20.")
    parser.add_argument("--refresh-cache", action="store_true", help="Fetch new responses from GitHub instead of reading the local cache.")
    args = parser.parse_args()
    repos = list(dict.fromkeys(args.repo or DEFAULT_REPOS))
    for repo in repos:
        if not REPO_PATTERN.fullmatch(repo):
            parser.error(f"Invalid repository {repo!r}. Use owner/name format.")
    if args.cutoff < date(1970, 1, 1) or args.cutoff >= date.max:
        parser.error("The cutoff date is outside the supported range.")
    workbook_path = OUTPUT_DIR / "issue_candidates.xlsx"
    raw_path = OUTPUT_DIR / "issue_candidates.jsonl"
    api = GitHub(github_token(), CACHE_DIR, args.refresh_cache)
    records = collect(api, repos, args.cutoff)
    write_workbook(records, workbook_path)
    write_raw(records, raw_path)
    print(f"Saved {len(records)} candidate issues.\nExcel workbook: {workbook_path}\nRaw JSONL: {raw_path}")


if __name__ == "__main__":
    main()

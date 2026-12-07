"""Link execution and the page-reading tool exposed to the model."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup, NavigableString, Tag
from openai import APIError, OpenAI

from .core import Issue, Settings, now, write_json
from .docs import Documents
from .model import ChatModel, build_messages, create_client, read_prompt
from .pipeline import validate_answer


OFFICIAL_HOSTS = frozenset({
    "gofastmcp.com", "py.sdk.modelcontextprotocol.io",
    "ts.sdk.modelcontextprotocol.io", "csharp.sdk.modelcontextprotocol.io",
})


def run(issue: Issue, config: dict, model: ChatModel, _docs: Documents | None, directory: Path) -> dict:
    """Adapt tool-loop results to the shared batch, resume and export contract."""
    reader_directory = directory / "link_reader"
    entry_url = config["frameworks"][issue.framework]["link_entry_url"]
    state = run_issue(issue, model.settings, reader_directory, entry_url=entry_url, client=model.client)
    if state["status"] != "complete":
        raise RuntimeError(f"Link {state['status']}; see link_reader/result.json")
    result = {"final_answer": (reader_directory / "answer.md").read_text(encoding="utf-8")}
    validate_answer(result)
    write_json(directory / "final.json", result)
    return result


def initial_messages(issue: Issue, entry_url: str, max_reads: int) -> list[dict]:
    messages = build_messages("link.final", {"issue": issue.payload(), "doc_url": validate_url(entry_url)})
    messages[0]["content"] += "\n\n" + read_prompt("link.read_pages").format(max_reads=max_reads)
    return messages


def _run_attempt(issue: Issue, settings: Settings, directory: Path, entry_url: str, max_reads: int,
                 client: OpenAI | None = None, reader: PageReader | None = None) -> dict:
    messages = initial_messages(issue, entry_url, max_reads)
    page_tool = tool_schema()
    directory.mkdir(parents=True, exist_ok=False)
    write_json(directory / "issue.json", issue.payload())
    own_client, own_reader = client is None, reader is None
    client = client or create_client(settings)
    reader = reader or PageReader()
    started = time.monotonic()
    state = {"id": issue.id, "status": "running", "model_requests": 0,
             "tool_calls": 0, "successful_reads": 0, "page_errors": 0,
             "empty_responses": 0,
             "started_at": now()}
    write_json(directory / "result.json", state)
    try:
        for round_number in range(1, max_reads + 2):
            can_read = state["tool_calls"] < max_reads
            if not can_read:
                messages.append({"role": "user", "content": read_prompt("link.read_limit")})
            parameters = {**settings.parameters, "tools": [page_tool],
                          "tool_choice": "auto" if can_read else "none"}
            prefix = directory / f"round_{round_number:02d}"
            write_json(prefix.with_suffix(".request.json"), {
                "at": now(), "model": settings.model, "messages": messages, "parameters": parameters})
            state["model_requests"] += 1
            print(f"  模型请求 {state['model_requests']}，已调用页面工具 {state['tool_calls']}/{max_reads}", flush=True)
            tick = time.monotonic()
            try:
                response = client.chat.completions.create(model=settings.model, messages=messages, **parameters)
            except APIError as exc:
                error = {"error_type": type(exc).__name__, "status_code": getattr(exc, "status_code", None),
                         "request_id": getattr(exc, "request_id", None)}
                write_json(prefix.with_suffix(".error.json"), error)
                state["api_error"] = error
                raise RuntimeError(f"API request failed: {type(exc).__name__}") from None
            write_json(prefix.with_suffix(".response.json"), {
                "at": now(), "elapsed_seconds": time.monotonic() - tick, "response": response.model_dump()})
            choice = response.choices[0] if response.choices else None
            if choice is None:
                raise ValueError("No response choice")
            message = choice.message
            calls = message.tool_calls or []
            assistant = {"role": "assistant", "content": message.content}
            if calls:
                assistant["tool_calls"] = [call.model_dump(exclude_none=True) for call in calls]
            # Some reasoning providers require this field on subsequent tool turns.
            extra = getattr(message, "reasoning_content", None)
            if extra is not None:
                assistant["reasoning_content"] = extra
            messages.append(assistant)
            if not calls:
                state["finish_reason"] = choice.finish_reason
                if not (message.content or "").strip():
                    state["empty_responses"] += 1
                    (directory / "answer.md").write_text(message.content or "", encoding="utf-8")
                    state["status"] = "empty_response"
                    break
                if choice.finish_reason != "stop":
                    raise ValueError("Model did not return a complete final answer")
                (directory / "answer.md").write_text(message.content, encoding="utf-8")
                state["status"] = "complete"
                break
            if choice.finish_reason not in {"tool_calls", "stop"}:
                raise ValueError("Incomplete tool call response")
            if not can_read:
                raise ValueError("Model returned tool calls while tool_choice was none")
            for call in calls:
                if state["tool_calls"] >= max_reads:
                    result = {"error": {"type": "ReadLimitReached", "message": "No page reads remain"}}
                else:
                    state["tool_calls"] += 1
                    try:
                        args = json.loads(call.function.arguments)
                        if call.function.name != "read_page" or not isinstance(args, dict) or set(args) != {"url"} or not isinstance(args["url"], str):
                            raise ValueError("Expected read_page with one string url")
                        print(f"  读取页面 {state['tool_calls']}: {args['url']}", flush=True)
                        result = reader.read_page(args["url"])
                        if result["error"] is None:
                            state["successful_reads"] += 1
                        else:
                            state["page_errors"] += 1
                        raw = reader.raw_pages.get(validate_url(args["url"])) if result["error"] is None else None
                        if raw is not None:
                            (directory / f"page_{state['tool_calls']:02d}.raw").write_bytes(raw)
                    except (ValueError, TypeError) as exc:
                        state["page_errors"] += 1
                        result = {"error": {"type": "InvalidToolArguments", "message": str(exc)}}
                write_json(directory / f"tool_{round_number:02d}_{calls.index(call)+1:02d}.json", {
                    "tool_call": call.model_dump(), "result": result})
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "content": json.dumps(result, ensure_ascii=False)})
            write_json(directory / "result.json", state)
        else:
            raise ValueError("No final answer within the tool-round allowance")
    except KeyboardInterrupt:
        state["status"] = "interrupted"
        raise
    except Exception as exc:
        state.update(status="failed", error_type=type(exc).__name__,
                     error=str(exc).replace(settings.api_key, "[REDACTED]") if settings.api_key else str(exc))
        print(f"  失败：{state['error_type']}", flush=True)
    finally:
        state.update(finished_at=now(), elapsed_seconds=round(time.monotonic() - started, 3))
        write_json(directory / "conversation.json", messages)
        write_json(directory / "result.json", state)
        if own_reader:
            reader.close()
        if own_client:
            client.close()
    return state


def run_issue(issue: Issue, settings: Settings, directory: Path, *, entry_url: str, max_reads: int = 10,
              client: OpenAI | None = None, reader: PageReader | None = None,
              empty_retries: int = 1) -> dict:
    """Retry empty responses by starting a new whole issue attempt, never a saved turn."""
    if empty_retries < 0:
        raise ValueError("empty_retries must be nonnegative")
    directory.mkdir(parents=True, exist_ok=False)
    write_json(directory / "issue.json", issue.payload())
    started = time.monotonic()
    counts = ("model_requests", "tool_calls", "successful_reads", "page_errors", "empty_responses")
    state = {"id": issue.id, "status": "running", "started_at": now(),
             "retry_policy": "restart_whole_issue", "max_empty_retries": empty_retries,
             "max_reads_per_attempt": max_reads,
             "whole_issue_retries": 0, "attempts": [], **{key: 0 for key in counts}}
    write_json(directory / "result.json", state)
    try:
        for attempt_number in range(1, empty_retries + 2):
            attempt_dir = directory / f"attempt_{attempt_number:03d}"
            if attempt_number > 1:
                state["whole_issue_retries"] += 1
                print(f"  整题重跑 {attempt_number-1}/{empty_retries}：重新读取入口，不沿用对话或文档缓存", flush=True)
            write_json(directory / "result.json", state)
            interrupted = False
            # Share only the injected HTTP transport for tests, never page cache/raw_pages.
            fresh_reader = PageReader(client=reader.client) if reader is not None else None
            try:
                result = _run_attempt(issue, settings, attempt_dir, entry_url, max_reads, client, fresh_reader)
            except KeyboardInterrupt:
                result = json.loads((attempt_dir / "result.json").read_text(encoding="utf-8"))
                interrupted = True
            state["attempts"].append({"directory": attempt_dir.name, **result})
            state["status"] = result["status"]
            for key in counts:
                state[key] += result.get(key, 0)
            for key in ("finish_reason", "error", "error_type", "api_error"):
                if key in result:
                    state[key] = result[key]
                else:
                    state.pop(key, None)
            write_json(directory / "result.json", state)
            if interrupted:
                raise KeyboardInterrupt
            if result["status"] != "empty_response" or attempt_number == empty_retries + 1:
                if (attempt_dir / "answer.md").exists():
                    (directory / "answer.md").write_bytes((attempt_dir / "answer.md").read_bytes())
                break
    finally:
        state.update(finished_at=now(), elapsed_seconds=round(time.monotonic()-started, 3))
        write_json(directory / "result.json", state)
    return state


def tool_schema() -> dict:
    return {
        "type": "function",
        "function": {
            "name": "read_page",
            "description": read_prompt("link.tool_description"),
            "parameters": {
                "type": "object", "properties": {"url": {"type": "string"}},
                "required": ["url"], "additionalProperties": False,
            },
        },
    }


def validate_url(url: str) -> str:
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in OFFICIAL_HOSTS
            or parsed.username or parsed.password or parsed.port not in (None, 443)):
        raise ValueError("Only HTTPS URLs on the four official documentation hosts are supported")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))


def _render(node) -> str:
    if isinstance(node, NavigableString):
        return re.sub(r"\s+", " ", str(node))
    if not isinstance(node, Tag):
        return ""
    name = node.name
    if name == "pre":
        code = node.get_text("", strip=False)
        fence = "`" * max(3, 1 + max((len(x) for x in re.findall(r"`+", code)), default=0))
        return f"\n\n{fence}\n{code}\n{fence}\n\n"
    if name == "code":
        return "`" + node.get_text("", strip=False) + "`"
    if name == "br":
        return "\n"
    if name == "img":
        return node.get("alt", "")
    if name == "table":
        # Documentation generators may place source code inside table cells.
        # Rendering those as single-line cells would destroy Python indentation.
        if node.find("pre"):
            cells = [cell for cell in node.find_all(["th", "td"])
                     if cell.find_parent("table") is node]
            return "\n\n" + "\n\n".join(_render(cell) for cell in cells) + "\n\n"
        rows = []
        for row in node.find_all("tr"):
            cells = [" ".join(_render(c).split()).replace("|", "\\|")
                     for c in row.find_all(["th", "td"], recursive=False)]
            if cells:
                rows.append("| " + " | ".join(cells) + " |")
        return "\n\n" + "\n".join(rows) + "\n\n"
    body = "".join(_render(child) for child in node.children)
    if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        return "\n\n" + "#" * int(name[1]) + " " + body.strip() + "\n\n"
    if name == "li":
        return "\n- " + body.strip() + "\n"
    if name in {"p", "div", "section", "article", "ul", "ol", "blockquote"}:
        return "\n\n" + body.strip() + "\n\n"
    return body


def extract_page(text: str, content_type: str, base_url: str) -> dict:
    is_html = "html" in content_type or text.lstrip().lower().startswith(("<!doctype html", "<html"))
    links, seen = [], set()

    def add_link(label: str, href: str):
        url = urljoin(base_url, href)
        if urlsplit(url).scheme not in {"http", "https"} or url in seen:
            return
        seen.add(url)
        try:
            validate_url(url)
            readable = True
        except ValueError:
            readable = False
        links.append({"text": label, "url": url, "readable": readable})

    if not is_html:
        for match in re.finditer(r"\[([^\]\n]*)\]\(([^\s)]+)(?:\s+[^)]*)?\)", text):
            add_link(match[1], match[2].strip("<>"))
        for match in re.finditer(r"(?m)^\s*\[[^\]]+\]:\s*<?(https?://[^\s>]+)>?", text):
            add_link("reference", match[1])
        for match in re.finditer(r"https?://[^\s<>\[\]()`]+", text):
            add_link("", match[0].rstrip(".,;"))
        title_match = re.search(r"(?m)^#\s+(.+)$", text)
        return {"title": title_match[1] if title_match else "", "content": text,
                "links": links, "extraction": "plain_text", "code_blocks": text.count("```") // 2}

    soup = BeautifulSoup(text, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for node in soup.select("script, style, noscript, template, svg"):
        node.decompose()
    # Extract navigation links BEFORE removing navigation from the answer context.
    for link in soup.find_all("a", href=True):
        add_link(link.get_text(" ", strip=True), link["href"])
    main = soup.find("main") or soup.find("article") or soup.find(attrs={"role": "main"}) or soup.body or soup
    extraction = main.name
    for node in main.select("nav, footer, [role=navigation], button"):
        node.decompose()
    code_blocks = len(main.find_all("pre"))
    content = _render(main).strip()
    return {"title": title, "content": content, "links": links,
            "extraction": extraction, "code_blocks": code_blocks}


class PageReader:
    def __init__(self, timeout: float = 30, client: httpx.Client | None = None):
        self.client = client or httpx.Client(timeout=timeout, follow_redirects=False)
        self.owns_client = client is None
        self.cache: dict[str, dict] = {}
        self.raw_pages: dict[str, bytes] = {}

    def close(self):
        if self.owns_client:
            self.client.close()

    def read_page(self, url: str) -> dict:
        start = time.monotonic()
        result = {"requested_url": url, "final_url": url, "status_code": None,
                  "content_type": "", "title": "", "content": "", "links": [],
                  "truncated": False, "error": None, "redirects": [],
                  "download_bytes": 0, "content_chars": 0, "code_blocks": 0,
                  "cached": False, "warnings": []}
        try:
            current = validate_url(url)
            if current in self.cache:
                return {**self.cache[current], "requested_url": url, "cached": True, "elapsed_seconds": 0}
            cache_key = current
            for _ in range(6):
                result["final_url"] = current
                response = self.client.get(current, headers={
                    "User-Agent": "RQ5-LinkReader/0.1", "Accept": "text/html,text/markdown,text/plain"})
                result["status_code"] = response.status_code
                if response.is_redirect:
                    target = validate_url(urljoin(current, response.headers["location"]))
                    result["redirects"].append({"from": current, "to": target, "status": response.status_code})
                    current = target
                    continue
                result["content_type"] = response.headers.get("content-type", "").lower()
                result["download_bytes"] = len(response.content)
                self.raw_pages[cache_key] = response.content
                response.raise_for_status()
                if not any(t in result["content_type"] for t in ("text/", "application/xhtml+xml")):
                    raise ValueError("Unsupported content type; only HTML, Markdown and plain text are supported")
                if "html" in result["content_type"]:
                    redirect_soup = BeautifulSoup(response.text, "html.parser")
                    refresh = redirect_soup.find("meta", attrs={"http-equiv": re.compile("^refresh$", re.I)})
                    target_match = re.search(r"(?:^|;)\s*url\s*=\s*(.+)$", refresh.get("content", ""), re.I) if refresh else None
                    if target_match:
                        target = validate_url(urljoin(current, target_match[1].strip().strip("\"'")))
                        result["redirects"].append({"from": current, "to": target, "status": response.status_code, "kind": "meta_refresh"})
                        current = target
                        continue
                result.update(extract_page(response.text, result["content_type"], current))
                result["content_chars"] = len(result["content"])
                if result["content_chars"] < 100:
                    result["warnings"].append("Very little page text; may require JavaScript or be an empty page")
                break
            else:
                raise ValueError("Too many redirects")
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            result["error"] = {"type": type(exc).__name__, "message": str(exc)}
        result["elapsed_seconds"] = round(time.monotonic() - start, 3)
        if result["error"] is None:
            self.cache[cache_key] = result.copy()
        return result

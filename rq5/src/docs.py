from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

import httpx
from bs4 import BeautifulSoup

from .core import Issue, identifier_digest, now, write_json


def allowed_url(url: str, hosts: set[str]) -> str:
    p = urlsplit(url)
    if p.scheme != "https" or p.hostname not in hosts or p.username or p.password or p.port not in (None, 443):
        raise ValueError("Document URL outside permitted official hosts")
    if p.query or re.search(r"/(issues|pull|pulls|discussions)(/|$)", unquote(p.path), re.I):
        raise ValueError("Discussion pages and query URLs are not allowed")
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def parse_index(text: str, base: str, hosts: set[str], version: str) -> list[dict]:
    entries, seen = [], set()
    for match in re.finditer(r"\[([^\]\n]+)\]\(([^\s)]+)\)([^\n]*)", text):
        try:
            url = allowed_url(urljoin(base, match[2]), hosts)
        except ValueError:
            continue
        if url in seen or url.endswith(("llms.txt", "llms-full.txt")):
            continue
        seen.add(url)
        entries.append({"id": "D" + identifier_digest(url)[:14], "title": match[1][:240],
                        "url": url, "description": match[3].strip(" :")[:300], "index_version": version})
    return entries


def parse_sitemap(text: str, base: str, hosts: set[str], version: str) -> list[dict]:
    try:
        tree = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ValueError("Invalid XML sitemap") from exc
    if tree.tag.rsplit("}", 1)[-1] != "urlset":
        raise ValueError("Expected an XML sitemap URL set")
    entries = {}
    for loc in tree.findall("./{*}url/{*}loc"):
        if not (loc.text or "").strip():
            continue
        try:
            url = allowed_url(urljoin(base, loc.text.strip()), hosts)
        except ValueError:
            continue
        parts = unquote(urlsplit(url).path).strip("/").split("/")
        sections = [part.removesuffix(".html") for part in parts if part]
        title = " / ".join("API Reference" if part == "api" else part[:1].upper() + part[1:]
                           for part in sections) or "MCP TypeScript SDK Overview"
        entries[url] = {"id": "D" + identifier_digest(url)[:14], "title": title[:240],
                        "url": url, "description": "", "index_version": version}
    return list(entries.values())


def version_major(version: str | None) -> int | None:
    match = re.fullmatch(r"v?(\d+)(?:\.[0-9a-z*+_-]+)*", (version or "").strip().lower())
    return int(match[1]) if match else None


def fastmcp_index_label(url: str) -> str:
    """FastMCP publishes historical pages inside its shared online index."""
    match = re.match(r"/(?:docs/)?v(\d+)(?:/|$)", urlsplit(url).path)
    return f"v{int(match[1])}" if match else "current"


def typescript_index_label(url: str) -> str:
    # The official v1 site is served at the root; v2 and later are prefixed.
    match = re.match(r"/v(\d+)(?:/|$)", unquote(urlsplit(url).path))
    return f"v{int(match[1])}" if match else "v1"


def index_choices(issue: Issue, config: dict) -> list[tuple[str, str]]:
    indexes = config["frameworks"][issue.framework]["index_urls"]
    if issue.framework == "fastmcp":
        major = version_major(issue.version)
        if major is None:
            return list(indexes.items())
        current_major = config["frameworks"]["fastmcp"]["current_doc_major"]
        label = "current" if major == current_major else f"v{major}"
        return [(label, indexes[label])] if label in indexes else []
    if issue.framework == "typescript-sdk":
        major = version_major(issue.version)
        if major is None:
            return list(indexes.items())
        label = f"v{major}"
        return [(label, indexes[label])] if label in indexes else []
    if issue.framework == "python-sdk":
        version = (issue.version or "").strip().lower()
        if re.fullmatch(r"v?1(?:\.[0-9A-Za-z*+_-]+)*", version):
            return [("v1", indexes["v1"])]
        if re.fullmatch(r"v?2(?:\.[0-9A-Za-z*+_-]+)*", version):
            return [("current", indexes["current"])]
        return list(indexes.items())
    return list(indexes.items())


def extract_text(content: str, content_type: str) -> str:
    if "html" not in content_type and not content.lstrip().lower().startswith(("<!doctype html", "<html")):
        return content
    soup = BeautifulSoup(content, "html.parser")
    for element in soup.select("script, style, nav, footer, header"):
        element.decompose()
    return (soup.find("main") or soup.find("article") or soup).get_text("\n", strip=True)


class Documents:
    def __init__(self, issue: Issue, config: dict, directory: Path, client: httpx.Client | None = None):
        self.issue, self.config, self.directory = issue, config, directory
        self.hosts = set(config["frameworks"][issue.framework]["allowed_doc_hosts"])
        self.client = client or httpx.Client(timeout=30, follow_redirects=False)
        self.owns_client = client is None
        self.entries: list[dict] = []
        self.records: dict[str, dict] = {}
        self.errors: list[dict] = []

    def close(self) -> None:
        if self.owns_client:
            self.client.close()

    def fetch(self, url: str) -> tuple[str, str, str]:
        current = allowed_url(url, self.hosts)
        is_sitemap = (self.issue.framework == "typescript-sdk" and
                      url == self.config["frameworks"]["typescript-sdk"]["index_urls"]["v1"])
        accept = "text/plain,text/markdown,text/html" + (",application/xml,text/xml" if is_sitemap else "")
        for _ in range(5):
            with self.client.stream("GET", current, follow_redirects=False,
                                    headers={"User-Agent": "RQ5-Research/0.1", "Accept": accept}) as response:
                if response.is_redirect:
                    current = allowed_url(urljoin(current, response.headers["location"]), self.hosts)
                    continue
                response.raise_for_status()
                parts = []
                for part in response.iter_bytes():
                    parts.append(part)
                content_type = response.headers.get("content-type", "")
                allowed_types = ("text/", "application/xhtml", "application/xml") if is_sitemap else ("text/", "application/xhtml")
                if content_type and not any(t in content_type for t in allowed_types):
                    raise ValueError("Unsupported document content type")
                return b"".join(parts).decode("utf-8", errors="replace"), content_type, current
        raise ValueError("Too many document redirects")

    def catalog(self) -> list[dict]:
        if self.entries:
            return self.entries
        seen = set()
        choices = index_choices(self.issue, self.config)
        routing = {"framework": self.issue.framework, "requested_version": self.issue.version,
                   "selected_indexes": [label for label, _ in choices]}
        if self.issue.framework == "fastmcp":
            routing.update(current_doc_major=self.config["frameworks"]["fastmcp"]["current_doc_major"],
                           match_scope="major" if choices and version_major(self.issue.version) is not None else "unresolved")
        if not choices:
            self.errors.append({"stage": "index", "error_type": "UnsupportedDocumentationVersion"})
        sources = {}
        for version, url in choices:
            try:
                # Several version views may share one official index. Fetch once per issue.
                if url not in sources:
                    try:
                        sources[url] = self.fetch(url)
                    except (httpx.HTTPError, ValueError, KeyError) as exc:
                        sources[url] = exc
                source = sources[url]
                if isinstance(source, Exception):
                    raise source
                raw, content_type, final = source
                index_format = self.config["frameworks"][self.issue.framework].get("index_formats", {}).get(version, "llms_txt")
                if index_format == "sitemap_xml":
                    records = parse_sitemap(raw, final, self.hosts, version)
                else:
                    if "html" in content_type or raw.lstrip().lower().startswith("<!doctype"):
                        raise ValueError("Expected markdown index, received HTML")
                    records = parse_index(raw, final, self.hosts, version)
                if self.issue.framework == "fastmcp":
                    records = [entry for entry in records if fastmcp_index_label(entry["url"]) == version]
                    major = (self.config["frameworks"]["fastmcp"]["current_doc_major"]
                             if version == "current" else int(version[1:]))
                    for entry in records:
                        entry.update(documentation_major=major, version_scope="major")
                if self.issue.framework == "typescript-sdk":
                    if typescript_index_label(final) != version:
                        raise ValueError("Index redirect changed the documentation version")
                    records = [entry for entry in records if typescript_index_label(entry["url"]) == version]
                    for entry in records:
                        entry.update(documentation_major=int(version[1:]), version_scope="major",
                                     index_format=index_format)
                if not records:
                    raise ValueError("No permitted documentation links in index")
                write_json(self.directory / f"index_{version}.json", {
                    "url": url, "final_url": final, "retrieved_at": now(), "raw": raw,
                    "index_version": version, "entries": records})
                for entry in records:
                    if entry["id"] not in seen:
                        seen.add(entry["id"])
                        self.entries.append(entry)
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                self.errors.append({"stage": "index", "url": url, "index_version": version,
                                    "error_type": type(exc).__name__})
        write_json(self.directory / "catalog.json", {"routing": routing, "entries": self.entries, "errors": self.errors})
        if not self.entries:
            raise ValueError("No matching documentation index could be loaded; see catalog.json")
        return self.entries

    def read(self, ids: list[str]) -> list[dict]:
        lookup = {e["id"]: e for e in self.entries}
        results = []
        for entry_id in dict.fromkeys(ids):
            if entry_id not in lookup:
                raise ValueError("Model selected an unknown documentation id")
            if entry_id not in self.records:
                entry = lookup[entry_id]
                try:
                    raw, content_type, final = self.fetch(entry["url"])
                    if ((self.issue.framework == "fastmcp" and fastmcp_index_label(final) != entry["index_version"])
                            or (self.issue.framework == "typescript-sdk" and typescript_index_label(final) != entry["index_version"])):
                        raise ValueError("Document redirect changed the documentation version")
                    text = extract_text(raw, content_type)
                    if not text.strip():
                        raise ValueError("Empty document")
                    record = {**entry, "status": "ok", "final_url": final, "retrieved_at": now(),
                              "raw": raw, "text": text}
                except (httpx.HTTPError, ValueError, KeyError) as exc:
                    record = {**entry, "status": "error", "retrieved_at": now(), "error_type": type(exc).__name__}
                self.records[entry_id] = record
                write_json(self.directory / f"{entry_id}.json", record)
            record = self.records[entry_id]
            public = {k: v for k, v in record.items() if k not in {"raw", "text"}}
            if record["status"] == "ok":
                public["content"] = record["text"]
                public["truncated"] = False
            results.append(public)
        return results

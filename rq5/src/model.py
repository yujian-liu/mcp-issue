from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Callable, Protocol

from openai import APIError, OpenAI

from .core import ROOT, Settings, now, write_json


class Model(Protocol):
    def generate(self, stage: str, prompt: str, payload: dict, validate: Callable[[dict], None], directory: Path) -> dict: ...


def read_prompt(prompt: str) -> str:
    name, stage = prompt.split(".", 1)
    text = (ROOT / "prompts" / f"{name}.md").read_text(encoding="utf-8")
    # Consume the separator newline while retaining the original prompt text.
    sections = re.split(r"(?:\A|\n)## Stage `([a-z_]+)`\n", text)
    for section, content in zip(sections[1::2], sections[2::2]):
        if section == stage:
            return content
    raise ValueError(f"Prompt stage {stage!r} is missing from prompts/{name}.md")


def build_messages(prompt: str, payload: dict) -> list[dict]:
    if prompt == "link.final":
        issue = payload["issue"]
        task = read_prompt(prompt).format(
            framework=issue["framework"], title=issue["title"], content=issue["body"],
            doc_url=payload["doc_url"])
        return [{"role": "user", "content": task}]
    if prompt in {"base.final", "index.final", "mcpfix.final"}:
        issue = payload["issue"]
        task = read_prompt("base.final").format(
            framework=issue["framework"], title=issue["title"], content=issue["body"])
        if prompt == "base.final":
            return [{"role": "user", "content": task}]
        context = {k: v for k, v in payload.items() if k != "issue"}
        context["issue_version"] = issue.get("version")
        user_content = task + "\n\n" + read_prompt("common.supporting_material").format(
            material=json.dumps(context, ensure_ascii=False))
    else:
        user_content = json.dumps(payload, ensure_ascii=False)
    common = read_prompt("common.system")
    stage_task = read_prompt(prompt)
    if prompt == "mcpfix.branch":
        # Render only this placeholder; the JSON example contains literal braces.
        stage_task = stage_task.replace("{{hypothesis_id_json}}", json.dumps(payload["hypothesis"]["id"]))
    return [{"role": "system", "content": common + "\n\n" + stage_task},
            {"role": "user", "content": user_content}]


def parse_json(text: str) -> dict:
    clean = text.strip()
    if clean.startswith("```") and clean.endswith("```"):
        clean = clean.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    value = json.loads(clean)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def create_client(settings: Settings) -> OpenAI:
    return OpenAI(api_key=settings.api_key, base_url=settings.base_url,
                  timeout=settings.timeout, max_retries=settings.retries)


class ChatModel:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = create_client(settings)

    def close(self) -> None:
        self.client.close()

    def generate(self, stage: str, prompt: str, payload: dict, validate: Callable[[dict], None], directory: Path) -> dict:
        print(f"  阶段: {stage}", flush=True)
        messages = build_messages(prompt, payload)
        plain_answer = prompt in {"base.final", "index.final", "mcpfix.final", "link.final"}
        extras = dict(self.settings.parameters)
        if not plain_answer and self.settings.json_mode == "json_object":
            extras["response_format"] = {"type": "json_object"}
        # Only intermediate structured stages need a JSON format repair.
        for attempt in range(1 if plain_answer else 2):
            started = time.monotonic()
            prefix = directory / f"{stage}_attempt{attempt + 1}"
            write_json(prefix.with_suffix(".request.json"), {"at": now(), "model": self.settings.model,
                       "messages": messages, "parameters": extras})
            try:
                response = self.client.chat.completions.create(
                    model=self.settings.model, messages=messages, **extras)
            except APIError as exc:
                # Do not persist provider exception bodies or authentication headers.
                write_json(prefix.with_suffix(".error.json"), {
                    "error_type": type(exc).__name__, "status_code": getattr(exc, "status_code", None),
                    "request_id": getattr(exc, "request_id", None)})
                raise RuntimeError(f"API request failed ({type(exc).__name__}); see stage error record") from None
            choice = response.choices[0] if response.choices else None
            content = choice.message.content if choice else None
            write_json(prefix.with_suffix(".response.json"), {
                "at": now(), "elapsed_seconds": time.monotonic() - started,
                "model": response.model, "request_id": getattr(response, "_request_id", None),
                "usage": response.usage.model_dump() if response.usage else None,
                "finish_reason": choice.finish_reason if choice else None, "content": content})
            if not choice or choice.finish_reason != "stop" or not content:
                raise RuntimeError("Model did not return a complete text answer; check token budget or refusal")
            if plain_answer:
                parsed = {"final_answer": content}
                validate(parsed)
                write_json(directory / f"{stage}.json", parsed)
                return parsed
            try:
                parsed = parse_json(content)
                validate(parsed)
                write_json(directory / f"{stage}.json", parsed)
                return parsed
            except (ValueError, KeyError, TypeError) as exc:
                if attempt:
                    raise ValueError(f"Invalid structured output at {stage} after one repair") from None
                messages.extend([{"role": "assistant", "content": content},
                                 {"role": "user", "content": read_prompt("common.structure_repair").format(error=exc)}])
        raise RuntimeError("Unreachable")

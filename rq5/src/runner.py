from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

from .core import ROOT, RUN_MANIFEST_VERSION, SOURCE_DIR, Issue, Settings, now, read_manifest, write_json
from .docs import Documents
from .model import ChatModel
from .pipeline import run_issue
from .modes import mode_spec
from .workbook import WorkbookInput, export_run_workbook


def summarize(directory: Path) -> dict:
    manifest = read_manifest(directory)
    counts = {"complete": 0, "failed": 0, "interrupted": 0, "pending": 0}
    for item in manifest["issues"]:
        path = directory / item["folder"] / "result.json"
        status = json.loads(path.read_text(encoding="utf-8"))["status"] if path.exists() else "pending"
        counts[status] = counts.get(status, 0) + 1
    attempts = list(directory.glob("*/attempt_*"))
    responses = [p for attempt in attempts for p in attempt.rglob("*.response.json")]
    requests = [p for attempt in attempts for p in attempt.rglob("*.request.json")]
    tokens = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    usage_records = 0
    for path in responses:
        response = json.loads(path.read_text(encoding="utf-8"))
        usage = response.get("usage") or response.get("response", {}).get("usage")
        if usage:
            usage_records += 1
            for key in tokens:
                tokens[key] += usage.get(key) or 0
    result = {"run": directory.name, "mode": manifest["mode"], "model": manifest["settings"]["model"],
              "total": len(manifest["issues"]), **counts, "request_attempts": len(requests),
              "response_records": len(responses), "usage_records": usage_records,
              "reported_tokens": tokens, "updated_at": now()}
    export_record = directory / "table_export.json"
    if export_record.exists():
        result.update(json.loads(export_record.read_text(encoding="utf-8")))
    write_json(directory / "summary.json", result)
    return result


def run_batch(issues: list[Issue], config: dict, settings: Settings, directory: Path,
              mode: str = "mcpfix", resume: bool = False,
              workbook_input: WorkbookInput | None = None, *,
              model_factory: Callable[[Settings], ChatModel] | None = None,
              provenance: dict | None = None, implementation_files: tuple[Path, ...] = ()) -> dict:
    mode_config = mode_spec(mode)
    unsupported = {issue.framework for issue in issues} - mode_config["frameworks"]
    if unsupported:
        raise ValueError(f"Unsupported framework for {mode}: {', '.join(sorted(unsupported))}")
    uses_ts_docs = (mode != "base") and any(issue.framework == "typescript-sdk" for issue in issues)
    if uses_ts_docs and "typescript-sdk" not in config["frameworks"]:
        raise ValueError(f"The TypeScript SDK documentation must be configured for {mode}")
    if not uses_ts_docs and "typescript-sdk" in config["frameworks"]:
        # Include the TypeScript SDK documentation configuration only when the run uses it.
        config = {**config, "frameworks": {k: v for k, v in config["frameworks"].items() if k != "typescript-sdk"}}
    prompts = {name: (ROOT / "prompts" / name).read_text(encoding="utf-8")
               for name in mode_config["prompts"]}
    inputs = [issue.payload() for issue in issues]
    run_settings = {"mode": mode, "config": config, "settings": settings.public()}
    if provenance is not None:
        run_settings["provenance"] = provenance
    implementation = {name: (SOURCE_DIR / name).read_text(encoding="utf-8")
                      for name in mode_config.get("implementation", ())}
    implementation.update({path.name: path.read_text(encoding="utf-8") for path in implementation_files})
    manifest_path = directory / "manifest.json"
    if resume:
        manifest = read_manifest(directory)
        if manifest.get("implementation", []) != sorted(implementation) or any(
            (directory / "implementation" / name).read_text(encoding="utf-8") != content
            for name, content in implementation.items()
        ):
            raise ValueError("运行实现已变化，请新建运行目录。")
        saved_inputs = json.loads((directory / "inputs.json").read_text(encoding="utf-8"))
        saved_prompts = {path.name: path.read_text(encoding="utf-8")
                         for path in (directory / "prompts").glob("*.md")}
        saved_sheet = manifest.get("workbook_input", {}).get("sheet")
        current_sheet = workbook_input.sheet if workbook_input else None
        if (
            saved_inputs != inputs
            or saved_sheet != current_sheet
            or any(manifest.get(key) != run_settings.get(key) for key in ("mode", "config", "settings", "provenance"))
            or saved_prompts != prompts
        ):
            raise ValueError("续跑的样本、模型参数、配置或提示词已变化，请使用原设置或新建运行目录。")
    else:
        if directory.exists() and any(directory.iterdir()):
            raise ValueError("运行目录已有文件；续跑请加 --resume，新实验请换 --run-dir。")
        directory.mkdir(parents=True, exist_ok=True)
        manifest = {"created_at": now(), "format_version": RUN_MANIFEST_VERSION, **run_settings,
                    "frameworks": sorted(mode_config["frameworks"]),
                    "issues": [{"id": i.id, "folder": i.folder} for i in issues]}
        if workbook_input:
            manifest["workbook_input"] = {"sheet": workbook_input.sheet, "source": workbook_input.path}
            (directory / "input.xlsx").write_bytes(workbook_input.content)
        if implementation:
            manifest["implementation"] = sorted(implementation)
            (directory / "implementation").mkdir(exist_ok=True)
            for name, content in implementation.items():
                (directory / "implementation" / name).write_text(content, encoding="utf-8")
        write_json(manifest_path, manifest)
        write_json(directory / "inputs.json", inputs)
        for name, content in prompts.items():
            (directory / "prompts").mkdir(exist_ok=True)
            (directory / "prompts" / name).write_text(content, encoding="utf-8")

    model = None
    try:
        for index, issue in enumerate(issues, 1):
            folder = directory / issue.folder
            result_path = folder / "result.json"
            if result_path.exists() and json.loads(result_path.read_text(encoding="utf-8"))["status"] == "complete":
                print(f"[{index}/{len(issues)}] {issue.id}: 已完成，跳过", flush=True)
                continue
            if model is None:
                model = (model_factory or ChatModel)(settings)
            attempt_number = len(list(folder.glob("attempt_*"))) + 1
            attempt = folder / f"attempt_{attempt_number:03d}"
            attempt.mkdir(parents=True)
            docs = Documents(issue, config, attempt / "docs") if mode_config["docs"] else None
            record = {"issue_id": issue.id, "mode": mode,
                      "model": settings.model, "started_at": now(), "attempt": attempt.name}
            started = time.monotonic()
            print(f"[{index}/{len(issues)}] {issue.id}: 开始生成 ({mode})", flush=True)
            try:
                output = run_issue(issue, config, model, docs, attempt, mode)
                record.update(status="complete", final_answer=output["final_answer"], output=output)
                (folder / "answer.md").write_text(output["final_answer"], encoding="utf-8")
                print(f"[{index}/{len(issues)}] {issue.id}: 已保存", flush=True)
            except KeyboardInterrupt:
                record.update(status="interrupted", error="用户中断，可用 --resume 从当前题重新运行。")
                raise
            except Exception as exc:
                record.update(status="failed", error_type=type(exc).__name__, error=str(exc))
                print(f"[{index}/{len(issues)}] {issue.id}: 失败 ({type(exc).__name__})，继续下一题", flush=True)
            finally:
                record.update(finished_at=now(), elapsed_seconds=round(time.monotonic() - started, 3))
                write_json(attempt / "result.json", record)
                write_json(result_path, record)
                if docs:
                    docs.close()
    finally:
        if model:
            model.close()
        if workbook_input:
            try:
                table = export_run_workbook(directory)
                export_record = {"result_workbook": str(table.resolve())}
                print(f"结果表格: {table.resolve()}", flush=True)
            except Exception as exc:
                export_record = {"table_error": f"{type(exc).__name__}: {exc}"}
                print(f"表格导出失败，JSON/Markdown 结果已保留: {exc}", flush=True)
            write_json(directory / "table_export.json", export_record)
        summary = summarize(directory)
    return summary

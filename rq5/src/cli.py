from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .core import ROOT, Settings, load_config, write_json
from .modes import available_modes
from .runner import run_batch, summarize
from .workbook import export_run_workbook, read_workbook_input


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Reproduce RQ5 using an experiment workbook.")
    commands = p.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="Generate fix recommendations using the configured model")
    run.add_argument("--input", type=Path, required=True,
                     help="One of data/RQ5_Gemini.xlsx, data/RQ5_gpt.xlsx, or data/RQ5_Qwen.xlsx")
    run.add_argument("--sheet", help="Worksheet name (defaults to the active sheet)")
    run.add_argument("--config", type=Path, default=ROOT / "config/experiment.json")
    run.add_argument("--env", type=Path, default=ROOT / ".env")
    run.add_argument("--mode", choices=available_modes(), default="mcpfix")
    run.add_argument("--run-dir", type=Path, help="Run records directory (defaults to rq5/runs/<timestamp>_<mode>)")
    run.add_argument("--resume", action="store_true", help="Resume the run in --run-dir and skip completed issues")
    run.add_argument("--limit", type=int, help="Run at most the first N selected issues")
    run.add_argument("--ids", nargs="+", help="Run only these issue IDs, such as fastmcp-123 python-sdk-456")

    table = commands.add_parser("table", help="Replace rq5/runs/<mode>/<input filename> using an existing run")
    table.add_argument("--run-dir", type=Path, required=True)
    status = commands.add_parser("status", help="Show run progress and reported token usage")
    status.add_argument("--run-dir", type=Path, required=True)
    return p


def main(argv: list[str] | None = None, *, batch_runner: Callable | None = None) -> int:
    p = parser()
    args = p.parse_args(argv)
    try:
        if args.command == "run":
            if args.resume and args.run_dir is None:
                p.error("--resume requires --run-dir")
            issues, workbook_input = read_workbook_input(args.input, args.mode, args.sheet)
            if args.ids:
                unknown = set(args.ids) - {i.id for i in issues}
                if unknown:
                    p.error(f"Unknown issue IDs: {', '.join(sorted(unknown))}")
                issues = [i for i in issues if i.id in args.ids]
            if args.limit is not None:
                if args.limit < 1:
                    p.error("--limit must be positive")
                issues = issues[:args.limit]
            directory = args.run_dir or ROOT / "runs" / (datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + args.mode)
            execute = batch_runner or run_batch
            result = execute(issues, load_config(args.config), Settings.load(args.env), directory,
                             args.mode, args.resume, workbook_input)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            print(f"Run directory: {directory.resolve()}")
            return 1 if result["failed"] or result["interrupted"] or result.get("table_error") else 0
        elif args.command == "table":
            target = export_run_workbook(args.run_dir)
            write_json(args.run_dir / "table_export.json", {"result_workbook": str(target.resolve())})
            summarize(args.run_dir)
            print(f"Result workbook: {target.resolve()}")
        else:
            result = summarize(args.run_dir)
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except KeyboardInterrupt:
        print("Run interrupted. Continue with the same arguments and --resume.")
        return 130
    except (OSError, ValueError, KeyError) as exc:
        print(f"Error: {exc}")
        return 1
    return 0

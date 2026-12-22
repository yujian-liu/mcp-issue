"""Reproduce Table II: FFH tests across the four MCP frameworks.

Install dependencies with python -m pip install -r requirements.txt.
Verified with NumPy 2.1.3, SciPy 1.15.3, and openpyxl 3.1.5.
Run: python ffh.py

The default input is data/issues.xlsx and the output is data/ffh.csv.
The symptom analysis uses all issues. Only the root cause analysis excludes
issues whose Root Cause is Unknown.
"""

from __future__ import annotations

import argparse
import csv
import re
from collections import Counter
from itertools import combinations
from pathlib import Path

import numpy as np
from openpyxl import load_workbook
from scipy.special import gammaln
from scipy.stats import chi2_contingency, random_table


ROOT = Path(__file__).resolve().parent
SEED = 2026
SIMULATIONS = 500_000
BATCH_SIZE = 10_000

# Keep the framework and category order used in the paper's Monte Carlo run.
FRAMEWORKS = {
    "fastmcp": "FastMCP",
    "python-sdk": "Python-SDK",
    "typescript-sdk": "TypeScript-SDK",
    "csharp-sdk": "C#-SDK",
}
CATEGORIES = {
    "Symptom": (
        "Functional Failure",
        "Connection Failure",
        "Build Failure",
        "Crash",
        "Hang",
        "Multi-instance Failures",
        "Performance Issue",
    ),
    "Root Cause": (
        "Server Implementation Error",
        "Client Implementation Error",
        "Transport Error",
        "Third-Party Application Error",
        "LLM Error",
        "Dependency Error",
        "Configuration Error",
        "Version Error",
        "Framework Usage Deviation",
    ),
}


def load_tables(path: Path) -> tuple[dict[str, np.ndarray], int]:
    counts = {dimension: Counter() for dimension in CATEGORIES}
    seen: set[tuple[str, int]] = set()
    excluded = 0
    workbook = load_workbook(path, read_only=True)
    try:
        rows = workbook.active.iter_rows(values_only=True)
        headers = next(rows, ())
        columns = {}
        for name in ("Number", *CATEGORIES):
            if headers.count(name) != 1:
                raise ValueError(f"Expected exactly one {name!r} column in {path.name}")
            columns[name] = headers.index(name)

        for line, row in enumerate(rows, start=2):
            if all(value is None for value in row):
                continue
            identifier = str(row[columns["Number"]] or "").strip()
            match = re.fullmatch(r"([^#\s]+)#([0-9]+)", identifier)
            if match is None or match[1].lower() not in FRAMEWORKS:
                raise ValueError(f"Row {line}: unexpected issue number {identifier!r}")
            repo = match[1].lower()
            issue = (repo, int(match[2]))
            if issue in seen:
                raise ValueError(f"Row {line}: duplicate issue number {identifier!r}")
            seen.add(issue)

            for dimension, categories in CATEGORIES.items():
                label = str(row[columns[dimension]] or "").strip()
                if dimension == "Root Cause" and label == "Unknown":
                    excluded += 1
                    continue
                if label not in categories:
                    raise ValueError(f"Row {line}: invalid {dimension} label {label!r}")
                counts[dimension][repo, label] += 1
    finally:
        workbook.close()

    tables = {
        dimension: np.array(
            [[counts[dimension][repo, label] for label in labels] for repo in FRAMEWORKS],
            dtype=np.int64,
        )
        for dimension, labels in CATEGORIES.items()
    }
    return tables, excluded


def ffh_test(table: np.ndarray, seed: np.random.SeedSequence) -> tuple[float, float]:
    """Return the probability-ordered Monte Carlo p-value and Cramer's V."""
    table = table[:, table.sum(axis=0) > 0]
    row_totals, column_totals = table.sum(axis=1), table.sum(axis=0)
    if table.shape[1] < 2 or np.any(row_totals == 0):
        raise ValueError("Each comparison requires nonempty frameworks and at least two categories")

    # With fixed margins, larger log-factorial sums mean lower table probability.
    rng = np.random.default_rng(seed)
    observed_weight = float(gammaln(table + 1).sum())
    extreme = 0
    for start in range(0, SIMULATIONS, BATCH_SIZE):
        samples = random_table.rvs(
            row_totals,
            column_totals,
            size=min(BATCH_SIZE, SIMULATIONS - start),
            method="patefield",
            random_state=rng,
        )
        weights = gammaln(samples + 1).sum(axis=(1, 2))
        extreme += int(np.count_nonzero(weights >= observed_weight - 1e-10))

    p_value = (extreme + 1) / (SIMULATIONS + 1)
    chi_square = chi2_contingency(table, correction=False).statistic
    cramers_v = float(np.sqrt(chi_square / (table.sum() * (min(table.shape) - 1))))
    return p_value, cramers_v


def apply_holm(results: list[dict]) -> None:
    """Apply Holm-Bonferroni correction to one family of comparisons."""
    running_max = 0.0
    for remaining, row in zip(
        range(len(results), 0, -1), sorted(results, key=lambda result: result["FFH p"])
    ):
        running_max = max(running_max, row["FFH p"] * remaining)
        row["Adjusted p"] = min(1.0, running_max)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", type=Path, default=ROOT / "data" / "issues.xlsx")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "ffh.csv")
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("The input workbook and output CSV must use different paths")

    try:
        tables, excluded = load_tables(args.input)
        sample_sizes = {dimension: int(table.sum()) for dimension, table in tables.items()}
        print(
            f"Symptoms: {sample_sizes['Symptom']} issues. "
            f"Root causes: {sample_sizes['Root Cause']} issues "
            f"({excluded} with an unknown root cause excluded from this analysis)."
        )
        print(f"Seed {SEED}, {SIMULATIONS:,} simulations per comparison.")

        framework_names = tuple(FRAMEWORKS.values())
        pairs = list(combinations(range(len(framework_names)), 2))
        overall_tests, pairwise_tests = [], []
        dimension_seeds = np.random.SeedSequence(SEED).spawn(len(tables))
        for (dimension, table), dimension_seed in zip(tables.items(), dimension_seeds):
            overall_seed, *pair_seeds = dimension_seed.spawn(1 + len(pairs))
            p_value, cramers_v = ffh_test(table, overall_seed)
            overall_tests.append({"Dimension": dimension, "Comparison": "Overall",
                                  "N": sample_sizes[dimension], "FFH p": p_value, "Cramer's V": cramers_v})
            dimension_results = []
            for (a, b), pair_seed in zip(pairs, pair_seeds):
                pair_table = table[[a, b]]
                p_value, cramers_v = ffh_test(pair_table, pair_seed)
                dimension_results.append({
                    "Dimension": dimension,
                    "Comparison": f"{framework_names[a]} vs. {framework_names[b]}",
                    "N": int(pair_table.sum()),
                    "FFH p": p_value,
                    "Cramer's V": cramers_v,
                })
            apply_holm(dimension_results)
            pairwise_tests.append(sorted(dimension_results, key=lambda row: row["FFH p"]))

        apply_holm(overall_tests)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        columns = ("Dimension", "Comparison", "N", "FFH p", "Adjusted p", "Cramer's V")
        with args.output.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            for overall, pairwise in zip(overall_tests, pairwise_tests):
                writer.writerows([overall, *pairwise])
                print(f"{overall['Dimension']}: adjusted p = {overall['Adjusted p']:.4f}")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Error: {error}\n")
    print(f"Table II results saved to {args.output.resolve()}")


if __name__ == "__main__":
    main()

# MCP Application Development Issues

This repository contains annotated GitHub issues, scripts for issue collection and statistical analysis, and model responses with human judgments for RQ5.

## Files

| File | Contents |
| --- | --- |
| [`data/issues.xlsx`](data/issues.xlsx) | 485 issues from FastMCP, Python-SDK, TypeScript-SDK, and C#-SDK. Each issue has one `Symptom` and one `Root Cause` label. |
| [`ANNOTATION_GUIDELINES.md`](ANNOTATION_GUIDELINES.md) | Label definitions, examples, and annotation rules |
| [`collect_issues.py`](collect_issues.py) | Collects candidate issues and comments from GitHub |
| [`.env.example`](.env.example) | GitHub token template for issue collection |
| [`requirements.txt`](requirements.txt) | Python dependencies for both scripts |
| [`ffh.py`](ffh.py) | Compares symptom and root cause distributions across frameworks |
| [`data/ffh.csv`](data/ffh.csv) | Sample sizes, raw and adjusted *p*-values, and Cramér’s V for 14 comparisons |
| [`data/RQ5_Gemini.xlsx`](data/RQ5_Gemini.xlsx) | Gemini-3.5-Flash-Lite responses and judgments |
| [`data/RQ5_gpt.xlsx`](data/RQ5_gpt.xlsx) | GPT-5.4 responses and judgments |
| [`data/RQ5_Qwen.xlsx`](data/RQ5_Qwen.xlsx) | Qwen3.5-Plus responses and judgments |

## Setup

Run the commands from the repository root. The statistical script was tested with Python 3.13.

```bash
python -m pip install -r requirements.txt
```

## Run the statistical tests

```bash
python ffh.py
```

The script reads `data/issues.xlsx` and writes `data/ffh.csv`. It uses all 485 issues for symptoms and excludes the 25 issues labeled `Unknown` from the root cause analysis. Use `--output` to save a separate CSV.

For each dimension, the script runs one overall Fisher–Freeman–Halton test and six pairwise tests using 500,000 Monte Carlo simulations per comparison and seed `2026`. It applies the Holm–Bonferroni correction jointly to the two overall tests and separately to each set of six pairwise tests.

## Collect candidate issues

Copy `.env.example` to `.env` and set `GITHUB_TOKEN`, or use an authenticated GitHub CLI session. Only collection requires GitHub access.

```bash
python collect_issues.py
```

By default, the script searches the four repositories for issues closed by December 1, 2026 (UTC), using the `bug` label and bug-related keywords. It removes duplicates and keeps issues with at least one comment and no directly linked pull request.

A successful run replaces `data/issue_candidates.xlsx` and `data/issue_candidates.jsonl`. The annotated workbook `data/issues.xlsx` stays unchanged.

## Read the RQ5 workbooks

The three workbooks cover the same 103 issues. Match rows by `URL`. Each method (Base, Link, Index, and MCPFix) has an `Answer` column for the retained response and a `Judge` column for its human judgment.

- `T` means the explanation or code example covers all key operations in the reference fix documented in the issue discussion.
- `F` means neither covers all key operations.

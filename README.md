# Replication Package for the Study of MCP Application Development Issues

This repository contains the replication package for *Beyond the Protocol: Understanding and Addressing Issues in Model Context Protocol Application Development*. The study analyzes issues reported by developers using MCP SDKs and frameworks. It examines symptoms, root causes, associations between categories, trends over time, and patterns in issue discussion and closure. It also evaluates MCPFix, a documentation-guided method for generating fix recommendations.

## Data and Reproduction Resources

| Material | Files | Purpose |
| --- | --- | --- |
| Annotated data for RQ1–RQ4 | [`data/issues.xlsx`](data/issues.xlsx) | 457 annotated issues for verifying results on symptoms, root causes, temporal trends, and discussion activity |
| Symptom and root cause annotation | [`ANNOTATION_GUIDELINES.md`](ANNOTATION_GUIDELINES.md) | Label definitions, rules for distinguishing categories, and review procedures |
| Candidate issue collection | [`collect_issues.py`](collect_issues.py), [`.env.example`](.env.example) | Collects candidate issues from GitHub and exports a workbook and raw records |
| Cross-framework comparisons in Table II | [`ffh.py`](ffh.py), [`data/ffh.csv`](data/ffh.csv) | Reproduces the Fisher–Freeman–Halton tests, adjusted *p*-values, and Cramér’s V |
| Fix recommendations and human judgments for RQ5 | Three RQ5 workbooks in [`data/`](data/) | Records generated answers and human judgments for the same 58 issues across three models |
| RQ5 implementation | [`rq5/run.py`](rq5/run.py), [`rq5/config/experiment.json`](rq5/config/experiment.json), [`rq5/prompts/`](rq5/prompts/), [`rq5/src/`](rq5/src/) | Runs Base, Link, Index, and MCPFix and records the configuration, prompts, and outputs |

The main dataset includes 183 issues from FastMCP, 111 from Python-SDK, 86 from TypeScript-SDK, and 77 from C#-SDK. Each issue has one `Symptom` label and one `Root Cause` label. Use `Created At (UTC)`, `Closed At (UTC)`, `Duration (days)`, and `Comment Count` to verify temporal trends, time to closure, and discussion activity.

## Environment and Dependencies

Run all commands from the repository root. The statistical script was verified with Python 3.13, NumPy 2.1.3, SciPy 1.15.3, and openpyxl 3.1.5.

Install the collection and statistical analysis dependencies from [`requirements.txt`](requirements.txt).

```bash
python -m pip install -r requirements.txt
```

Install the RQ5 dependencies from [`rq5/requirements.txt`](rq5/requirements.txt).

```bash
python -m pip install -r rq5/requirements.txt
```

You can inspect the released data and judgments and run the statistical tests offline. Collecting candidate issues again requires a GitHub token. Generating new RQ5 answers requires a model API key.

## Reproducing the Statistical Tests in Table II

```bash
python ffh.py
```

The script reads `data/issues.xlsx` and excludes the 22 issues labeled `Unknown` in `Root Cause` from both analyses, leaving 435 issues. For each dimension, it performs one overall comparison and six pairwise comparisons. It uses the fixed random seed `2026` and 500,000 Monte Carlo simulations per comparison. The results are written to `data/ffh.csv` and include unadjusted *p*-values, Holm–Bonferroni-adjusted *p*-values, and Cramér’s V.

## Recollecting Candidate Issues

For initial setup, copy the root-level `.env.example` to `.env` and fill in `GITHUB_TOKEN`. You can also set the token as an environment variable or use an authenticated GitHub CLI session.

```bash
python collect_issues.py
```

By default, the script queries `PrefectHQ/fastmcp`, `modelcontextprotocol/python-sdk`, `modelcontextprotocol/typescript-sdk`, and `modelcontextprotocol/csharp-sdk`. It combines results from bug-label and keyword searches and removes duplicates. It retains issues that were closed by the end of September 20, 2026 (UTC), have at least one comment, and have no directly linked pull request.

The script writes `data/issue_candidates.xlsx` and `data/issue_candidates.jsonl`, replacing existing files at those paths.

## Verifying and Running RQ5

The three workbooks use the same 58 issues, including 33 from FastMCP, 16 from Python-SDK, and 9 from TypeScript-SDK. In the released workbooks, the `* Answer` columns contain the final fix recommendations, and the `* Judge` columns contain the human judgments. Annotators compare each recommendation with the reference fix documented in the issue discussion. They assign `T` if the recommendation covers all key operations and `F` otherwise. Accuracy for each method is the number of `T` judgments divided by 58.

The table below shows the counts of correct recommendations reported in Table III. Each count is out of 58.

| Model used in the study | Workbook | Base | Link | Index | MCPFix |
| --- | --- | ---: | ---: | ---: | ---: |
| Gemini-3.5-Flash-Lite | [`data/RQ5_Gemini.xlsx`](data/RQ5_Gemini.xlsx) | 21 | 24 | 31 | 35 |
| GPT-5.4 | [`data/RQ5_gpt.xlsx`](data/RQ5_gpt.xlsx) | 26 | 33 | 36 | 39 |
| Qwen3.5-Plus | [`data/RQ5_Qwen.xlsx`](data/RQ5_Qwen.xlsx) | 23 | 27 | 28 | 36 |

For initial setup, copy [`rq5/.env.example`](rq5/.env.example) to `rq5/.env`. Fill in your provider’s API key (`RQ5_API_KEY`) and official model ID (`RQ5_MODEL`), and explicitly set `RQ5_BASE_URL` in the same file. The program uses an OpenAI-compatible Chat Completions interface.

For each run, make sure the configured model matches the workbook selected with `--input`.

### Generating Fix Recommendations

The following commands use the GPT-5.4 workbook. To run the same workflow with another model, update `RQ5_MODEL` and select the corresponding input workbook.

```bash
python rq5/run.py run --input data/RQ5_gpt.xlsx --mode base
python rq5/run.py run --input data/RQ5_gpt.xlsx --mode link
python rq5/run.py run --input data/RQ5_gpt.xlsx --mode index
python rq5/run.py run --input data/RQ5_gpt.xlsx --mode mcpfix
```

| Method | Workflow |
| --- | --- |
| Base | Generates a fix recommendation from the framework name, issue title, and issue body |
| Link | Starts from the official documentation entry point and uses a page-reading tool as needed before generating a recommendation |
| Index | Selects pages from a versioned documentation index and generates a recommendation after reading those pages |
| MCPFix | Selects documentation for each root cause hypothesis, develops candidate fixes independently, retrieves additional evidence as needed, and synthesizes a final recommendation |

## Citation

If you use the data or code, please cite the paper and its replication package. Yujian Liu, Guancheng Lu, Jacky Wai Keung, Xiao Yu, Xing Hu, and Xin Xia. *Beyond the Protocol: Understanding and Addressing Issues in Model Context Protocol Application Development*. [Replication package](https://github.com/yujian-liu/mcp-issue)

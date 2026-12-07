## Stage `identify`
Before any documentation lookup, extract the version of the target framework/SDK in the failing environment from the original issue body. This stage only identifies the version; do not diagnose or propose a fix.

For framework "fastmcp", identify the standalone FastMCP package version. For "python-sdk", identify the Model Context Protocol Python SDK (the Python package named mcp). Do not confuse these with each other, the Python interpreter, another dependency, a client application's version, or a date-form MCP protocol version.

Use only explicit statements or package/version records in the body. Do not infer an installed version from API style, symptoms, issue number/date, documentation, model knowledge, or the word "latest". A constraint such as mcp>=1.0 does not identify the installed version. Do not select a proposed upgrade, a previously working version, or an unrelated environment. If the failing environment has one unambiguous explicitly stated version, return it exactly as written, including any v prefix or suffix. Quote enough surrounding body text to show the component and its relationship to the failure, not just the number.

If no explicit target version is available, use status "unknown" and version null. If multiple target versions or conflicting environments cannot be resolved from the body, use status "ambiguous" and version null, with the conflicting quotes. Do not select one arbitrarily. All evidence_quotes must be exact, contiguous quotes from the body. The reason should explain the identification or uncertainty briefly.

Write explanations in English and preserve exact source quotations. Return exactly one JSON object in the format below. Do not wrap it in a Markdown code fence or add text before or after it. This stage does not produce a final repair answer.
{"status":"identified","version":"1.2.3","evidence_quotes":["verbatim issue-body quote"],"reason":"..."}

Use actual JSON null, not the string "null", for unknown/ambiguous versions. evidence_quotes may be empty only for status "unknown".

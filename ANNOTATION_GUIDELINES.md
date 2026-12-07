# Symptom and Root Cause Annotation Guidelines for MCP Development Issues

## 1. Annotation Unit and Output

These guidelines cover **symptom** and **root cause** annotation for MCP development issues. They accompany Section III-B (annotation procedure), Section IV-A (symptom taxonomy), and Section IV-B (root cause taxonomy) of the paper. The annotation unit is a GitHub issue, identified by its `URL`. The dataset contains 457 issues from FastMCP, Python-SDK, TypeScript-SDK, and C#-SDK. Assign one symptom label and one root cause label to each issue. Use the English label values exactly as written below. [Issue dataset](data/issues.xlsx)

| Field | What to record |
| --- | --- |
| `Symptom` | The main failure observed by the developer. Identify what the application was expected to do and what actually happened. |
| `Root Cause` | The primary cause supported by the evidence. Identify the behavior, implementation, or condition that led to the failure. |
| `Notes` | When re-annotating, use the working copy to record where the evidence appears and why you chose a label. |

## 2. Annotation Procedure

1. **Identify the main failure.** Read the `Title` and `Body` for expected and actual behavior, reproduction steps, logs, and code. Identify what the developer was trying to do, when the failure occurred, and what state the application was in afterward.
2. **Find diagnostic evidence.** Look in `Comments` for reproduction results, comparisons, specific logs or code locations, and changes the reporter confirmed were effective. Open the original issue using its `URL` if you need more context. Words in the title such as “crash” or “hang,” GitHub `Labels`, status codes, and the issue's closure status can help locate relevant evidence. Base the annotation on the details in the issue body and discussion.
3. **Assign the two labels separately.** Use the observed behavior to identify the symptom and the evidence that explains it to identify the root cause. When several symptoms occur, select the one that best matches the main failure and the conditions under which it can be reproduced. When several factors form a causal chain, select the factor that best explains the main failure and is supported by diagnostic evidence. Record other factors for review.
4. **Flag cases that cannot yet be classified.** During independent annotation, enter `Undecided` for the affected field in the working copy if the evidence is insufficient or the current categories do not cover the case. Record the relevant evidence and why a label could not be assigned.
5. **Discuss the cases and assign final labels.** After each round, jointly review cases marked `Undecided` and reread the original issue and discussion. Revise or add categories as needed and revisit earlier cases affected by the changes. Assign the final label once the category is established. If the root cause category remains unresolved after discussion, enter `Unknown` in `Root Cause`.

## 3. Symptom Taxonomy (`Symptom`)

| Label | Decision rule | Example from the dataset |
| --- | --- | --- |
| `Functional Failure` | The application continues running, but a function behaves unexpectedly. Examples include incorrect results, omitted operations, and incorrect tool call arguments. | After switching to a smaller model, a previously working tool call has incorrect arguments. [FastMCP #2044](https://github.com/PrefectHQ/fastmcp/issues/2044) |
| `Connection Failure` | The client fails to establish a session or communicate with the server. This includes failures to access tools or resources that can be traced to the communication step. | The client encounters an error while trying to establish a Streamable HTTP session. [Python-SDK #940](https://github.com/modelcontextprotocol/python-sdk/issues/940) |
| `Build Failure` | An error during installation, compilation, initialization, or startup prevents the application from entering normal operation. | Running the client script raises an import error. [Python-SDK #1101](https://github.com/modelcontextprotocol/python-sdk/issues/1101) |
| `Crash` | The program terminates unexpectedly during execution, with a failure signal, error message, or corresponding log entry. | Running the program in a compiled environment triggers a segmentation fault (SIGSEGV). [FastMCP #2138](https://github.com/PrefectHQ/fastmcp/issues/2138) |
| `Hang` | The program or request remains waiting and cannot complete or make further progress. | The context manager hangs when using `NpxStdioTransport`. [FastMCP #320](https://github.com/PrefectHQ/fastmcp/issues/320) |
| `Performance Issue` | The function completes correctly, but its runtime or memory use is substantially higher than expected. | Tool responses are noticeably slower when using a proxy. [FastMCP #1583](https://github.com/PrefectHQ/fastmcp/issues/1583) |
| `Multi-instance Failures` | A service fails when deployed with multiple replicas or worker processes, and the evidence links the failure to the multi-instance deployment. | The service works with one replica, but requests return HTTP 400 with two replicas. [FastMCP #1640](https://github.com/PrefectHQ/fastmcp/issues/1640) |

**Distinguishing similar symptoms**

- **Build failure and crash.** Use `Build Failure` when an import or initialization error prevents the application from starting normally. Use `Crash` when the application terminates unexpectedly after entering normal operation. Determine the label from the stage at which the failure occurs.
- **Connection failure, functional failure, and hang.** Use `Connection Failure` when session establishment or message exchange fails. Use `Functional Failure` when the session remains usable and the interaction completes with an incorrect result. Use `Hang` when the main symptom is a request that keeps waiting and prevents progress, including when the block occurs during communication.
- **Hang and performance issue.** Use `Performance Issue` when the operation completes correctly but takes substantially longer or uses substantially more memory. Use `Hang` when the evidence shows a persistent block or a failure to make progress or complete normally. Interpret an isolated timeout in the context of the reproduction.
- **Multi-instance failure and the resulting error.** Use `Multi-instance Failures` when reproduction clearly depends on the number of replicas or workers. If the evidence gives only the deployment setup or error code, classify the observed failure.

## 4. Root Cause Taxonomy (`Root Cause`)

| Label | Decision rule | Example from the dataset |
| --- | --- | --- |
| `Server Implementation Error` | The implementation logic of the MCP server, a tool, or a resource is incorrect. Subcategories cover server, tool, and resource implementation errors. | The server code writes logs to standard output over stdio, interfering with protocol message parsing. [TypeScript-SDK #244](https://github.com/modelcontextprotocol/typescript-sdk/issues/244) |
| `Client Implementation Error` | The client implements session creation, request construction, data transfer, or result handling incorrectly. | The client passes all return values from the transport API to `ClientSession`. The extra third value causes an exception. [Python-SDK #940](https://github.com/modelcontextprotocol/python-sdk/issues/940) |
| `Transport Error` | The client or server uses an unsuitable transport, the transport mechanism does not fit the deployment scenario, or the application code sets a parameter that controls transport behavior incorrectly. | Requests intermittently return HTTP 400 with multiple workers. Setting `stateless_http=True` in the application code resolves the issue. [Python-SDK #1275](https://github.com/modelcontextprotocol/python-sdk/issues/1275) |
| `Third-Party Application Error` | The failure originates in the behavior of a third-party host, IDE, or application that integrates MCP. | Windsurf mishandles a tool's input schema. A fix in Windsurf resolves the issue. [TypeScript-SDK #800](https://github.com/modelcontextprotocol/typescript-sdk/issues/800) |
| `LLM Error` | The evidence traces the failure to model behavior during an MCP interaction, such as generating incorrect or missing tool arguments. | A particular model omits a required argument when calling a tool with multiple parameters in streaming mode. [C#-SDK #674](https://github.com/modelcontextprotocol/csharp-sdk/issues/674) |
| `Dependency Error` | A defective dependency, an import from the wrong package, or a conflict between dependency version constraints causes the failure. Subcategories cover third-party dependency defects, incorrect dependency imports, and dependency version errors. | The pinned `opentelemetry-sdk` version conflicts with FastMCP's transitive dependency requirements. [FastMCP #2968](https://github.com/PrefectHQ/fastmcp/issues/2968) |
| `Configuration Error` | The failure results from an incorrect setting in a configuration file, the runtime environment, or an ordinary startup argument or other non-transport setting in code. | An entry in the Claude Desktop configuration file is missing the required `command` field, preventing the application from starting. [Python-SDK #1082](https://github.com/modelcontextprotocol/python-sdk/issues/1082) |
| `Version Error` | The developer uses the MCP SDK or framework as intended but selects a version incompatible with the usage or scenario. The evidence links the failure to the selected version. | The reporter finds that the MCP SDK version is outdated. The program stops hanging after switching to a compatible version. [Python-SDK #813](https://github.com/modelcontextprotocol/python-sdk/issues/813) |
| `Framework Usage Deviation` | The developer misunderstands the framework's intended behavior or deviates from its usage conventions, for example by omitting a required step or using an unsuitable call sequence. Subcategories cover design misunderstandings and incorrect framework usage. | The developer expects the lifespan hook to run once per server process. The framework runs it once per client session. [FastMCP #1115](https://github.com/PrefectHQ/fastmcp/issues/1115) |
| `Unknown` | The annotators still cannot determine the root cause category after reviewing and discussing the case together. | An SSE request hangs. The discussion raises possible factors such as buffering and the runtime environment, but the cause remains unresolved. [C#-SDK #651](https://github.com/modelcontextprotocol/csharp-sdk/issues/651) |

**Distinguishing similar root causes**

- **Implementation errors, framework usage deviations, and configuration errors.** Use the relevant implementation error label when the fault is in the logic executed by the client or server. Use `Framework Usage Deviation` for misunderstandings or departures from the framework's lifecycle or calling conventions. Use `Configuration Error` for incorrect settings in a configuration file or runtime environment, or in ordinary startup arguments. 
- **Transport and configuration errors.** Use `Configuration Error` for incorrect settings in a configuration file. Use `Transport Error` for incorrect transport parameters in application code, such as failing to enable stateless HTTP in a multi-worker deployment. 
- **Dependencies, framework versions, and runtime environments.** Use `Dependency Error` for a defective dependency, an import from the wrong package, or conflicting dependency constraints. Use `Version Error` when the developer otherwise uses the MCP SDK or framework as intended but selects an unsuitable version. Use `Configuration Error` for runtime environment settings, such as an outdated Python interpreter.

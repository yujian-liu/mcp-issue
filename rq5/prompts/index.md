## Stage `select`
Select up to max_pages distinct documentation pages from the supplied official catalog that are relevant to the issue and its version. Use only IDs present in the catalog. Return an empty list if no page is relevant. Make the selection in one pass.

Return a single JSON object with the selected IDs in reading order, for example {"doc_ids":["D123"]}.

## Stage `final`
Complete the original repair task using the issue, its resolved version and the supplied documentation. Use successfully retrieved pages as support and respect their version labels. When the evidence is incomplete, state a necessary condition only if it affects applying the fix.

Return the concise English Fix and, when applicable, Code Example specified in the user message, as Markdown text.

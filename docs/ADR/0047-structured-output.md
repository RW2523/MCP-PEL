# ADR-0047: `generate_structured_output`

Status: Accepted (2026-12-27; requirement 18 of the A1 list, built without the GPU).

## Context

People and applications want an answer in a fixed shape. The local model servers can be guided by a
JSON Schema, but guidance is not a guarantee, and a schema from a caller is untrusted input: regular
expressions, references and combinators can make a validator slow or reach elsewhere.

## Decision

1. **The caller sends text and a JSON Schema** (`json_schema`, a string of at most 8,000 characters).
   No stored data is read.
2. **A small subset** (`pel_core.structured.read_schema`): the root is an object; objects are always
   closed; arrays, strings, integers, numbers, booleans and null (alone or with one type); `enum`,
   `const`, `description`, length, item and value bounds. At most 6 levels, 100 properties and 50
   enum values. `$ref`, `pattern`, `format`, `anyOf` and everything else are **refused before a job
   starts**, not ignored.
3. **Code decides.** Qwen4 on MCP-PEL's Ollama is guided by the schema; the answer is then parsed
   strictly (no duplicate keys, NaN or trailing text) and validated. A wrong answer is asked for once
   more, naming the places and rules that failed. If that fails too, the result is `valid: false`,
   `output_json: null` and those places: never the model's text, never a repaired guess.
4. **`output_json` is a string**, because the gateway's own output schemas stay closed and cannot
   declare every caller's shape.
5. A durable job in the `llm` pool under the policies of `generate_text`; scope `local_inference:write`.

## Consequences

- A valid shape is not a true content. The description and the guides say so.
- On the GB10 (2026-12-29) Qwen4 fitted three small schemas at the first attempt with the right facts, in 1 to 2 s
  once loaded. Three examples are not a success rate; PEL-Bench has no suite for this yet.
- A forced format can spoil the content: with one, Qwen4 returned nonsense for a page it reads well (ADR-0049).
- Tests: `tests/unit/test_structured_output.py`, `tests/services/test_structured_output.py`.
- Since 2026-12-31 the workspace has a Structured output screen: name the fields or give your own schema, and see a form, a
  table or JSON. It calls the same tool; browser-tested with a scripted model.

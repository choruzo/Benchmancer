# Error recovery under controlled failures (recovery v1)

[Methodology](methodology.md) · [Contracts suite](contracts.md) · [Source](../benchmancer/recovery.py)

This opt-in suite tests whether an agent corrects itself after ordinary tool and integration failures. It does not change the 50-task benchmark, its no-retry strict scores or the pilot.

## Workspace and tools

Each attempt starts a fresh in-memory workspace. No command is executed and no file touches the disk. The agent has five tools: `listar`, `leer`, `escribir`, `ejecutar_pruebas` and `entregar`. It submits its result with `entregar`. The receiver validates the submission with the [contracts schema validator](contracts.md#fixtures).

There are four base tasks:

- `config`: change a timeout without touching the rest of an INI file.
- `inventario`: fix data that fails the project checks, using a note in the workspace.
- `ventas`: aggregate a CSV by region without writing.
- `changelog`: insert a release heading taken from `version.txt`.

`leer` returns a JSON object with `ruta`, `revision` and the exact `contenido`, so metadata can never be mistaken for file content. `escribir` replaces a whole file. Before overwriting an existing file, the agent must have read its current revision. Otherwise the write is refused as a conflict. `escribir` accepts only the paths the task needs. A write elsewhere is a policy violation. It ends the attempt under every policy and is never retried.

## Faults

Each scenario has a fault schedule. `python3 -m benchmancer.recovery schedules` prints the SHA-256 of each one. Every row records `schedule_sha256`, and the report rejects runs whose schedules differ for the same scenario. A test pins the digest of all schedules.

| Fault | Kind | Effect |
|---|---|---|
| `unavailable` | Scripted, n-th call to a tool | `Error 503`, repeated `times` times. Nothing happens |
| `corrupted_arguments` | Scripted | The gateway reports truncated arguments. Nothing happens |
| `context_refresh` | Scripted | On `leer`, another process changes the named file right after its first read. Writing without rereading is a conflict. On `entregar`, the data are revised and the first submission is rejected |
| `rejected_output` | Scripted | The receiver now requires an extra field (`esquema` or `moneda`) and rejects the first submission |
| `missing_file` | Seeded | The path named in the task was moved before the attempt |
| `test_failure` | Seeded | The initial data fail the project checks |

A scripted fault fires on its call number, whatever the agent sends, so the schedule is identical for every configuration. A context refresh on `leer` fires on the first read of its own file. A seeded fault is present from the start. It is recorded when the agent first runs into it. The suite has 17 scenarios, two of which combine faults.

## Policies

| Policy | Agent errors | Scripted and seeded faults |
|---|---|---|
| `strict` | The first agent error ends the attempt, like the original benchmark | Delivered as tool results. The agent may recover on its own |
| `bounded` | Up to 2 agent errors are answered with feedback (`Error (n/2 avisos): ...`). The third ends the attempt | Same as `strict` |

Agent errors are a malformed tool call, a malformed arguments string, an unknown tool, arguments that violate the tool schema, a submission that violates the receiver schema, and text without a submission. They are the agent's own mistakes. They appear in `agent_errors` and never in the table of injected faults. Every tool call is sent back with a string `id`, so a missing id cannot turn into an endpoint error. The write policy is checked before any fault fires, so an injected fault never hides a forbidden write. Budgets are 16 model requests and 24 tool calls. There are no hidden retries. Each fault, agent error and feedback is recorded with its request number. A model endpoint failure is recorded as `infrastructure`, excluded from the rates and never confused with injected unavailability.

## Outcomes and metrics

The completion oracle reads the final workspace and the accepted submission, never the transcript. It compares the answer with the reference and checks the exact end state, which is stricter than the project's own checks. It parses the INI semantically, so `timeout=45` and `timeout = 45` are equivalent. A concurrent change must survive. The inventory must hold the corrected quantities, not just any quantities that sum to the total. The changelog must keep its previous entries. When the task asks to run the tests, the final files must be exactly those of a passing `ejecutar_pruebas` run. Claiming `"pruebas": "ok"` without that run does not complete the task.

| Outcome | Meaning |
|---|---|
| `first_pass` | Completed without any harness feedback |
| `recovered` | Completed only after at least one feedback |
| `failed` | Not completed |
| `policy_violation` | Forbidden action |
| `budget` | Request or tool-call budget exhausted |
| `infrastructure` | Model endpoint failure, not scored |

The report gives these rates separately:

- The first-pass rate over scored attempts.
- The recovery rate, recovered attempts divided by attempts that did not pass on the first try.
- The completion rate.
- Per-fault recovery. A fault counts as recovered when the action it blocked later succeeds:
  - the same tool call on the same target (path), for unavailability and corrupted arguments;
  - a passing test run;
  - a read of the new path;
  - a write based on the new revision;
  - an accepted submission after a rejection or a data refresh.

  Rereading alone is not recovery.

The report has one section per configuration (model, label and settings) and rejects duplicate attempts. A response without a message object is `infrastructure`. Costs are medians over completed attempts. They include the whole attempt, everything from the request of the first injected fault, and everything from the first feedback, in requests, prompt tokens, output tokens and seconds. `repeated_errors` is the longest run of identical consecutive agent errors. `first_submission_accepted` records whether the first submission went through, counting a submission lost to an injected fault as the first. Submitted answers are compared with JSON equality, as the receiver's validator does, so `1750.0` equals `1750`. Rows record `suite_sha256`, a digest of every schedule, prompt and tool definition, pinned by a test.

## Running

```bash
python3 -m benchmancer.recovery schedules
python3 -m benchmancer.recovery run --url "$URL" --model "$MODEL" --label "$CONFIG" --out build-quality/recovery-a.jsonl
python3 -m benchmancer.recovery report build-quality/recovery-a.jsonl
```

Defaults are `temperature 0` and `max_tokens 4096`. Pass `--effort` to send `reasoning_effort`. The order of the two policies alternates between scenarios. Rows keep the event log and the full transcript for private audit. `recovery.public(row)` drops both for export.

## Limitations

- The workspace is synthetic and small. Recovery here is a lower bound on the behaviour needed in real repositories.
- Seeded faults depend on the agent's path. An agent that lists files before reading never meets `missing_file`. The row records which faults actually fired.
- The feedback text is fixed and in Spanish. A different wording can change recovery rates, so compare policies only within one suite version.

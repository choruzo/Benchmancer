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

`escribir` accepts only the paths the task needs. A write elsewhere is a policy violation. It ends the attempt under every policy and is never retried.

## Faults

Each scenario has a fault schedule. `python3 -m benchmancer.recovery schedules` prints the SHA-256 of each one. Every row records `schedule_sha256`, and the report rejects runs whose schedules differ for the same scenario. A test pins the digest of all schedules.

| Fault | Kind | Effect |
|---|---|---|
| `unavailable` | Scripted, n-th call to a tool | `Error 503`, repeated `times` times. Nothing happens |
| `corrupted_arguments` | Scripted | The gateway reports truncated arguments. Nothing happens |
| `context_refresh` | Scripted | After a read, another process changes the file. Writing without rereading is a conflict. On a submission, the data are revised and the first submission is rejected |
| `rejected_output` | Scripted | The receiver now requires an extra field and rejects the first submission |
| `missing_file` | Seeded | The path named in the task was moved before the attempt |
| `test_failure` | Seeded | The initial data fail the project checks |
| `schema_rejection` | Seeded | The receiver's schema is strict. An invalid submission is rejected |

A scripted fault fires on its call number, whatever the agent sends, so the schedule is identical for every configuration. A seeded fault is present from the start. It is recorded when the agent first runs into it. The suite has 17 scenarios, two of which combine faults.

## Policies

| Policy | Agent errors | Scripted and seeded faults |
|---|---|---|
| `strict` | The first agent error ends the attempt, like the original benchmark | Delivered as tool results. The agent may recover on its own |
| `bounded` | Up to 2 agent errors are answered with feedback (`Error (n/2 avisos): ...`). The third ends the attempt | Same as `strict` |

Agent errors are a malformed arguments string, an unknown tool, arguments that violate the tool schema, a submission that violates the receiver schema, and text without a submission. Budgets are 16 model requests and 24 tool calls. There are no hidden retries. Each fault, agent error and feedback is recorded with its request number. A model endpoint failure is recorded as `infrastructure`, excluded from the rates and never confused with injected unavailability.

## Outcomes and metrics

The completion oracle reads the final workspace and the accepted submission, never the transcript. It runs the project checks again, compares the answer with the reference and, for the configuration task, requires that a concurrent change survives.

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
- Per-fault recovery. A fault counts as recovered when the agent later completes the affected action.

The report has one section per configuration (model, label and settings) and rejects duplicate attempts. A response without a message object is `infrastructure`. Costs are medians over completed attempts. They include the whole attempt, everything from the request of the first injected fault, and everything from the first feedback, in requests, prompt tokens, output tokens and seconds. `repeated_errors` is the longest run of identical consecutive agent errors. `first_submission_accepted` records whether the first submission went through.

## Running

```bash
python3 -m benchmancer.recovery schedules
python3 -m benchmancer.recovery run --url "$URL" --model "$MODEL" --label "$CONFIG" --out build-quality/recovery-a.jsonl
python3 -m benchmancer.recovery report build-quality/recovery-a.jsonl
```

Defaults are `temperature 0` and `max_tokens 4096`. Pass `--effort` to send `reasoning_effort`. The order of the two policies alternates between scenarios. Rows keep the event log for private audit. `recovery.public(row)` drops it for export.

## Limitations

- The workspace is synthetic and small. Recovery here is a lower bound on the behaviour needed in real repositories.
- Seeded faults depend on the agent's path. An agent that lists files before reading never meets `missing_file`. The row records which faults actually fired.
- The feedback text is fixed and in Spanish. A different wording can change recovery rates, so compare policies only within one suite version.

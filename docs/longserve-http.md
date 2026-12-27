# LongServe HTTP client

This module uses the [case renderer](longserve-cases.md) and the standard library.
Run the parser and loopback tests from the repository root without a model or a running Tintero instance.

```sh
python3 -m unittest discover -s tests -p test_longhttp.py
```

## Request contract

Use a dedicated local test server with the Tintero streaming protocol. `Client` accepts
an HTTP root on `127.0.0.1`, `::1` or `localhost`. It has no redirect handling, credential
input or retries. Configure it for the selected engine before rendering. For text-only
Inkling (including the `ik2-metal` alias) with thinking disabled, it checks the two segment tokens
that follow the chat template, then appends them at most once.

One generation request uses temperature zero, the selected reasoning effort, no loop
guard and the case's generation reserve. The client checks SSE framing, a single choice,
stable request ID when present, finish, usage, cached and new prompt counts, generation
counts, timings and `[DONE]`. It recognizes Tintero's combined terminal event. A
server that emits usage in a separate event requires its own adapter.

## What the log means

- All times use a local monotonic clock in nanoseconds. `start_ns` follows the group
  barrier and optional stagger. The deadline covers the connection and response, even
  with periodic keep-alives. Tokenizer and status calls have separate deadlines.
- `submitted` becomes true after writing the HTTP request. This does not guarantee
  server acceptance. A broken barrier sets `barrier_timeout` with no submission.
  A partial write can leave server receipt unknown.
- `first_ns` counts the first nonempty generation delta, including reasoning, tool
  calls or whitespace. `visible_ns` requires a nonblank content delta. Events store
  times, kinds and lengths or prompt progress. The row contains visible text but
  omits reasoning text, tool arguments and HTTP error bodies. Keep logs private.
- `context_limit` is a heuristic for status 400, 413 or 422 with “context” in the
  first 4 KiB of the body. Protocol failures, HTTP errors, empty results, unexpected
  tools and truncations remain distinct from success.
- Prefill cancellation requires an observed `0 < processed < total`. Decode cancellation
  closes the client after three nonblank content deltas. If the trigger never occurs
  the client returns the ordinary result. `client_cancel` establishes a local disconnect
  only. Verify native termination and drain separately before the next wave.

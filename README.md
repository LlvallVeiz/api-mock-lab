# api-mock-lab

A mock API server + contract-testing lab built from scratch in pure Python
(standard library only — `http.server`, `json`, `random`, `argparse`).
Define routes in JSON, serve templated responses with latency and fault
injection, then verify from a request journal exactly how your client
called the API.

## Quick start

No dependencies. Python ≥ 3.11.

```bash
# run straight from the checkout
cd api-mock-lab
python3 -m api_mock_lab serve --routes examples/routes.json --port 8080 --journal journal.json

# in another terminal
curl localhost:8080/users/42?verbose=true
curl localhost:8080/users/me          # static route beats /users/{id}
curl localhost:8080/jobs/j1           # 202 pending -> 202 running -> 200 done

# verify what the client actually did
python3 -m api_mock_lab journal --journal journal.json
python3 -m api_mock_lab verify --journal journal.json --expect examples/expectations.json
```

Or install it: `pip install -e .` (provides the `api-mock-lab` command).

## Programmatic use (in tests)

```python
from api_mock_lab import MockServer, RouteSet, Verifier

with MockServer(RouteSet.from_json_file("examples/routes.json")) as server:
    ... point the client at server.url ...
    Verifier(server.journal).assert_called("create-user", times=1,
                                           body_subset={"name": "Ada"})
    Verifier(server.journal).assert_not_called("delete-user")
```

`MockServer` binds port `0` by default (the kernel picks a free port, read
it back via `server.port` / `server.url`), runs `ThreadingHTTPServer` in a
background thread, and stops cleanly. `server.reset()` clears the journal
and scenario counters between tests.

## Route format

```json
{
  "routes": [
    {
      "id": "get-user",
      "method": "GET",
      "path": "/users/{id}",
      "query":   { "verbose": "true" },
      "headers": { "x-tenant": "acme" },
      "body":    { "subset": { "name": "Ada" } },
      "response": {
        "status": 200,
        "headers": { "x-request-id": "{{uuid}}" },
        "body": { "id": "{{id}}", "verbose": "{{query.verbose}}" }
      },
      "latency": { "min_ms": 20, "max_ms": 60, "seed": 7 },
      "fault":   { "error_rate": 0.5, "drop_rate": 0.0, "seed": 42 },
      "scenario": { "mode": "repeat_last", "responses": [ ... ] }
    }
  ]
}
```

- `id` — optional; defaults to `"METHOD /path"`. Used by the journal and verifier.
- `path` — `/`-separated; `{name}` captures exactly one non-empty segment.
- `query` / `headers` — optional *subset* matchers: every listed key must be
  present with the exact value (extra keys are fine). Header names are
  case-insensitive.
- `body` — optional matcher, one of:
  - `{"subset": {...}}` — recursive subset match on the JSON body (dicts:
    every expected key present and matching; lists: expected elements match
    at the same index; scalars: exact, with `true` ≠ `1`).
  - `{"exact": "..."}` — raw body must equal the string exactly.
  - `{"json": {...}}` — parsed JSON body must equal exactly.
  - a plain object — shorthand for `subset`.
- `response` — `status` (default 200), `headers`, and either `body`
  (any JSON value) or `text` (raw string body).
- Unmatched requests get `404 {"error": "no route matched", ...}` and are
  still journaled.

## Matching precedence

1. Method must match exactly.
2. Path pattern must match segment-by-segment.
3. Query, header and body matchers must all pass.
4. Among passing routes the **most specific path wins**: more static
   segments first, then fewer `{param}` segments, then more total segments
   (`/users/me` beats `/users/{id}` regardless of definition order).
5. Ties go to the **first-defined** route.

## Templating

Placeholders work in JSON body strings (recursively), header values and
text bodies:

| Placeholder | Resolves to |
|---|---|
| `{{id}}` / `{{param.id}}` | path parameter |
| `{{query.verbose}}` | query value |
| `{{header.x-tenant}}` | request header (case-insensitive) |
| `{{body.user.name}}` | nested JSON body field (lists: `{{body.tags.1}}`) |
| `{{now}}` | current UTC time, ISO-8601 |
| `{{uuid}}` | a fresh UUID4 |

If a string is exactly one placeholder and the value is not a string
(e.g. `"{{body.age}}"` with `age: 30`), the native JSON type is preserved.
Missing values render as the empty string.

## Latency & fault injection

- `latency: {"fixed_ms": 50}` — constant delay.
- `latency: {"min_ms": 20, "max_ms": 60, "seed": 7}` — seeded uniform delay.
- `fault: {"error_rate": 0.5, "error_status": 500, "seed": 42}` — with the
  given probability, respond with the error status and
  `{"error": "injected fault", ...}`.
- `fault: {"drop_rate": 0.2}` — with the given probability, close the
  socket without any response (journaled as `status: 0, dropped: true`).

Each route owns a `random.Random` seeded from its config. Per request the
draw order is fixed — latency, then drop, then error — so a seeded route
reproduces the exact same sequence of delays and faults on every run.
That is what makes fault-injection tests deterministic.

## Stateful scenarios

Instead of `response`, give a route a `scenario`: a sequence of responses
for successive calls.

- `"mode": "repeat_last"` (default) — after the sequence ends, the last
  response repeats (`202, 202, 200, 200, ...` for a polling job).
- `"mode": "cycle"` — wraps back to the first (`200, 201, 200, 201, ...`).

Counters are per-route and reset by `server.reset()`.

## Request journal & verification

Every request is recorded: method, path, query, headers, raw + parsed body,
UTC timestamp, matched route id, captured path params, response status
(`0` when dropped), and the injected delay. With `--journal file.json`
(or `journal_path=` in code) the journal is persisted to a JSON file after
every request.

Verification, in code:

```python
v = Verifier(server.journal)
v.assert_called("get-user", times=2)
v.assert_called("get-user", at_least=1, status=200)
v.assert_called("create-user", times=1, body_subset={"name": "Ada"})
v.assert_not_called("delete-user")
v.assert_total(3)
```

Failures raise `AssertionError` naming the route, the expectation and the
actual count. The same checks run from the CLI against a saved journal:

```json
[ { "route": "get-user", "times": 2 },
  { "route": "create-user", "at_least": 1, "body_subset": { "name": "Ada" } } ]
```

## CLI

```bash
python3 -m api_mock_lab serve   --routes routes.json [--host 127.0.0.1] [--port 8080] [--journal journal.json]
python3 -m api_mock_lab verify  --journal journal.json --expect expectations.json   # exit 0 pass / 1 fail
python3 -m api_mock_lab journal --journal journal.json [--route get-user] [--json]
```

## Architecture

```
api_mock_lab/
  routes.py     Route / ResponseSpec / Scenario / RouteSet + JSON loading
  matching.py   Request normalisation, path/query/header/body matchers, precedence
  templating.py {{...}} rendering against path/query/header/body context
  faults.py     LatencyConfig / FaultConfig / seeded FaultEngine
  journal.py    JournalEntry + thread-safe Journal with JSON persistence
  verify.py     Verifier assertions + expectations-file checking
  server.py     MockServer (ThreadingHTTPServer, port 0, clean start/stop)
  cli.py        serve / verify / journal subcommands
  __main__.py   python -m api_mock_lab
tests/          unittest suite (matching, templating, faults, server, verify, CLI)
examples/       routes.json + expectations.json used by the README and tests
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Covers route matching and param extraction, precedence, query/header/body
matchers, templating (path/query/header/body, typed values), scenario
sequencing (`repeat_last` and `cycle`), seeded fault determinism, latency
config parsing, journal recording, verification pass/fail cases, dropped
connections, and an end-to-end CLI smoke test over real HTTP with `urllib`.

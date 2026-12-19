# Alcovia Assistant Tools

This FastAPI service gives Alcovia’s assistant eight tools to look up students, roadmaps, sessions, progress and FAQs, reschedule sessions, create coach tasks and record feedback. It runs on the supplied JSON files without a database or AI key.

## Run locally

With Python 3.11+ and [uv](https://docs.astral.sh/uv/getting-started/installation/) installed, run this from the project folder. uv installs the dependencies on first use.

```sh
uv run --no-dev uvicorn app.main:app
```

Open [the interactive API docs](http://127.0.0.1:8000/docs) or try this in a second terminal.

```sh
curl http://127.0.0.1:8000/tools/list_students \
  -H 'Content-Type: application/json' \
  -d '{"caller_id":"P004","role":"parent","args":{}}'
```

You should see Kabir and Anaya, the two children linked to this parent. See [all eight examples](data/sample_calls.json) or open [GET /tools](http://127.0.0.1:8000/tools) for argument schemas.

## How it works

```text
POST /tools/{name} → FastAPI → Check caller, arguments and access
                               ├─ Read   → Return permitted fields
                               └─ Action → Check rules → Log and apply the change
```

Run one local server. It trusts the app to identify callers. Successful actions persist in `actions_log.jsonl` and send no messages. `POST /reset` clears the log and restores the original data.

## Key decisions

- Teens see themselves. Parent and coach links must agree in both records. Internal session notes stay private, even when a note contains instructions for the assistant.
- The clock comes from `meta.json`. S006 is marked scheduled but already past. S057 appears twice and is returned once. Progress dates use inclusive bounds, with slash dates read as DD/MM/YYYY.
- Conflicting FAQs use the newest visible answer. Only coaches see internal FAQs.
- Both session times must be at least 12 hours away. Each active student gets three moves per IST calendar month, counted when requested. Moves cannot double-book a student or mentor or enter the Dec 30–Jan 3 break.

## Tests

Run `uv run pytest -q` for the full suite or `uv run pytest -qs tests/test_evaluation.py` for FAQ accuracy, access checks and booking results. Tests use temporary logs.

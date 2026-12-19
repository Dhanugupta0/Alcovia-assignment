# Alcovia Assistant Tools

A FastAPI service for the [eight assistant tools](ASSIGNMENT.md). Run locally with Python 3.11+ and uv.

```sh
uv run --no-dev uvicorn app.main:app
```

With runtime dependencies installed, use `python3 -m uvicorn app.main:app`. Discover tools at [GET /tools](http://127.0.0.1:8000/tools). Each entry has a name, description and `parameters` JSON Schema covering only `args`. The upstream app supplies the caller ID and role.

```sh
curl http://127.0.0.1:8000/tools/list_students \
  -H 'Content-Type: application/json' \
  -d '{"caller_id":"P004","role":"parent","args":{}}'
```

## Data and privacy decisions

- Teens see themselves. Parents and coaches need matching links in both directions. All roles can act within that scope. Name search ignores case and repeated whitespace and returns both Aaravs when authorized.
- Public fields are explicitly selected. Session summaries come only from `summary_for_family`. S010 contains instructions in an internal note and S012 contains sensitive family information. Neither note reaches the assistant.
- Time comes from `meta.json`. Upcoming sessions must be scheduled and in the future. Past uses start time, preserving S006’s stale status. Omitting status includes cancellations. Identical S057 rows collapse into one.
- Progress bounds are inclusive. Slash dates use DD/MM/YYYY and st003 maps to ST003. ST015 has no roadmap (`not_found`) and no progress (empty list). Roadmap and progress records retain their own claims when they disagree.
- Only coaches see internal FAQs. Search keeps the newest visible version of each question (F017 and F018 supersede F002 and F003). Keyword and synonym matching may miss unfamiliar phrasing.

## Actions and limits

- Both session starts must be at least 12 hours away. F017’s three moves per student apply across callers in the IST calendar month of the request. Paused students retain reads, feedback and escalation.
- Student and mentor bookings may touch but cannot overlap. New bookings cannot enter the Dec 30–Jan 3 break (F016, IST). S068 remains visible and can move out of the break.
- Use one local process. Successful actions append to `actions_log.jsonl` before memory changes. Restart replays times and counters. Escalations use the assigned coach. Nothing is sent. `POST /reset` clears the log and reloads fixtures. Identity and reset are trusted inputs, so keep this service off the public internet.

## Verification

Run `uv run pytest -q` for all tests. The following command prints evaluation metrics.

```sh
uv run pytest -qs tests/test_evaluation.py
```

The evaluation uses a temporary log and an in-process HTTP client. It checks all caller–target combinations for the three actions and a shared-calendar sequence. FAQ metrics count correct first results and correct empty results on hand-written examples. The examples are local regression cases.

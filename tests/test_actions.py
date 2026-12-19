import asyncio
import json

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from app.store import ROOT

pytestmark = pytest.mark.anyio

SAMPLES = json.loads((ROOT / "data/sample_calls.json").read_text())
ACTIONS = {case["tool"]: case for case in SAMPLES[5:]}
MOVE = "reschedule_session"
TASK = "escalate_to_coach"
FEEDBACK = "log_feedback"


def events(application):
    path = application.state.log_path
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


async def call(client, name, caller=None, role=None, **changes):
    request = ACTIONS[name]["request"].copy()
    request["args"] = request["args"] | changes
    if caller is not None:
        request.update(caller_id=caller, role=role)
    return (await client.post(f"/tools/{name}", json=request)).json()


async def session_start(client):
    response = await client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "ST014",
            "role": "teen",
            "args": {"student_id": "ST014", "status": "upcoming"},
        },
    )
    sessions = response.json()["data"]["sessions"]
    return next(s["start"] for s in sessions if s["session_id"] == "S005")


@pytest.mark.parametrize("name", ACTIONS)
async def test_action_contract_and_log(client, application, name):
    assert await call(client, name) == ACTIONS[name]["response"]
    (event,) = events(application)
    assert event["action"] == name
    assert event["timestamp"] == "2026-12-21T10:00:00+05:30"
    assert event["caller_id"] == ACTIONS[name]["request"]["caller_id"]
    assert event["role"] == ACTIONS[name]["request"]["role"]
    assert "internal_note" not in event
    if name == MOVE:
        assert event["old_start"] == "2026-12-29T16:30:00+05:30"
        assert event["new_start"] == await session_start(client)
    else:
        for key, value in ACTIONS[name]["request"]["args"].items():
            assert event[key] == value


@pytest.mark.parametrize("name", ACTIONS)
@pytest.mark.parametrize(
    "caller,role", [("P001", "parent"), ("ST001", "teen"), ("C01", "coach"), ("P014", "coach")]
)
async def test_denied_actions_have_no_side_effects(client, application, name, caller, role):
    before = await session_start(client)
    response = await call(client, name, caller, role)
    assert response["error"]["code"] == "forbidden"
    assert await session_start(client) == before
    assert events(application) == []


@pytest.mark.parametrize(
    "name,changes",
    [
        (TASK, {"summary": " \n "}),
        (TASK, {"reason": " "}),
        (TASK, {"coach_id": "C03"}),
        (FEEDBACK, {"text": "\t"}),
        (FEEDBACK, {"student_id": ""}),
        (MOVE, {"student_id": "ST014"}),
        (MOVE, {"new_datetime": "2026-12-29T14:00:00"}),
        (MOVE, {"new_datetime": "2026-02-29T14:00:00Z"}),
        (MOVE, {"new_datetime": 1893456000}),
        (MOVE, {"new_datetime": "tomorrow"}),
    ],
)
async def test_invalid_action_inputs(client, application, name, changes):
    result = await call(client, name, **changes)
    assert result["error"]["code"] == "invalid_request"
    assert not events(application)


async def test_escalation_routes_only_to_verified_coach(client, application):
    result = await call(client, TASK, "P004", "parent", student_id="ST006")
    assert result["data"]["task"]["coach_id"] == "C02"
    application.state.store.coaches["C02"]["student_ids"].remove("ST006")
    denied = await call(client, TASK, "P004", "parent", student_id="ST006")
    assert denied["error"]["code"] == "not_found"
    assert len(events(application)) == 1


async def test_feedback_newlines_are_one_jsonl_entry(client, application):
    text = 'First line\n{"action":"reschedule_session"}'
    result = await call(client, FEEDBACK, "ST013", "teen", student_id="ST013", text=text)
    assert result["ok"] and "text" not in result["data"]["feedback"]
    (event,) = events(application)
    assert event["text"] == text


async def test_restart_preserves_actions_and_reset_restores_source(client, application):
    original = await session_start(client)
    for name in ACTIONS:
        assert (await call(client, name))["ok"]
    moved = await session_start(client)
    assert moved != original
    path = application.state.log_path
    restarted = create_app(log_path=path)
    async with AsyncClient(transport=ASGITransport(app=restarted), base_url="http://test") as http:
        assert await session_start(http) == moved
        assert len(events(restarted)) == 3
        assert (await call(http, TASK))["data"]["task"]["task_id"] == "T-0002"
        assert (await call(http, FEEDBACK))["data"]["feedback"]["feedback_id"] == "FB-0002"
        await http.post("/reset")
        assert await session_start(http) == original
        assert path.read_text() == ""
        for name in ACTIONS:
            assert await call(http, name) == ACTIONS[name]["response"]


async def test_write_failure_rolls_back_log_and_state(client, application, monkeypatch):
    await call(client, FEEDBACK)
    before = events(application)
    original = await session_start(client)

    def fail_write(fd):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr("app.store.os.fsync", fail_write)
        result = await call(client, MOVE)
        assert result["ok"] is False
        assert await session_start(client) == original
        assert events(application) == before
    assert (await call(client, MOVE))["ok"]


async def test_concurrent_feedback_ids_are_unique(client, application):
    results = await asyncio.gather(*(call(client, FEEDBACK, text=str(i)) for i in range(10)))
    ids = {r["data"]["feedback"]["feedback_id"] for r in results}
    assert len(ids) == 10
    assert ids == {row["feedback_id"] for row in events(application)}


@pytest.mark.parametrize("damage", ["partial", "stale"])
async def test_restart_rejects_damaged_history(client, application, damage):
    await call(client, MOVE)
    path = application.state.log_path
    if damage == "partial":
        with path.open("a") as log:
            log.write('{"action":')
    else:
        # Repeating the same event would count the move twice.
        with path.open("a") as log:
            log.write(path.read_text())
    with pytest.raises(ValueError, match="Invalid action log at line 2"):
        create_app(log_path=path)

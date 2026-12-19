import json

import pytest

from app.store import ROOT

pytestmark = pytest.mark.anyio
SAMPLES = json.loads((ROOT / "data/sample_calls.json").read_text())
FAQS = json.loads((ROOT / "data/faqs.json").read_text())


async def call(client, tool, caller="ST001", role="teen", **args):
    response = await client.post(
        f"/tools/{tool}", json={"caller_id": caller, "role": role, "args": args}
    )
    return response.json()


@pytest.mark.parametrize("case", SAMPLES[:5], ids=lambda case: case["tool"])
async def test_read_contracts(client, case):
    response = await client.post("/tools/" + case["tool"], json=case["request"])
    assert response.json() == case["response"]


@pytest.mark.parametrize("tool", ["get_roadmap", "get_progress", "list_sessions"])
@pytest.mark.parametrize("caller,role", [("P001", "parent"), ("ST001", "teen"), ("C01", "coach")])
async def test_denial_does_not_reveal_missing_records(client, tool, caller, role):
    denied = await call(client, tool, caller, role, student_id="ST003")
    assert denied["error"]["code"] == "forbidden"
    assert denied == await call(client, tool, caller, role, student_id="ST015")


async def test_missing_data(client):
    result = await call(client, "get_roadmap", "ST015", student_id="ST015")
    assert result["error"]["code"] == "not_found"
    result = await call(client, "get_progress", "ST015", student_id="ST015")
    assert result["data"] == {"entries": []}


@pytest.mark.parametrize(
    "sid,status,expected",
    [
        ("ST002", "upcoming", ["S020"]),
        ("ST004", "upcoming", ["S028"]),
        ("ST007", "upcoming", ["S007", "S040"]),
        ("ST013", "upcoming", []),
    ],
)
async def test_upcoming(client, sid, status, expected):
    result = await call(client, "list_sessions", sid, student_id=sid, status=status)
    assert [s["session_id"] for s in result["data"]["sessions"]] == expected


async def test_history_preserves_status_and_family_summary(client):
    result = await call(
        client, "list_sessions", "P002", "parent", student_id="ST002", status="past"
    )
    history = {s["session_id"]: s for s in result["data"]["sessions"]}
    assert history["S006"]["status"] == "scheduled"
    assert "S020" not in history
    result = await call(client, "list_sessions", "P012", "parent", student_id="ST012")
    sessions = [s for s in result["data"]["sessions"] if s["session_id"] == "S057"]
    assert len(sessions) == 1
    assert sessions[0]["summary"] == "Worked on the project plan and next milestones."
    assert "Needs to speak up more" not in str(result)


@pytest.mark.parametrize(
    "bounds,expected",
    [
        ({"from": "2026-12-17"}, ["L006", "L057"]),
        ({"to": "2026-11-22"}, ["L008", "L007"]),
        ({"from": "2026-12-17", "to": "2026-12-17"}, ["L006"]),
        ({"to": "2025-01-01"}, []),
    ],
)
async def test_progress_range(client, bounds, expected):
    result = await call(client, "get_progress", "ST002", student_id="ST002", **bounds)
    assert [row["log_id"] for row in result["data"]["entries"]] == expected


@pytest.mark.parametrize(
    "tool,args",
    [
        ("get_progress", {"from": "2026-02-30"}),
        ("get_progress", {"to": "20261212"}),
        ("get_progress", {"from": "2026-12-19", "to": "2026-12-18"}),
        ("list_sessions", {"status": "completed"}),
        ("get_roadmap", {"student_id": ""}),
        ("search_faqs", {"query": "  "}),
    ],
)
async def test_invalid_args(client, tool, args):
    if tool != "search_faqs":
        args = {"student_id": "ST001"} | args
    result = await call(client, tool, **args)
    assert result["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("faq", FAQS, ids=lambda f: f["faq_id"])
async def test_every_faq_question_returns_current_version(client, faq):
    result = await call(client, "search_faqs", "C01", "coach", query=faq["question"])
    current = {"F002": "F017", "F003": "F018"}.get(faq["faq_id"], faq["faq_id"])
    assert [f["faq_id"] for f in result["data"]["results"]] == [current]


@pytest.mark.parametrize(
    "query,expected",
    [
        ("Can I get my money back?", ["F018"]),
        ("postpone my session", ["F017"]),
        ("MENTOR session length", ["F004"]),
        ("Can I switch mentors?", ["F010"]),
        ("sibling discounts", ["F015"]),
        ("How much is the programme fee?", []),
        ("What is the cost of a workshop?", []),
        ("Can I change my mentor session time?", ["F017"]),
        ("How long does a mentor change take?", ["F010"]),
        ("What is the coach check-in duration?", ["F004"]),
        ("How long does my coach take to reply?", ["F006"]),
        ("How can I reach customer support?", []),
        ("capital of France", []),
        ("How long is a flight?", []),
        ("What retention discount can a coach offer?", []),
        ("escalation SLA", []),
    ],
)
async def test_family_search(client, query, expected):
    for caller, role in [("ST001", "teen"), ("P001", "parent")]:
        result = await call(client, "search_faqs", caller, role, query=query)
        assert [f["faq_id"] for f in result["data"]["results"]] == expected


@pytest.mark.parametrize(
    "sid,log_id,day",
    [
        ("ST006", "L023", "2026-12-07"),
        ("ST011", "L042", "2026-11-09"),
        ("ST003", "L010", "2026-11-02"),
    ],
)
async def test_normalized_source_records(client, sid, log_id, day):
    result = await call(client, "get_progress", sid, student_id=sid, **{"from": day, "to": day})
    assert any(
        row["log_id"] == log_id and row["date"] == day and row["student_id"] == sid
        for row in result["data"]["entries"]
    )

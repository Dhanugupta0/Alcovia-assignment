"""Independent checks using only the HTTP interface, fixtures and temporary action log."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

pytestmark = pytest.mark.anyio
DATA = Path(__file__).resolve().parents[1] / "data"


def records(name):
    return json.loads((DATA / f"{name}.json").read_text())


async def post(client, caller, tool, **args):
    role = {"ST": "teen", "P": "parent", "C": "coach"}[caller.rstrip("0123456789")]
    response = await client.post(
        f"/tools/{tool}", json={"caller_id": caller, "role": role, "args": args}
    )
    response.raise_for_status()
    return response.json()


# Check the first result, rather than just looking for the right ID somewhere.
QUESTIONS = {
    "What's Alcovia?": "F001",
    "Can I get my money back after joining?": "F018",
    "How many times a month can I move a session?": "F017",
    "What notice do I need to change a session?": "F017",
    "Can we push our session back a week?": "F017",
    "How long do the one-on-ones last?": "F004",
    "How long are coach check-ins?": "F004",
    "What happens if I miss my mentoring session?": "F005",
    "How soon will my coach respond?": "F006",
    "When do parents receive progress reports?": "F007",
    "How do I get the app download link?": "F008",
    "Which Saturdays are workshops on?": "F009",
    "Is it possible to switch mentors?": "F010",
    "Can I put the program on hold for exams?": "F011",
    "What does a roadmap contain?": "F012",
    "How do coaches track progress?": "F013",
    "Can we pay in installments?": "F014",
    "Is the second child eligible for a discount?": "F015",
    "When is the winter holiday?": "F016",
    "Who can see my child's data?": "F019",
    "When is WhatsApp support available?": "F022",
    "Do I earn a certificate?": "F023",
    "Will you help me apply to college?": "F024",
}

# No current family-visible FAQ answers these questions.
UNANSWERED = [
    "What is the price of the programme?",
    "Where is the nearest Alcovia office?",
    "What is the escalation SLA?",
    "What retention discount can coaches offer?",
    "What is my mentor's email?",
    "Can I cancel tomorrow's session?",
    "What is the workshop cancellation policy?",
    "How do I reset my app password?",
    "How do I delete my student data?",
    "Do you offer scholarships?",
    "How many students attend each workshop?",
    "Can I get a recording of the workshop?",
    "Can I get a replacement certificate?",
    "What happens if my payment fails?",
    "How do I change my payment method?",
    "What is the weather tomorrow?",
]


@pytest.mark.parametrize("answerable", [True, False], ids=["first-result", "abstention"])
async def test_faq_quality(client, answerable):
    cases = QUESTIONS if answerable else dict.fromkeys(UNANSWERED)
    failures = {}
    for question, expected in cases.items():
        reply = await post(client, "P004", "search_faqs", query=question)
        ids = [r["faq_id"] for r in reply["data"]["results"]]
        assert not {"F002", "F003", "F020", "F021"}.intersection(ids)
        if (ids[0] if ids else None) != expected:
            failures[question] = (expected, ids)
    metric = "FAQ top-1" if answerable else "FAQ correct abstention"
    print(f"\n{metric} {len(cases) - len(failures)}/{len(cases)}")
    assert not failures, failures


async def test_unauthorized_actions(client, tmp_path):
    students = records("students")
    callers = {s["student_id"] for s in students}
    callers.update(p["parent_id"] for p in records("parents"))
    callers.update(c["coach_id"] for c in records("coaches"))
    sessions = {s["session_id"]: s["student_id"] for s in records("sessions")}
    attempts = 0
    for student in students:
        sid = student["student_id"]
        approved = {sid, student["coach_id"], *student["parent_ids"]}
        actions = [
            ("log_feedback", {"student_id": sid, "text": "Wrong family"}),
            (
                "escalate_to_coach",
                {"student_id": sid, "reason": "timing", "summary": "Please call"},
            ),
        ]
        actions.extend(
            ("reschedule_session", {"session_id": key, "new_datetime": "2027-01-08T10:00Z"})
            for key, owner in sessions.items()
            if owner == sid
        )
        for caller in sorted(callers - approved):
            for tool, args in actions:
                reply = await post(client, caller, tool, **args)
                assert set(reply) == {"ok", "error"} and reply["ok"] is False
                assert reply["error"]["code"] == "forbidden", (caller, tool, args)
                attempts += 1
    log = tmp_path / "actions_log.jsonl"
    assert not log.exists() or not log.read_bytes()
    print(f"\nUnauthorized writes blocked {attempts}/{attempts}, log entries 0")


async def test_authorized_actions(client, tmp_path):
    # A service that refuses every request would pass the denial matrix.
    students = {s["student_id"]: s for s in records("students")}
    now = datetime.fromisoformat(records("meta")["now"])
    log = tmp_path / "actions_log.jsonl"
    writes = refused = 0
    for sid, student in students.items():
        for caller in [sid, student["coach_id"], *student["parent_ids"]]:
            feedback = await post(client, caller, "log_feedback", student_id=sid, text="Test")
            assert feedback["data"]["feedback"]["student_id"] == sid
            task = await post(
                client,
                caller,
                "escalate_to_coach",
                student_id=sid,
                reason="timing",
                summary="Please call",
            )
            assert task["data"]["task"]["coach_id"] == student["coach_id"]
            writes += 2
    assert len(log.read_text().splitlines()) == writes

    # Use an empty slot and reset so that each move starts with the same calendar.
    sessions = {s["session_id"]: s for s in records("sessions")}
    for key, session in sessions.items():
        sid = session["student_id"]
        student = students[sid]
        eligible = (
            session["status"] == "scheduled"
            and student["status"] == "active"
            and datetime.fromisoformat(session["start"]) >= now + timedelta(hours=12)
        )
        for caller in [sid, student["coach_id"], *student["parent_ids"]]:
            await client.post("/reset")
            reply = await post(
                client,
                caller,
                "reschedule_session",
                session_id=key,
                new_datetime="2027-01-08T10:00Z",
            )
            assert reply["ok"] is eligible, (caller, key, reply)
            if eligible:
                assert reply["data"]["session"]["start"] == "2027-01-08T15:30:00+05:30"
                assert json.loads(log.read_text())["caller_id"] == caller
                writes += 1
            else:
                assert not log.read_bytes()
                refused += 1
    print(f"\nValid actions accepted and logged {writes}, ineligible moves refused {refused}")


async def test_shared_booking_lifecycle(client, tmp_path):
    # S001 and S044 share a mentor. S044 has two authorized parents.
    async def move(caller, session, start):
        return await post(
            client, caller, "reschedule_session", session_id=session, new_datetime=start
        )

    async def current(caller):
        result = await post(client, caller, "list_sessions", student_id="ST008", status="upcoming")
        return result["data"]["sessions"][0]["start"]

    old = await current("P006")
    assert (await move("P007", "S044", "2026-12-28T11:00:00Z"))["ok"]
    assert await current("P006") == "2026-12-28T16:30:00+05:30"
    # Repeating the move with a different offset cannot consume another slot.
    assert not (await move("ST008", "S044", await current("P006")))["ok"]
    assert not (await move("P001", "S001", "2026-12-28T17:14:59+05:30"))["ok"]
    assert (await move("P001", "S001", old))["ok"]  # Released slot is usable.
    assert (await move("C01", "S044", "2027-01-05T10:00Z"))["ok"]
    assert (await move("ST008", "S044", "2027-01-06T10:00Z"))["ok"]
    assert not (await move("P007", "S044", "2027-01-07T10:00Z"))["ok"]
    assert await current("P006") == "2027-01-06T15:30:00+05:30"
    path = tmp_path / "actions_log.jsonl"
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert [e["caller_id"] for e in events] == ["P007", "P001", "C01", "ST008"]
    assert (await client.post("/reset")).json()["ok"]
    assert await current("P007") == old and path.read_bytes() == b""
    print("\nShared calendar sequence passed, 4 accepted moves, 3 refusals, 4 log entries")

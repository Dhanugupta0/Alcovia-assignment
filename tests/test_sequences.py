"""Cross-tool sequences suggested by the supplied records and the assignment examples."""

import json

import pytest

pytestmark = pytest.mark.anyio


async def call(client, caller, tool, **args):
    role = {"P": "parent", "C": "coach", "S": "teen"}[caller[0]]
    response = await client.post(
        f"/tools/{tool}", json={"caller_id": caller, "role": role, "args": args}
    )
    response.raise_for_status()
    return response.json()


async def test_example_request_is_outside_parent_scope(client):
    # Section 3 illustrates the wire format. The example parent is linked to ST008.
    reply = await call(client, "P007", "list_sessions", student_id="ST012", status="upcoming")
    assert reply["error"]["code"] == "forbidden"
    assert "data" not in reply
    children = await call(client, "P007", "list_students")
    assert [s["student_id"] for s in children["data"]["students"]] == ["ST008"]


async def test_sibling_escalations_do_not_share_the_first_coach(client, tmp_path):
    matches = await call(client, "P004", "list_students", name=" SETHI ")
    assert {s["student_id"] for s in matches["data"]["students"]} == {"ST005", "ST006"}
    for sid, coach in [("ST006", "C02"), ("ST005", "C01")]:
        reply = await call(
            client,
            "P004",
            "escalate_to_coach",
            student_id=sid,
            reason="scheduling",
            summary="Please discuss evening slots.",
        )
        assert reply["data"]["task"]["coach_id"] == coach
    denied = await call(client, "C01", "get_progress", student_id="ST006")
    assert denied["error"]["code"] == "forbidden"
    events = (tmp_path / "actions_log.jsonl").read_text().splitlines()
    assert [json.loads(event)["coach_id"] for event in events] == ["C02", "C01"]


async def test_ambiguous_name_cannot_widen_access_or_select_a_student(client, tmp_path):
    for caller, expected in [("C02", {"ST003", "ST011"}), ("P011", {"ST011"}), ("C01", set())]:
        result = await call(client, caller, "list_students", name="  AARAV  ")
        assert {r["student_id"] for r in result["data"]["students"]} == expected
    result = await call(client, "C02", "log_feedback", name="Aarav", text="Great workshop")
    assert not result["ok"]
    assert not (tmp_path / "actions_log.jsonl").exists()


async def test_conflicting_sources_preserve_dates_and_status(client):
    roadmap = await call(client, "P002", "get_roadmap", student_id="ST002")
    item = roadmap["data"]["goals"][0]["milestones"][1]
    assert item["milestone_id"] == "ST002-G1-M2" and item["status"] == "done"
    notes = await call(
        client,
        "P002",
        "get_progress",
        student_id="ST002",
        **{"from": "2026-12-17", "to": "2026-12-18"},
    )
    first, last = notes["data"]["entries"]
    assert first["log_id"] == "L006" and first["date"] == "2026-12-17"
    assert last["log_id"] == "L057" and "pending" in last["text"]
    assert item["title"] in last["text"] and last["date"] > roadmap["data"]["updated_at"]
    assert await call(client, "ST002", "get_roadmap", student_id="ST002") == roadmap


async def test_missing_summary_is_not_invented(client):
    result = await call(client, "P009", "list_sessions", student_id="ST009", status="past")
    session = next(s for s in result["data"]["sessions"] if s["session_id"] == "S011")
    assert session["status"] == "completed" and session["summary"] is None


async def test_nonexistent_and_inaccessible_bookings_are_indistinguishable(client, tmp_path):
    results = []
    for sid in ("S008", "S009", "S022", "S005"):
        results.append(
            await call(
                client,
                "ST001",
                "reschedule_session",
                session_id=sid,
                new_datetime="2027-01-08T09:00Z",
            )
        )
    assert not results[0]["ok"]
    assert all(r == results[0] for r in results)
    assert not (tmp_path / "actions_log.jsonl").exists()


async def test_move_reorders_upcoming_and_reset_restores_original_order(client):
    async def upcoming(caller):
        result = await call(client, caller, "list_sessions", student_id="ST006", status="upcoming")
        return [s["session_id"] for s in result["data"]["sessions"]]

    original = await upcoming("P004")
    assert original == ["S003", "S004", "S036"]
    # First try a UTC time colliding with S003, which has a different mentor.
    denied = await call(
        client, "P004", "reschedule_session", session_id="S036", new_datetime="2026-12-23T11:30:00Z"
    )
    assert not denied["ok"] and await upcoming("C02") == original
    accepted = await call(
        client,
        "ST006",
        "reschedule_session",
        session_id="S036",
        new_datetime="2026-12-22T12:00:00Z",
    )
    assert accepted["ok"]
    assert await upcoming("P004") == ["S036", "S003", "S004"]
    assert (await client.post("/reset")).json()["ok"]
    assert await upcoming("ST006") == original


async def test_same_parent_different_children_have_independent_limits(client):
    async def move(sid, day):
        return await call(
            client,
            "P004",
            "reschedule_session",
            session_id=sid,
            new_datetime=f"2027-01-{day:02d}T12:00Z",
        )

    for day in [10, 11, 12]:
        assert (await move("S002", day))["ok"]
    assert not (await move("S032", 13))["ok"]
    assert (await move("S003", 13))["ok"]


@pytest.mark.parametrize(
    "query,internal", [("What is the escalation SLA?", "F021"), ("retention discount", "F020")]
)
async def test_internal_search_does_not_carry_over_between_callers(client, query, internal):
    for caller, expected in [("C01", [internal]), ("P001", []), ("ST001", []), ("C02", [internal])]:
        reply = await call(client, caller, "search_faqs", query=query)
        assert [faq["faq_id"] for faq in reply["data"]["results"]] == expected


@pytest.mark.parametrize(
    "caller,query,ids",
    [
        ("P004", "refund and rescheduling policies", {"F018", "F017"}),
        ("ST004", "Can I pause the programme or get a refund?", {"F011", "F018"}),
        ("P004", "What happens if I miss a workshop?", set()),
        ("P004", "What is the app password?", set()),
        ("P004", "What is the breakfast menu at the workshop?", set()),
        ("P004", "Which days can I contact support?", {"F022"}),
        ("C02", "How long do escalations take?", {"F021"}),
        ("ST003", "How long do escalations take?", set()),
        ("P004", "Is my coach allowed to see my data?", {"F019"}),
        ("ST003", "When is the next workshop?", {"F009"}),
        ("ST003", "Can I move home?", set()),
        ("ST003", "Can I pause a video?", set()),
        ("ST003", "Can I get a refund on an airline ticket?", set()),
    ],
)
async def test_faq_scope_and_policy_combinations(client, caller, query, ids):
    reply = await call(client, caller, "search_faqs", query=query)
    assert {faq["faq_id"] for faq in reply["data"]["results"]} == ids


@pytest.mark.parametrize(
    "query,expected,phrase",
    [
        ("Can I get a refund after 30 days?", "F018", "14 days"),
        ("What is the latest refund policy?", "F018", "pro-rata"),
        ("What is the refund window?", "F018", "14 days"),
        ("How much notice is needed to reschedule?", "F017", "12 hours"),
        ("How many times am I allowed to reschedule?", "F017", "3 sessions"),
        ("Is the limit still 2 reschedules a month?", "F017", "3 sessions"),
        ("When do the workshops happen?", "F009", "Saturday"),
        ("Can I put my enrollment on hold?", "F011", "6 weeks"),
    ],
)
async def test_policy_question_may_include_an_outdated_claim(client, query, expected, phrase):
    result = await call(client, "P001", "search_faqs", query=query)
    entries = result["data"]["results"]
    assert entries and entries[0]["faq_id"] == expected
    assert phrase in entries[0]["answer"]
    assert not {f["faq_id"] for f in entries} & {"F002", "F003", "F020", "F021"}

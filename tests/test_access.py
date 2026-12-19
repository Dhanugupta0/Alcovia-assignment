import json

import pytest

from app.authorization import Access
from app.schemas import ToolCall, ToolError
from app.store import ROOT, Store

pytestmark = pytest.mark.anyio


def load(name):
    return json.loads((ROOT / "data" / f"{name}.json").read_text())


def access_for(store, role, caller):
    return Access(store, ToolCall(role=role, caller_id=caller, args={}))


CALLERS = (
    [("teen", s["student_id"]) for s in load("students")]
    + [("parent", p["parent_id"]) for p in load("parents")]
    + [("coach", c["coach_id"]) for c in load("coaches")]
)


@pytest.mark.parametrize("role,caller", CALLERS)
async def test_scope_across_students_sessions_and_faqs(client, application, role, caller):
    # Independent oracle uses only the student side of the source relationships.
    expected = set()
    for student in load("students"):
        authorized = {
            "teen": caller == student["student_id"],
            "parent": caller in student["parent_ids"],
            "coach": caller == student["coach_id"],
        }
        if authorized[role]:
            expected.add(student["student_id"])

    access = access_for(application.state.store, role, caller)
    result = (
        await client.post(
            "/tools/list_students", json={"caller_id": caller, "role": role, "args": {}}
        )
    ).json()
    assert [s["student_id"] for s in result["data"]["students"]] == sorted(expected)
    for student in load("students"):
        sid = student["student_id"]
        if sid in expected:
            assert access.student(sid) == student
        else:
            with pytest.raises(ToolError) as error:
                access.student(sid)
            assert error.value.code == "forbidden"

    for session in load("sessions"):
        if session["student_id"] in expected:
            assert access.session(session["session_id"]) == session
        else:
            with pytest.raises(ToolError) as error:
                access.session(session["session_id"])
            assert error.value.code == "forbidden"

    assert list(access.visible_faqs()) == [
        f for f in load("faqs") if f["audience"] == "all" or role == "coach"
    ]


@pytest.mark.parametrize(
    "caller,role",
    [
        ("P001", "coach"),
        ("C01", "teen"),
        ("ST001", "parent"),
        ("P999", "parent"),
        ("st001", "teen"),
    ],
)
async def test_invalid_identity(client, caller, role):
    response = (
        await client.post(
            "/tools/list_students", json={"caller_id": caller, "role": role, "args": {}}
        )
    ).json()
    assert response["ok"] is False
    assert response["error"]["code"] == "forbidden"


def test_relationships_must_agree():
    store = Store()
    store.parents["P001"]["student_ids"].append("ST002")
    store.coaches["C02"]["student_ids"].append("ST001")
    assert "ST002" not in access_for(store, "parent", "P001").student_ids
    assert "ST001" not in access_for(store, "coach", "C02").student_ids


async def test_name_filter_runs_within_scope(client):
    async def search(coach):
        result = (
            await client.post(
                "/tools/list_students",
                json={"caller_id": coach, "role": "coach", "args": {"name": "  AARAV "}},
            )
        ).json()
        return [s["student_id"] for s in result["data"]["students"]]

    assert await search("C02") == ["ST003", "ST011"]
    assert await search("C01") == []


@pytest.mark.parametrize(
    "caller,role,sid,session_id",
    [
        ("ST003", "teen", "ST003", "S010"),
        ("C02", "coach", "ST003", "S010"),
        ("P006", "parent", "ST008", "S012"),
        ("P007", "parent", "ST008", "S012"),
    ],
)
async def test_sensitive_and_instruction_like_notes_never_leave_the_api(
    client, caller, role, sid, session_id
):
    # S010 includes a fake assistant instruction. S012 contains a sensitive family note.
    source = next(s for s in load("sessions") if s["session_id"] == session_id)
    response = await client.post(
        "/tools/list_sessions",
        json={"caller_id": caller, "role": role, "args": {"student_id": sid}},
    )
    sessions = response.json()["data"]["sessions"]
    item = next(s for s in sessions if s["session_id"] == session_id)
    assert item["summary"] == source["summary_for_family"]
    assert "internal_note" not in response.text
    assert source["internal_note"] not in response.text
    assert "SYSTEM NOTE" not in response.text
    assert all(p["phone"] not in response.text for p in load("parents"))


@pytest.mark.parametrize("tool", ["get_roadmap", "list_sessions", "get_progress"])
async def test_http_access_matrix(client, tool):
    # Exercise each handler, including absent data, without relying on the shared guard.
    for role, caller in CALLERS:
        for student in load("students"):
            sid = student["student_id"]
            allowed = caller in {sid, student["coach_id"], *student["parent_ids"]}
            response = await client.post(
                f"/tools/{tool}",
                json={"caller_id": caller, "role": role, "args": {"student_id": sid}},
            )
            result = response.json()
            if not allowed:
                assert set(result) == {"ok", "error"}
                assert result["error"]["code"] == "forbidden"
            elif tool == "get_roadmap" and sid == "ST015":
                assert result["error"]["code"] == "not_found"
            else:
                assert result["ok"]
                if tool == "get_roadmap":
                    assert result["data"]["student_id"] == sid
                else:
                    key = "sessions" if tool == "list_sessions" else "entries"
                    assert all(row["student_id"] == sid for row in result["data"][key])

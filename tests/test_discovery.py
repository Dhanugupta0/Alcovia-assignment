import json

import pytest
from jsonschema import Draft202012Validator

from app.store import ROOT

pytestmark = pytest.mark.anyio
SAMPLES = json.loads((ROOT / "data/sample_calls.json").read_text())


async def test_discovery_lists_only_public_tools_and_has_no_side_effects(client, application):
    response = await client.get("/tools")
    assert response.status_code == 200
    tools = response.json()
    assert sorted(t["name"] for t in tools) == sorted(case["tool"] for case in SAMPLES)
    for tool in tools:
        assert set(tool) == {"name", "description", "parameters"}
        assert tool["description"].strip()
        schema = tool["parameters"]
        Draft202012Validator.check_schema(schema)
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert not {"caller_id", "role", "args"} & schema["properties"].keys()
        assert all(field["description"] for field in schema["properties"].values())
    assert not application.state.log_path.exists()


@pytest.mark.parametrize("case", SAMPLES, ids=lambda case: case["tool"])
async def test_discovered_tool_accepts_sample_and_rejects_extra_input(client, case):
    tools = (await client.get("/tools")).json()
    tool = next(t for t in tools if t["name"] == case["tool"])
    schema = tool["parameters"]
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    request = case["request"]
    validator.validate(request["args"])
    url = f"/tools/{tool['name']}"

    bad_inputs = [request["args"] | {"role": "coach"}]
    for required in schema.get("required", []):
        bad_inputs.append({k: v for k, v in request["args"].items() if k != required})
    for args in bad_inputs:
        assert not validator.is_valid(args)
        response = await client.post(url, json=request | {"args": args})
        assert response.json()["error"]["code"] == "invalid_request"

    assert (await client.post(url, json=request)).json() == case["response"]


@pytest.mark.parametrize(
    "name,changes",
    [
        ("list_sessions", {"status": "cancelled"}),
        ("get_progress", {"from": "2026-02-30"}),
        ("get_progress", {"start": "2026-01-01"}),
        ("log_feedback", {"text": "   "}),
        ("escalate_to_coach", {"summary": "\t"}),
        ("search_faqs", {"query": ""}),
        ("reschedule_session", {"new_datetime": 1234567890}),
    ],
)
async def test_schema_constraints_match_runtime(client, name, changes):
    tools = (await client.get("/tools")).json()
    schema = next(t["parameters"] for t in tools if t["name"] == name)
    request = next(c["request"] for c in SAMPLES if c["tool"] == name)
    args = request["args"] | changes
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    assert not validator.is_valid(args)
    response = await client.post(f"/tools/{name}", json=request | {"args": args})
    assert response.json()["error"]["code"] == "invalid_request"

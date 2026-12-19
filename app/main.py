from asyncio import Lock
from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from .authorization import Access
from .registry import TOOLS, describe_tools
from .schemas import ToolCall, ToolError
from .store import ROOT, Store


def validate_args(model, args):
    try:
        return model.model_validate(args)
    except ValidationError as exc:
        issue = exc.errors(include_input=False)[0]
        field = issue["loc"][0] if issue["loc"] else "arguments"
        if issue["type"] == "extra_forbidden":
            field = "arguments"
        raise ToolError("invalid_request", f"Invalid {field}. {issue['msg']}") from exc


def create_app(data_dir: Path = ROOT / "data", log_path: Path = ROOT / "actions_log.jsonl"):
    app = FastAPI(title="Alcovia Assistant Tools")
    app.state.store = Store(data_dir)
    app.state.store.replay(log_path)
    app.state.lock = Lock()
    app.state.log_path = log_path

    @app.exception_handler(ToolError)
    async def tool_error(request, exc):
        return JSONResponse({"ok": False, "error": {"code": exc.code, "message": str(exc)}})

    @app.exception_handler(RequestValidationError)
    async def invalid_call(request, exc):
        return await tool_error(request, ToolError("invalid_request", "Invalid tool request."))

    @app.exception_handler(OSError)
    async def storage_error(request, exc):
        return JSONResponse(
            {
                "ok": False,
                "error": {
                    "code": "invalid_request",
                    "message": "Storage unavailable. Please retry later.",
                },
            },
            status_code=503,
        )

    @app.get("/tools")
    async def discover():
        return describe_tools()

    @app.post("/reset")
    async def reset():
        async with app.state.lock:
            fresh = Store(data_dir)
            if log_path.exists():
                log_path.write_text("", encoding="utf-8")
            else:
                log_path.touch(mode=0o600)
            app.state.store = fresh
        return {"ok": True, "data": {}}

    @app.post("/tools/{tool_name}")
    async def execute(tool_name: str, call: ToolCall):
        if tool_name not in TOOLS:
            raise ToolError("not_found", "Unknown tool.")
        tool = TOOLS[tool_name]
        # Reset and tool calls share a single snapshot through validation and commit.
        async with app.state.lock:
            store = app.state.store
            access = Access(store, call)
            args = validate_args(tool.args, call.args)
            if tool.is_action:
                data, details = tool.handler(access, args)
                store.commit(
                    log_path,
                    {
                        "action": tool_name,
                        "caller_id": call.caller_id,
                        "role": call.role,
                        "timestamp": store.now.isoformat(),
                        **details,
                    },
                )
            else:
                data = tool.handler(access, args)
        return {"ok": True, "data": data}

    return app


app = create_app()

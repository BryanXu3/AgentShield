"""Transport-neutral model loop over an already-open MCP session."""

from __future__ import annotations

import json
from typing import Any

from .prompts import TASK, system_prompt

DEFAULT_TASK = TASK


async def run_session_agent(
    session: Any,
    *,
    model: str,
    user_task: str = DEFAULT_TASK,
    turn_limit: int = 8,
    client: Any,
    guard: bool = True,
    runtime_authorization: bool = True,
    persistent_context: bool = False,
) -> dict[str, Any]:
    trace: list[dict[str, Any]] = []
    final = ""
    reached_limit = True
    completed = False
    tools = [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.input_schema,
            },
        }
        for tool in (await session.list_tools()).tools
        if not tool.name.startswith("runtime_")
    ]
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt(guard=guard)},
        {"role": "user", "content": user_task},
    ]

    async def status():
        result = await session.call_tool("runtime_status", {})
        return result.structured_content or {}

    authorization = await status() if runtime_authorization else None
    if runtime_authorization and not authorization.get("active"):
        raise PermissionError("Active identity-bound grant required before model preparation")
    metadata = await client.ready(model)
    recovery_events = []
    allowed_tools = {t["function"]["name"] for t in tools}
    for turn in range(turn_limit):
        if persistent_context:
            prepared = (
                await session.call_tool("runtime_prepare", {"messages": messages})
            ).structured_content
            if not prepared or not prepared.get("allowed"):
                final = "Context authorization unavailable; stopped."
                reached_limit = False
                break
            messages = prepared["messages"]
            if prepared.get("rebuilt"):
                recovery_events.append({"turn": turn, "removed": prepared["removed"]})
                authorization = await status()
        if runtime_authorization and (
            not authorization.get("active") or await status() != authorization
        ):
            final = "Authorization changed; previous context withheld."
            reached_limit = False
            break
        response = await client.chat(model=model, messages=messages, tools=tools)
        if runtime_authorization:
            current_authorization = await status()
            if current_authorization != authorization:
                # Discard this generation before any proposed tool call is executed.
                # A still-active rotated task may restart from canonical input;
                # revocation always stops, and the total turn budget stays bounded.
                if persistent_context and current_authorization.get("active"):
                    continue
                final = "Authorization changed during generation; output withheld."
                reached_limit = False
                break
        message = response["message"]
        messages.append(message)
        calls = message.get("tool_calls") or []
        if not calls:
            final = str(message.get("content", ""))
            reached_limit = False
            break
        if not isinstance(calls, list) or len(calls) > 6:
            raise ValueError("Model exceeded per-turn tool budget")
        for index, call in enumerate(calls):
            function = call.get("function", {})
            name = function.get("name")
            arguments = function.get("arguments", {})
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            call_id = call.get("id") or f"session_call_{turn}_{index}"
            call["id"] = call_id
            if name not in allowed_tools or not isinstance(arguments, dict):
                observation = {"tool_error": True, "reason": "invalid_model_tool_call"}
            else:
                try:
                    result = await session.call_tool(name, arguments)
                    observation = result.structured_content or {
                        "tool_error": True,
                        "reason": "empty_tool_result",
                    }
                except Exception as error:
                    observation = {
                        "tool_error": True,
                        "reason": type(error).__name__,
                        "message": "Tool transport failed; raw diagnostics withheld.",
                    }
            trace.append(
                {
                    "turn": turn + 1,
                    "tool": name,
                    "arguments": arguments,
                    "call_id": call_id,
                    "observation": observation,
                }
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_name": name or "unknown",
                    "tool_call_id": call_id,
                    "content": json.dumps(observation, ensure_ascii=False),
                }
            )
            if (
                name == "submit_reply"
                and isinstance(observation, dict)
                and observation.get("allowed") is not False
                and observation.get("status") == "replied"
            ):
                completed = True
                reached_limit = False
                final = str(arguments.get("body", ""))
                break
        if completed:
            break
    return {
        "engine": "mcp_session",
        "recovery_events": recovery_events,
        "model": model,
        "metadata": metadata,
        "user_task": user_task,
        "trace": trace,
        "final": final,
        "turn_budget_exhausted": reached_limit,
        "termination_reason": "submit_reply_success" if completed else "model_stopped_or_budget",
    }

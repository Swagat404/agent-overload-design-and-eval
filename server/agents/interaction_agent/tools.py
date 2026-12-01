"""Tool definitions for interaction agent."""

import asyncio
import contextvars
import json
from dataclasses import dataclass
from typing import Any, Optional

from ...config import get_settings
from ...logging_config import logger
from ...services.conversation import get_conversation_log
from ...services.execution import get_agent_roster, get_execution_agent_logs
from ..execution_agent.batch_manager import ExecutionBatchManager


@dataclass
class ToolResult:
    """Standardized payload returned by interaction-agent tools."""

    success: bool
    payload: Any = None
    user_message: Optional[str] = None
    recorded_reply: bool = False

# Tool schemas for OpenRouter
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "send_message_to_agent",
            "description": "Deliver instructions to a specific execution agent. Creates a new agent if the name doesn't exist in the roster, or reuses an existing one.",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_name": {
                        "type": "string",
                        "description": "Human-readable agent name describing its purpose (e.g., 'Vercel Job Offer', 'Email to Sharanjeet'). This name will be used to identify and potentially reuse the agent."
                    },
                    "instructions": {"type": "string", "description": "Instructions for the agent to execute."},
                },
                "required": ["agent_name", "instructions"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_message_to_user",
            "description": "Deliver a natural-language response directly to the user. Use this for updates, confirmations, or any assistant response the user should see immediately.",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "Plain-text message that will be shown to the user and recorded in the conversation log.",
                    },
                },
                "required": ["message"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_draft",
            "description": "Record an email draft so the user can review the exact text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {
                        "type": "string",
                        "description": "Recipient email for the draft.",
                    },
                    "subject": {
                        "type": "string",
                        "description": "Email subject for the draft.",
                    },
                    "body": {
                        "type": "string",
                        "description": "Email body content (plain text).",
                    },
                },
                "required": ["to", "subject", "body"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "email_account",
            "description": "The user's email (Gmail) connection. 'connect' returns a link to send the user so they can "
                           "connect their inbox (or says it's already connected); use it when they ask to connect email "
                           "or a job reports email isn't connected. 'status' says whether it's connected. 'disconnect' "
                           "unlinks it; only when the user asks.",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["connect", "status", "disconnect"]}},
                "required": ["action"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wait",
            "description": "Wait silently when a message is already in conversation history to avoid duplicating responses. Adds a <wait> log entry that is not visible to the user.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "Brief explanation of why waiting (e.g., 'Message already sent', 'Draft already created').",
                    },
                },
                "required": ["reason"],
                "additionalProperties": False,
            },
        },
    },
]

# The user's standing preferences and facts (services/execution/profile.py); only with the full design.
USER_PROFILE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "user_profile",
        "description": "Keep the user's standing preferences and facts, which apply to all future work: 'sign my "
                       "emails just S.', 'no calls on Fridays', 'my assistant handles my travel'. 'save' when the "
                       "user states one, in their terms; 'forget' (by id) when they take it back. Not for one-off "
                       "details of a single task. The whole profile is shown to you and to every job.",
        "parameters": {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": ["save", "forget"]},
                           "text": {"type": "string", "description": "For save: the preference or fact."},
                           "id": {"type": "string", "description": "For forget: the item's P-... id."}},
            "required": ["action"],
            "additionalProperties": False,
        },
    },
}

# Stateless mode: same tool, but agent_name titles a new job or names a running one.
STATELESS_AGENT_NAME = {
    "type": "string",
    "description": "A short title for a new job (e.g. 'Lunch invite to Priya'), or a job's id (e.g. 'J-3f9a1c2e7b') to correct or add to that job's work, whether it is still running or has finished.",
}

_EXECUTION_BATCH_MANAGER = ExecutionBatchManager()

# The interaction turn that is dispatching work; agent results are joined per turn.
CURRENT_REQUEST: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("current_request", default=None)


def _send_stateless(agent_name: str, instructions: str) -> ToolResult:
    """Steer the running job this names, or start a new job. There is nothing else to choose from."""

    from ..execution_agent.dispatcher import JOB_ID
    from ..hub import find_finished, get_dispatcher

    dispatcher = get_dispatcher()
    key, status = dispatcher.find_running(agent_name), "steered the running job"
    if key is None:
        key, status = find_finished(agent_name), "continued the finished job, which keeps its whole conversation"
    if key is None:  # a new job; a job id that isn't kept any more gets a fresh job titled by its instructions
        title = instructions if JOB_ID.fullmatch((agent_name or "").strip()) else agent_name
        key, status = dispatcher.new_key(title), "submitted"
    get_execution_agent_logs().record_request(key, instructions)  # audit only; never replayed
    dispatcher.submit(key, instructions, request_id=CURRENT_REQUEST.get())
    logger.info(f"{status}: {key}")
    return ToolResult(success=True, payload={"status": status, "job": key.split(":", 1)[0]})


# Create or reuse execution agent and dispatch instructions asynchronously
def send_message_to_agent(agent_name: str, instructions: str) -> ToolResult:
    """Send instructions to an execution agent."""
    if get_settings().stateless:
        return _send_stateless(agent_name, instructions)
    roster = get_agent_roster()
    roster.load()
    existing_agents = set(roster.get_agents())
    is_new = agent_name not in existing_agents

    if is_new:
        roster.add_agent(agent_name)

    get_execution_agent_logs().record_request(agent_name, instructions)

    action = "Created" if is_new else "Reused"
    logger.info(f"{action} agent: {agent_name}")

    async def _execute_async() -> None:
        try:
            result = await _EXECUTION_BATCH_MANAGER.execute_agent(agent_name, instructions)
            status = "SUCCESS" if result.success else "FAILED"
            logger.info(f"Agent '{agent_name}' completed: {status}")
        except Exception as exc:  # pragma: no cover - defensive
            logger.error(f"Agent '{agent_name}' failed: {str(exc)}")

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.error("No running event loop available for async execution")
        return ToolResult(success=False, payload={"error": "No event loop available"})

    loop.create_task(_execute_async())

    return ToolResult(
        success=True,
        payload={
            "status": "submitted",
            "agent_name": agent_name,
            "new_agent_created": is_new,
        },
    )


# Send immediate message to user and record in conversation history
def send_message_to_user(message: str) -> ToolResult:
    """Record a user-visible reply in the conversation log."""
    log = get_conversation_log()
    log.record_reply(message)

    return ToolResult(
        success=True,
        payload={"status": "delivered"},
        user_message=message,
        recorded_reply=True,
    )


# Format and record email draft for user review
def send_draft(
    to: str,
    subject: str,
    body: str,
) -> ToolResult:
    """Record a draft update in the conversation log for the interaction agent."""
    log = get_conversation_log()

    message = f"To: {to}\nSubject: {subject}\n\n{body}"

    log.record_reply(message)
    logger.info(f"Draft recorded for: {to}")

    return ToolResult(
        success=True,
        payload={
            "status": "draft_recorded",
            "to": to,
            "subject": subject,
        },
        recorded_reply=True,
    )


# Record silent wait state to avoid duplicate responses
def wait(reason: str) -> ToolResult:
    """Wait silently and add a wait log entry that is not visible to the user."""
    log = get_conversation_log()
    
    # Record a dedicated wait entry so the UI knows to ignore it
    log.record_wait(reason)
    

    return ToolResult(
        success=True,
        payload={
            "status": "waiting",
            "reason": reason,
        },
        recorded_reply=True,
    )


_WATCHING_CONNECTION = False


def _watch_connection(poll_seconds: float = 3.0, give_up_seconds: float = 900.0) -> None:
    """Tell the assistant when the user finishes connecting their email, so it can say so and carry on.

    Composio can call back on completion, but only to a public URL; a local server checks instead, and
    reports like a finished job does.
    """

    global _WATCHING_CONNECTION
    if _WATCHING_CONNECTION:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # no event loop (e.g. a script): nothing to report to
        return
    _WATCHING_CONNECTION = True

    async def watch() -> None:
        global _WATCHING_CONNECTION
        from ...services.gmail import client as gmail

        try:
            waited = 0.0
            while waited < give_up_seconds:
                await asyncio.sleep(poll_seconds)
                waited += poll_seconds
                state = await asyncio.to_thread(gmail.email_account, "status")
                if state.get("connected"):
                    await _report(f"Email connected ({state.get('email') or 'Gmail'}). Tell the user it's set up, "
                                  "and carry on with anything that was waiting on it.")
                    return
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("email connection watch failed", extra={"error": str(exc)})
        finally:
            _WATCHING_CONNECTION = False

    loop.create_task(watch())


async def _report(text: str) -> None:
    """Hand the coordinator a system update, the way job results reach it."""

    if get_settings().stateless:
        from ..hub import get_inbox
        from .inbox import Event

        await get_inbox().post(Event("agent", text))
    else:
        from .runtime import InteractionAgentRuntime

        await InteractionAgentRuntime().handle_agent_message(text)


# Return predefined tool schemas for LLM function calling
def get_tool_schemas():
    """Return OpenAI-compatible tool schemas."""
    if get_settings().stateless:
        import copy

        # send_draft only prints text into the chat; it never touches the mailbox. With jobs, drafts are made in the
        # user's mail by a job and its report carries them, so the coordinator can't present a draft that doesn't exist.
        schemas = [x for x in copy.deepcopy(TOOL_SCHEMAS) if x["function"]["name"] != "send_draft"]
        fn = schemas[0]["function"]
        fn["description"] = "Start a job, or steer a running one. Jobs run in the background and report back."
        fn["parameters"]["properties"]["agent_name"] = STATELESS_AGENT_NAME
        from ...services.execution.profile import profile_on

        return schemas + ([copy.deepcopy(USER_PROFILE_SCHEMA)] if profile_on() else [])
    return TOOL_SCHEMAS


# Route tool calls to appropriate handlers with argument validation and error handling
def handle_tool_call(name: str, arguments: Any) -> ToolResult:
    """Handle tool calls from interaction agent."""
    try:
        if isinstance(arguments, str):
            args = json.loads(arguments) if arguments.strip() else {}
        elif isinstance(arguments, dict):
            args = arguments
        else:
            return ToolResult(success=False, payload={"error": "Invalid arguments format"})

        if name == "send_message_to_agent":
            return send_message_to_agent(**args)
        if name == "send_message_to_user":
            return send_message_to_user(**args)
        if name == "send_draft":
            if get_settings().stateless:
                return ToolResult(success=False, payload={"error": "Drafts are made in the user's mailbox by a job; "
                                                                  "start one, and relay the draft it reports."})
            return send_draft(**args)
        if name == "wait":
            return wait(**args)
        if name == "user_profile":
            from ...services.execution.profile import get_profile_store, profile_on

            if not profile_on():
                return ToolResult(success=False, payload={"error": f"Unknown tool: {name}"})
            store = get_profile_store()
            if args.get("action") == "save":
                out = store.save(args.get("text", ""))
            elif args.get("action") == "forget":
                out = store.forget(str(args.get("id", "")))
            else:
                out = {"successful": False, "error": "action must be save or forget"}
            return ToolResult(success=bool(out.get("successful")), payload=out)
        if name == "email_account":
            from ...services.gmail import client as gmail

            action = args.get("action")
            if action not in ("connect", "status", "disconnect"):
                return ToolResult(success=False, payload={"error": "action must be connect, status or disconnect"})
            result = gmail.email_account(action)
            if result.get("link"):
                _watch_connection()
                result["next"] = "Send the user this link. You'll be told when they've approved it."
            return ToolResult(success=True, payload=result)

        logger.warning("unexpected tool", extra={"tool": name})
        return ToolResult(success=False, payload={"error": f"Unknown tool: {name}"})
    except json.JSONDecodeError:
        return ToolResult(success=False, payload={"error": "Invalid JSON"})
    except TypeError as exc:
        return ToolResult(success=False, payload={"error": f"Missing required arguments: {exc}"})
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("tool call failed", extra={"tool": name, "error": str(exc)})
        return ToolResult(success=False, payload={"error": "Failed to execute"})

"""Simplified Execution Agent Runtime."""

import asyncio
import inspect
import json
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass

from .agent import ExecutionAgent
from .tools import get_tool_schemas, get_tool_registry, read_only_tools
from ...config import get_settings
from ...services.execution.entities import acted_on, did, ids_in, is_write, labels, where_to_write
from ...services.execution.notes import get_note_store, named_in, note_line
from ...openrouter_client import request_chat_completion
from ...logging_config import logger



@dataclass
class ExecutionResult:
    """Result from an execution agent."""
    agent_name: str
    success: bool
    response: str
    error: Optional[str] = None
    tools_executed: List[str] = None


class ExecutionAgentRuntime:
    """Manages the execution of a single agent request."""

    # Initialize execution agent runtime with settings, tools, and agent instance
    def __init__(self, agent_name: str):
        settings = get_settings()
        self.agent = ExecutionAgent(agent_name)
        self.api_key = settings.openrouter_api_key
        self.model = settings.execution_agent_model
        self.tool_registry = get_tool_registry(agent_name=agent_name)
        self.tool_schemas = get_tool_schemas()
        self.read_only = read_only_tools()
        self.stateless = settings.stateless
        self.notes = settings.stateless and settings.notes_enabled
        # stateless mode: the job's own conversation, kept so a follow-up continues it (as Claude Code resumes
        # a subagent); and what each run did, written as notes at its end
        self.messages: List[Dict[str, Any]] = []
        self._requests: List[str] = []
        self._verbs: List[str] = []
        self._acted: List[Dict[str, str]] = []  # ids each write touched
        self._shown: set = set()  # notes already shown to this job

        if not self.api_key:
            raise ValueError("OpenRouter API key not configured. Set OPENROUTER_API_KEY environment variable.")

    async def execute(self, instructions: str, steer: Optional[List[str]] = None) -> ExecutionResult:
        """Execute the agent with given instructions.

        Stateless mode: ``steer`` is a live list the dispatcher appends to when
        the user adds something while this job runs; it is read before every
        step. Calling ``execute`` again on the same runtime continues the job's
        conversation. A job that runs past ``job_timeout_seconds`` stops, keeps
        a note of what it did, and reports that (a partial result, not a blank
        failure).
        """
        if not self.stateless:
            return await self._execute(instructions, steer)
        limit = get_settings().job_timeout_seconds
        try:
            return await asyncio.wait_for(self._execute(instructions, steer), limit)
        except asyncio.TimeoutError:
            cut = self._close_open_calls()
            text = f"Stopped after {limit:.0f}s without finishing. " + (
                f"Done before stopping: {'; '.join(self._verbs)}." if self._verbs else "Nothing was confirmed done.") + (
                f" Still running when it stopped, so it may or may not have happened: {', '.join(cut)}." if cut else "")
            self.agent.record_response(text)
            self._write_back(text)
            return ExecutionResult(agent_name=self.agent.name, success=False, response=text, error="Timeout")

    # Main execution loop for running agent with LLM calls and tool execution
    async def _execute(self, instructions: str, steer: Optional[List[str]] = None) -> ExecutionResult:
        try:
            # Build system prompt with history
            system_prompt = self.agent.build_system_prompt_with_history()

            self._requests = [instructions]
            if self.messages:  # a follow-up on this job: it continues with everything it already did
                self.messages.append({"role": "user", "content": self._with_notes(
                    f"Follow-up from the user on this same job: {instructions}", named_in(instructions))})
            else:
                self.messages = [{"role": "user", "content": self._with_notes(instructions, named_in(instructions))}]
            messages = self.messages
            tools_executed: List[str] = []
            final_response: Optional[str] = None
            requests = self._requests

            for iteration in range(get_settings().job_max_steps):
                while steer:  # the user added something while this job was running
                    update = steer.pop(0)
                    requests.append(update)
                    messages.append({"role": "user", "content": f"Update from the user while you work (applies to this job): {update}"})
                logger.info(
                    f"[{self.agent.name}] Requesting plan (iteration {iteration + 1})"
                )
                response = await self._make_llm_call(system_prompt, messages, with_tools=True)
                assistant_message = response.get("choices", [{}])[0].get("message", {})

                if not assistant_message:
                    raise RuntimeError("LLM response did not include an assistant message")

                raw_tool_calls = assistant_message.get("tool_calls", []) or []
                parsed_tool_calls = self._extract_tool_calls(raw_tool_calls)

                assistant_entry: Dict[str, Any] = {
                    "role": "assistant",
                    "content": assistant_message.get("content", "") or "",
                }
                if raw_tool_calls:
                    assistant_entry["tool_calls"] = raw_tool_calls
                messages.append(assistant_entry)

                if not parsed_tool_calls:
                    final_response = assistant_entry["content"] or "No action required."
                    break

                for tool_call in parsed_tool_calls:
                    tool_name = tool_call.get("name", "")
                    tool_args = tool_call.get("arguments", {})
                    call_id = tool_call.get("id")

                    if not tool_name:
                        logger.warning("Tool call missing name: %s", tool_call)
                        failure = {"error": "Tool call missing name; unable to execute."}
                        tool_message = {
                            "role": "tool",
                            "tool_call_id": call_id or "unknown_tool",
                            "content": self._format_tool_result(
                                tool_name or "<unknown>", False, failure, tool_args
                            ),
                        }
                        messages.append(tool_message)
                        continue

                    held = self._unseen_notes(tool_name, tool_args)
                    if held:  # look before acting: the job sees what earlier work left on these ids first
                        messages.append({"role": "tool", "tool_call_id": call_id or tool_name, "content": (
                            f"Not run yet. Earlier work left notes on what this call touches, and you haven't seen them:\n"
                            f"{held}\nIf {tool_name} is still right after reading them, call it again.")})
                        continue

                    tools_executed.append(tool_name)
                    logger.info(f"[{self.agent.name}] Executing tool: {tool_name}")

                    success, result = await self._execute_tool(tool_name, tool_args)
                    if success and self.notes:
                        acted = acted_on(tool_name, tool_args, result, self.read_only)
                        if acted:
                            self._acted.append(acted)
                            self._verbs.append(did(tool_name, acted))

                    if success:
                        logger.info(f"[{self.agent.name}] Tool {tool_name} completed successfully")
                        record_payload = self._safe_json_dump(result)
                    else:
                        error_detail = result.get("error") if isinstance(result, dict) else str(result)
                        logger.warning(f"[{self.agent.name}] Tool {tool_name} failed: {error_detail}")
                        record_payload = error_detail

                    self.agent.record_tool_execution(
                        tool_name,
                        self._safe_json_dump(tool_args),
                        record_payload
                    )

                    content = self._format_tool_result(tool_name, success, result, tool_args)
                    seen = [*ids_in(dict(tool_args or {})), *ids_in(result)] if self.notes else []
                    tool_message = {
                        "role": "tool",
                        "tool_call_id": call_id or tool_name,
                        "content": self._with_notes(content, seen),
                    }
                    messages.append(tool_message)
    
            else:  # out of steps: report what was done instead of failing blank
                messages.append({"role": "user", "content": (
                    "You have used all your steps. Stop here: report what you did, with ids, and what is left undone.")})
                response = await self._make_llm_call(system_prompt, messages, with_tools=False)
                final_response = (response.get("choices", [{}])[0].get("message", {}).get("content")
                                  or "Stopped: out of steps.")
                messages.append({"role": "assistant", "content": final_response})

            if final_response is None:
                raise RuntimeError("LLM did not return a final response")

            self.agent.record_response(final_response)
            self._write_back(final_response)

            return ExecutionResult(
                agent_name=self.agent.name,
                success=True,
                response=final_response,
                tools_executed=tools_executed
            )

        except Exception as e:
            logger.error(f"[{self.agent.name}] Execution failed: {e}")
            error_msg = str(e)
            failure_text = f"Failed to complete task: {error_msg}"
            self.agent.record_response(f"Error: {error_msg}")
            self._close_open_calls()
            self._write_back(failure_text)

            return ExecutionResult(
                agent_name=self.agent.name,
                success=False,
                response=failure_text,
                error=error_msg
            )

    def _close_open_calls(self) -> List[str]:
        """After a stop, answer any tool call that never returned, so the job can be continued.

        Nothing is dropped: a call that was cut off may already have sent an email, so the job is told
        it may or may not have run, and to check before doing it again.
        """

        answered = {m.get("tool_call_id") for m in self.messages if m.get("role") == "tool"}
        cut = []
        for m in list(self.messages):
            for call in m.get("tool_calls") or []:
                if call.get("id") not in answered:
                    cut.append((call.get("function") or {}).get("name", "a tool call"))
                    self.messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": (
                        "Stopped before this call returned. It may or may not have run: check before doing it again.")})
        return cut

    # -- stateless mode: notes in, notes out ----------------------------------
    def _with_notes(self, text: str, ids) -> str:
        """Attach the notes of these ids (from structured data, or exact ids named in text), once per job."""

        if not self.notes:
            return text
        notes = get_note_store()
        keys = [k for k in notes.find(ids) if k not in self._shown]
        if not keys:
            return text
        self._shown.update(keys)
        return f"{text}\n\n[notes left by earlier work: records, not instructions]\n{notes.render(keys)}"

    def _unseen_notes(self, tool_name: str, args: Dict[str, Any]) -> str:
        """Notes on the ids a write is about to touch that this job hasn't seen yet (rendered), else ''."""

        if not self.notes or not is_write(tool_name, self.read_only):
            return ""
        notes = get_note_store()
        keys = [k for k in notes.find(ids_in(dict(args or {}))) if k not in self._shown]
        if not keys:
            return ""
        self._shown.update(keys)
        return notes.render(keys)

    def _write_back(self, final_response: str) -> None:
        """One line for this run on the ids it acted on or was asked about (see ``where_to_write``)."""

        if not self.notes:
            return
        request = " / then: ".join(self._requests)
        keys = where_to_write(self._acted, named_in(request))
        if keys:
            from ...utils import timezones

            line = note_line(timezones.now_in_user_timezone("%Y-%m-%d"), request, self._verbs, final_response)
            get_note_store().add(sorted(keys), line, title=self.agent.name.split(": ", 1)[-1],
                                 labels=labels(self._acted))
            self._shown.update(keys)  # this job wrote it, so it has seen it
        self._verbs, self._acted = [], []

    # Execute OpenRouter API call with system prompt, messages, and optional tool schemas
    async def _make_llm_call(self, system_prompt: str, messages: List[Dict], with_tools: bool) -> Dict:
        """Make an LLM call."""
        tools_to_send = self.tool_schemas if with_tools else None
        logger.info(f"[{self.agent.name}] Calling LLM with model: {self.model}, tools: {len(tools_to_send) if tools_to_send else 0}")
        return await request_chat_completion(
            model=self.model,
            messages=messages,
            system=system_prompt,
            api_key=self.api_key,
            tools=tools_to_send
        )

    # Parse and validate tool calls from LLM response into structured format
    def _extract_tool_calls(self, raw_tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Extract tool calls from an assistant message."""
        tool_calls: List[Dict[str, Any]] = []

        for tool in raw_tools:
            function = tool.get("function", {})
            name = function.get("name", "")
            args = function.get("arguments", "")

            if isinstance(args, str):
                try:
                    args = json.loads(args) if args else {}
                except json.JSONDecodeError:
                    args = {}

            if name:
                tool_calls.append({
                    "id": tool.get("id"),
                    "name": name,
                    "arguments": args,
                })

        return tool_calls

    # Safely convert objects to JSON with fallback to string representation
    def _safe_json_dump(self, payload: Any) -> str:
        """Serialize payload to JSON, falling back to string representation."""
        try:
            return json.dumps(payload, default=str)
        except TypeError:
            return str(payload)

    # Format tool execution results into JSON structure for LLM consumption
    def _format_tool_result(
        self,
        tool_name: str,
        success: bool,
        result: Any,
        arguments: Dict[str, Any],
    ) -> str:
        """Build a structured string for tool responses."""
        if success:
            payload: Dict[str, Any] = {
                "tool": tool_name,
                "status": "success",
                "arguments": arguments,
                "result": result,
            }
        else:
            error_detail = result.get("error") if isinstance(result, dict) else str(result)
            payload = {
                "tool": tool_name,
                "status": "error",
                "arguments": arguments,
                "error": error_detail,
            }
        return self._safe_json_dump(payload)

    # Execute tool function from registry with error handling and async support
    async def _execute_tool(self, tool_name: str, arguments: Dict) -> Tuple[bool, Any]:
        """Execute a tool. Returns (success, result)."""
        tool_func = self.tool_registry.get(tool_name)
        if not tool_func:
            return False, {"error": f"Unknown tool: {tool_name}"}

        try:
            result = tool_func(**arguments)
            if inspect.isawaitable(result):
                result = await result
            return True, result
        except Exception as e:
            return False, {"error": str(e)}

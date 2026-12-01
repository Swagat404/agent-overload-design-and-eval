"""Interaction agent helpers for prompt construction."""

from html import escape
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence

from ...config import get_settings
from ...services.execution import get_agent_roster

_prompt_path = Path(__file__).parent / "system_prompt.md"
SYSTEM_PROMPT = _prompt_path.read_text(encoding="utf-8").strip()

# Stateless mode changes upstream's prompt in one place only: the line telling the model to reuse an
# existing agent ("Don't worry if the agent name is unrelated...") becomes how disposable jobs work.
# Everything else is upstream, word for word. "ours" and the no-notes control differ in one bullet.
_REUSE_LINE = next(line for line in SYSTEM_PROMPT.splitlines() if "prefer to send messages to a relevant existing agent" in line)

_JOBS = """- Each call starts a fresh job: pass a short title as `agent_name`, and put what it needs from the conversation in the instructions. Jobs don't remember other jobs, so there is no existing agent to pick.
- To correct or add to one job's work, pass that job's id (e.g. "J-3f9a1c2e7b") as `agent_name`. A job in `<running_jobs>` reads your message before its next step; a job that already finished picks up its own conversation, so it knows exactly what it did.
- To do something when an email arrives ("when she replies, forward it", "when the dentist sends the time, add it"), have the job set an email watch on the sender or the thread (it has the tool, `watchEmail`). When that email arrives you're told, with the user's instruction, and you start a job to do it.
- The apps are the record, not this conversation: it may be summarized or out of date. When the user refers to something in them ("send that email to the contractor", "move my call with the bank") or asks what happened to it, start a job to look it up and act; don't answer from memory. If you know the job that did the work, continue it by its id.
- Tell the user something is done (sent, drafted, booked, moved) only when a job reported it. Until then, say it's underway, and only if you started the job."""

_LEGACY_WATCH = ("- To do something when an email arrives (\"when she replies, forward it\", \"when the dentist sends the time, "
                 "add it\"), have the agent set an email watch on the sender or the thread (it has the tool, `watchEmail`). "
                 "When that email arrives you're told, with the user's instruction, and you send it to an agent to do it.")

MEMORY_OURS = ("- Earlier work is kept on the things it touched (an email thread, a draft, an event, a person): each carries a note of what was asked and done, and any job that comes across that thing reads it, so the job finds the details of past work itself. "
               "Give the job the user's request in their words; don't fill in details of past work from memory, which may be summarized or wrong. "
               "Standing preferences and facts go in the user profile (`user_profile`) when the user states them; it is shown to you below and to every job.")
MEMORY_CONTROL = "- Earlier work isn't kept anywhere a job can see; tell it what it needs to know."


def build_system_prompt() -> str:
    """Return the system prompt for the interaction agent."""
    if get_settings().stateless:
        memory = MEMORY_OURS if get_settings().notes_enabled else MEMORY_CONTROL
        prompt = SYSTEM_PROMPT.replace(_REUSE_LINE, f"{_JOBS}\n{memory}")
        # no send_draft with jobs (see tools.get_tool_schemas): take out only what tells the coordinator to use it
        prompt = prompt.replace(next(ln for ln in prompt.splitlines() if ln.startswith("- `send_draft(")) + "\n", "")
        prompt = prompt.replace("- Immediately follow `send_draft` with `send_message_to_user` to ask how they'd like to proceed "
                                "(e.g., confirm sending or request edits). ", "- ")
        prompt = prompt.replace(" If you call `send_draft`, always follow it immediately with `send_message_to_user` to confirm next steps.", "")
        assert "send_draft" not in prompt, "upstream prompt changed: update the send_draft edits"
        return prompt + "\n- Only jobs write email. To show the user a draft, relay the draft the job reports, exactly."
    if get_settings().watches_on:  # the fair baseline: upstream's prompt plus the same watch instruction
        return SYSTEM_PROMPT.replace(_REUSE_LINE, f"{_REUSE_LINE}\n{_LEGACY_WATCH}")
    return SYSTEM_PROMPT


# Build structured message with conversation history, active agents, and current turn
def prepare_message_with_history(
    latest_text: str,
    transcript: str,
    message_type: str = "user",
    *,
    running: Optional[Mapping[str, str]] = None,
    events: Optional[Sequence[Dict[str, str]]] = None,
) -> List[Dict[str, str]]:
    """Compose a message that bundles history, running jobs, and the current turn.

    Stateless mode passes ``running`` and ``events`` (every {"kind", "text"} item
    handled in this turn); legacy mode renders the full roster and one message.
    """
    sections: List[str] = [_render_conversation_history(transcript)]
    if running is not None:
        sections.append(render_running(running))
    else:
        sections.append(f"<active_agents>\n{_render_active_agents(latest_text)}\n</active_agents>")
    # upstream never tells the coordinator the date; in a long history it guesses from old timestamps and
    # "tomorrow" lands on the wrong day. Placed after the history so the cached prefix doesn't change.
    from ...utils import timezones

    from ...services.execution.profile import get_profile_store, profile_on

    if running is not None and profile_on():
        sections.append(f"<user_profile>\n{get_profile_store().render() or 'None'}\n</user_profile>")
    sections.append(f"<current_time>{timezones.now_in_user_timezone('%A, %Y-%m-%d %H:%M')}</current_time>")
    if events:
        sections.extend(_render_current_turn(e["text"], e["kind"]) for e in events)
    else:
        sections.append(_render_current_turn(latest_text, message_type))
    return [{"role": "user", "content": "\n\n".join(sections)}]


def render_running(running: Mapping[str, str]) -> str:
    """Jobs working right now. Its size depends on what is happening, never on history."""

    rows = []
    for key, asked in running.items():
        job_id, _, title = key.partition(":")
        text = " ".join(asked.split())
        rows.append(f'<job id="{job_id}">\ntitle: {escape(title.strip(), quote=False)}\nasked: '
                    f'{escape(text[:200] + ("…" if len(text) > 200 else ""), quote=False)}\n</job>')
    return "<running_jobs>\n" + ("\n".join(rows) if rows else "None") + "\n</running_jobs>"


# Format conversation transcript into XML tags for LLM context
def _render_conversation_history(transcript: str) -> str:
    history = transcript.strip()
    if not history:
        history = "None"
    return f"<conversation_history>\n{history}\n</conversation_history>"


# Legacy: every agent name ever created
def _render_active_agents(query: str = "") -> str:
    roster = get_agent_roster()
    roster.load()
    agents = roster.get_agents()

    if not agents:
        return "None"

    k = get_settings().legacy_roster_top_k
    if k > 0 and query.strip() and len(agents) > k:  # the search baseline: only the k most similar agents
        from . import tools as ia_tools
        from ...services.execution.roster_search import top_k

        logs = ia_tools.get_execution_agent_logs()

        def describe(name: str) -> str:
            first = next((p for tag, _, p in logs.iter_entries(name) if tag == "agent_request"), "")
            return f"{name}: {first[:300]}"

        agents = top_k(query, agents, k, describe)

    rendered: List[str] = []
    for agent_name in agents:
        name = escape(agent_name or "agent", quote=True)
        rendered.append(f'<agent name="{name}" />')

    return "\n".join(rendered)


# Wrap the current message in appropriate XML tags based on sender type
def _render_current_turn(latest_text: str, message_type: str) -> str:
    tag = "new_agent_message" if message_type == "agent" else "new_user_message"
    body = latest_text.strip()
    return f"<{tag}>\n{body}\n</{tag}>"

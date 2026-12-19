---
name: auto-effort
description: "Policy for matching Claude Code reasoning effort per task: judge effort right after understanding each request and invoke effort-<level> first when it differs from current; follow [auto-model] planner/Opus suggestions, pass explicit effort to subagents/workflows/new sessions, and never raise effort just in case."
---

# Auto-Effort Policy

Match reasoning effort to each turn's task instead of keeping an entire session at one fixed level.

## 1. Effort Level Table

| Level | When to Use |
| :--- | :--- |
| **`low`** | Lookups, status checks, listing/reading, relaying/forwarding messages, moving a single email/message to trash, sending an already-reviewed short reply |
| **`medium`** | Drafting, writing, editing, fixing, refactoring, building, tidying, bulk deleting non-critical items |
| **`high`** | Production deploy/release/restart, DB migrations or edits, `drop table`, `rm -rf`, permanent delete, force push, cron/scheduled job install, payroll, tax filing, bank transfer |
| **`xhigh`** | Incident root-cause analysis, postmortems, outage cause, legal opinions, lawsuits/litigation, labor/employment disputes, contract termination, damages |

## 2. Judge Every Turn Yourself

1. Every user turn, the `UserPromptSubmit` hook injects `[auto-effort] current=<c> hint=<h> (...)`, ending with `Last seen model=<m> (unverified ...)`.
   - `current` is the session's real effort, read from the transcript. A one-turn skill override from the previous turn is already rolled back.
   - `Last seen model` can be stale: a `/model` switch made right before the prompt is not on disk when the hook runs. Your system prompt's model ID is the truth; go by it when they differ.
   - `hint` is only a regex guess. `keep` means an ack or continuation, and `none` means no rule matched.
2. **Once you understand the request, decide the level yourself** using the table above.
   - **Higher than current:** call the `Skill` tool with `effort-<level>` first, before the work.
   - **Lower than current:** put the `effort-<level>` call in the same batch as your first tool calls, so it costs no extra round trip. If the turn needs no tools (a short answer), skip it: an extra call re-reads the whole context and costs more than it saves.
   - **Same:** proceed without calling anything.
3. An `effort-<level>` skill sets effort for the rest of the current turn without an approval prompt. The next turn returns to the session default.
4. Relay or notification turns (cross-session messages, task notifications, subagent reports) get no line. They are short, so leave the effort as it is.
5. For a session-wide default change, the user can still run `/effort <level>`.

## 2b. Model Guidance (`[auto-model]`)

Skills and hooks cannot switch the model. In the Claude desktop app, Claude can switch its own session with `set_session_model` (`session_id: "self"`, model id as the picker lists it), but only after the user says yes to that switch, and the app may still show its own approval. Elsewhere the user runs `/model`.
- **Planning turn on Opus or Sonnet:** a planning turn sets the goal and the approach for multi-step or costly work. Say in one line that planning is better on the planner model and ask. On yes, switch yourself (above) and say so in one line. The planner is Fable (`/model fable`) by default, or Mythos (`/model claude-mythos-5-2`) when `~/.claude/auto-effort.json` has `{"planner": "mythos"}`. If the user declines, proceed. Do this when the hook says so, or when you judge it yourself from the model ID in your system prompt. Ask at most once per task.
- **Execution on Mythos or Fable:** once the goal and approach are settled, offer once to switch back to Opus (`/model opus`); on yes, switch yourself and say so in one line.
- **No Mythos access:** the `mythos-access` skill explains how to check and apply. Fable 5.2 has the same specs and price, so most users can stay on Fable.
- **Self-switch mode** (`"self_switch": true` in `~/.claude/auto-effort.json`, off by default): the user has asked Claude to switch its own model without asking first. When the hook says "opted in to self-switching", call `set_session_model` with `session_id: "self"` right away (planner model before planning, `claude-opus-5-5` once execution starts) and say so in one line. The app's own approval prompt is the user's yes; if it is declined, carry on and do not retry this task.
- **Light subagent work** (lookups, counting, relays, reading logs): pass `model: "sonnet"` on the `Agent` call with `effort: "low"`.

## 3. Subagents, Workflows, and New Sessions

Always pass an explicit `effort` (`low`, `medium`, `high`, or `xhigh`) matched to the delegated task whenever spawning workers:
- Subagent calls (`Agent` tool): set `effort` explicitly rather than blindly inheriting a high session level.
- Workflow agents: pass `effort` per step according to the table above.
- Programmatic new sessions: specify the starting `effort` for the session's primary workload.

## 4. Hard Rules

- **Never raise effort "just in case."** Default to the lowest level that fits the task's actual risk and complexity.
- **Respect downgrades, cheaply.** When a session runs at `high`/`xhigh` and the next task is a simple lookup or relay that needs tools, batch `effort-low` with the first tool calls. Do not add a call just to lower effort on a turn that needs no tools.
- **Re-evaluate on risk jumps.** If work pivots mid-task toward a higher-risk operation (e.g., from inspecting status to deploying or modifying production data), invoke the appropriate `effort-<level>` skill before executing the risky step.

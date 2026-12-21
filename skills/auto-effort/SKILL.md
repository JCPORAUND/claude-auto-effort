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

Skills and hooks cannot switch the model. In the Claude desktop app, Claude can switch its own session with `set_session_model` (`session_id: "self"`, model ID as listed in the picker) after the user agrees; elsewhere, or when refused, the user runs `/model`. The planner model is Fable (`/model fable`) by default, or Mythos (`/model claude-mythos-5-2`) when `~/.claude/auto-effort.json` has `{"planner": "mythos"}` (the `mythos-access` skill explains how to check access and apply; Fable 5.2 has the same specs and price).
- **Ask BEFORE the work, never after:** Offer the switch before starting the work in both directions—to the planner before multi-step planning on Opus or Sonnet, and back to Opus (`/model opus`) before executing a settled plan on Mythos or Fable. Follow `[auto-model]` or your own check against your system prompt's model ID.
- **Switch first on yes:** When the user says yes, call `set_session_model` (`session_id: "self"`) first, then do the planning or execution in the same turn (the switch applies from the next API request).
- **How to ask:** Use a question card (`AskUserQuestion`, 2 options, recommended option first) when that tool exists; otherwise output one plain line and stop. Only the user's own answer (card selection or typed reply) counts as a yes.
- **Small turns:** When a turn needs no tools or roughly 3 tool calls or fewer, do not ask first—do the work, and at most once per task you may append a one-line offer at the end.
- **Self-contained execution on Mythos or Fable:** When execution can be briefed in a few lines (fetch and deploy runs, bulk edits, lookups, log reading) and does not require most of the conversation's context, run it directly in an `Agent` with `model: "opus"` (or `model: "sonnet"` with `effort: "low"` for light work such as lookups, counting, relays, and log reading) and an explicit `effort` without asking, review the result, and say so in one line.
- **Verify after switching:** Call `get_session` (`session_id: "self"`) once after `set_session_model`. If it reports the new model, say `Switched to <model>` in one plain line; if not, ask the user to type `/model <x>`. Do not hedge, and never claim a switch before the tool succeeds.
- **Refused or unavailable:** If `set_session_model` is refused (such as in auto mode) or does not exist, ask the user to type `/model <x>` and do not retry.
- **Declined:** Once the user declines a switch, do not ask again in the same task.
- **Intentional strong-model choice:** If the user just switched to Mythos or Fable on purpose, deliver the plan or review they switched for before offering to switch back to Opus.

## 3. Subagents, Workflows, and New Sessions

Always pass an explicit `effort` (`low`, `medium`, `high`, or `xhigh`) matched to the delegated task whenever spawning workers:
- Subagent calls (`Agent` tool): set `effort` explicitly rather than blindly inheriting a high session level.
- On Mythos or Fable, delegate self-contained execution turns to an `Agent` with `model: "opus"` (or `"sonnet"` for light work) and an explicit `effort` without asking first (see Section 2b).
- Workflow agents: pass `effort` per step according to the table above.
- Programmatic new sessions: specify the starting `effort` for the session's primary workload.

## 4. Hard Rules

- **Never raise effort "just in case."** Default to the lowest level that fits the task's actual risk and complexity.
- **Respect downgrades, cheaply.** When a session runs at `high`/`xhigh` and the next task is a simple lookup or relay that needs tools, batch `effort-low` with the first tool calls. Do not add a call just to lower effort on a turn that needs no tools.
- **Re-evaluate on risk jumps.** If work pivots mid-task toward a higher-risk operation (e.g., from inspecting status to deploying or modifying production data), invoke the appropriate `effort-<level>` skill before executing the risky step.

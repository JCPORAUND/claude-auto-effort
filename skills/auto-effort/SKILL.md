---
name: auto-effort
description: "Policy for matching Claude Code reasoning effort per task: follow [auto-effort] hook nudges by invoking effort-<target> when target differs from current, pass explicit effort to subagents/workflows/new sessions, and never raise effort just in case."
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

## 2. Acting on Hook Signals

1. When the `UserPromptSubmit` hook injects `[auto-effort] target=<t> current=<c>`, and `target` differs from `current`, invoke the `effort-<target>` skill via the `Skill` tool **first**, before doing any other work on the turn.
2. Invoking an `effort-<target>` skill sets reasoning effort for the remainder of the current turn without an approval prompt; the next turn automatically returns to the session default.
3. If the task is already at the right level (`target == current`), skip invoking any effort skill and proceed immediately.
4. For a session-wide default change, the user can still run `/effort <level>`.

## 3. Subagents, Workflows, and New Sessions

Always pass an explicit `effort` (`low`, `medium`, `high`, or `xhigh`) matched to the delegated task whenever spawning workers:
- Subagent calls (`Agent` tool): set `effort` explicitly rather than blindly inheriting a high session level.
- Workflow agents: pass `effort` per step according to the table above.
- Programmatic new sessions: specify the starting `effort` for the session's primary workload.

## 4. Hard Rules

- **Never raise effort "just in case."** Default to the lowest level that fits the task's actual risk and complexity.
- **Respect downgrades.** When a session is running at `high`/`xhigh` and the next prompt is a simple lookup, relay, or one-email delete, invoke `effort-low` first.
- **Re-evaluate on risk jumps.** If work pivots mid-task toward a higher-risk operation (e.g., from inspecting status to deploying or modifying production data), invoke the appropriate `effort-<level>` skill before executing the risky step.

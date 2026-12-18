---
name: mythos-access
description: "Help a user who cannot use Claude Mythos (claude-mythos-5-2) check access, apply through Anthropic's Verification Portal, and keep the auto-effort planner on Fable meanwhile. Use when the [auto-model] hook mentions mythos-access, when /model rejects Mythos, or when the user asks how to get Mythos."
---

# Getting Mythos access

What Anthropic's pages say (checked 2026-12-18; re-read them, they change):

- Mythos 5.2 "is available only to organizations verified through Anthropic's verification programs, such as the Cyber Verification Program." "To request access, apply to the program that covers your use case." (https://platform.claude.com/docs/en/models/mythos-5-2/overview)
- "It has the same specifications and pricing as Claude Fable 5.2." So for planning quality, Fable 5.2 (`/model fable`) is the same model class without verification. Tell the user this first: most people do not need Mythos.
- The Cyber Verification Program is for verified security professionals. It is available on paid Claude plans (Pro, Max, Ultra, Team, Enterprise) and in Claude Console with billing, not on the Free plan. Apply in the Verification Portal: https://portal.anthropic.com/programs → choose the program → Apply. (https://support.claude.com/en/articles/14604842)
- Claude Code has no `mythos` alias for `/model`; use the full ID `claude-mythos-5-2`. If a model is unavailable, Claude Code says "Switched to <fallback> because <model> is not available". (https://code.claude.com/docs/en/model-config.md)

## Steps

1. **Check first.** Ask the user to run `/model claude-mythos-5-2`. If the next turn runs on it, they have access: write `{"planner": "mythos"}` to `~/.claude/auto-effort.json` and stop.
2. **Say what they gain.** Mythos and Fable 5.2 share specs and price. A verification program mainly changes which safeguards apply to its use case (for example security work). If they have no such use case, recommend staying on Fable.
3. **If they want to apply,** point them to the Verification Portal and the program that matches their work. Draft the application text from what they tell you (organization, use case, why) and show it. They submit it themselves: never submit forms, accept terms, or claim a use case they did not state.
4. **Meanwhile** keep `{"planner": "fable"}` (the default). `"off"` disables model suggestions.

## Rules
- Never switch the model for the user; only they can run `/model`.
- Do not invent forms, emails, or URLs beyond the ones above. If a page has changed, say what it says now.
- Plan on Fable or Mythos, then execute on Opus: once the goal and approach are settled, suggest switching back.

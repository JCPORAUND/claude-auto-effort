# claude-auto-effort

Automatic per-turn reasoning effort selection for Claude Code using a lightweight `UserPromptSubmit` hook and effort-pinned skills.

## What it does

- **Classifies each prompt** into `low`, `medium`, `high`, or `xhigh` using ordered Korean + English keyword rules (while stripping harness XML blocks, fenced code blocks, and quoted lines).
- **Triggers effort changes only when needed** by comparing the target level against the session's current effort (`effort.level` or `CLAUDE_EFFORT`) and deduplicating repeats within 5 prompts.
- **Switches effort per turn with zero approval prompts** via four tiny `effort-<level>` skills that set frontmatter `effort: <level>`.

## How it works

1. On every prompt, Claude Code runs `hooks/auto_effort.py` (`UserPromptSubmit`).
2. Hooks cannot change effort directly, so when `target != current`, the hook injects a single-line `additionalContext` nudge:
   ```text
   [auto-effort] target=high current=medium — invoke Skill "effort-high" before starting (deploy).
   ```
3. Claude invokes `Skill("effort-high")` first. Its frontmatter `effort: high` sets reasoning effort for the rest of that turn with no approval card, and the next turn automatically returns to the session default.

## Install

```bash
git clone <repo-url> claude-auto-effort
cd claude-auto-effort
./install.sh
```

By default, `install.sh` copies the skills to `~/.claude/skills/` and the hook to `~/.claude/hooks/auto-effort/`, then prints the `~/.claude/settings.json` snippet without editing your settings:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.claude/hooks/auto-effort/auto_effort.py"
          }
        ]
      }
    ]
  }
}
```

To merge the hook entry into `~/.claude/settings.json` automatically (keeping a `settings.json.bak` backup):

```bash
./install.sh --write-settings
```

## Uninstall

1. Remove the installed files:
   ```bash
   rm -rf ~/.claude/hooks/auto-effort \
     ~/.claude/skills/auto-effort \
     ~/.claude/skills/effort-low \
     ~/.claude/skills/effort-medium \
     ~/.claude/skills/effort-high \
     ~/.claude/skills/effort-xhigh
   ```
2. Remove the `auto_effort.py` entry under `hooks.UserPromptSubmit` in `~/.claude/settings.json`.

## Customize keyword lists

Edit the ordered rule tables in `hooks/auto_effort.py` (`XHIGH_RULES`, `LOW_OVERRIDE_*_RULES`, `HIGH_RULES`, `MEDIUM_RULES`, `LOW_RULES`), then verify with the unit tests:

```bash
python3 -m unittest discover -s tests
```

## Limits

- **Per-turn only:** Skill frontmatter `effort:` applies only to the current turn and resets to the session level on the next turn. For a session-wide change, use `/effort <level>`.
- **Rule-based matching:** Classification uses deterministic keyword/regex heuristics (stdlib only, zero latency), not an LLM call.

---

## 한국어

Claude Code가 작업 성격에 맞춰 턴 단위로 추론 강도(`effort`)를 자동 조절하도록 돕는 훅 + 스킬 모음입니다.

### 하는 일

- 한국어·영어 규칙으로 프롬프트를 `low` / `medium` / `high` / `xhigh`로 분류합니다(하네스 블록·코드 펜스·인용줄 제외).
- 현재 세션 수준(`effort.level` 또는 `CLAUDE_EFFORT`)과 다를 때만 안내하며, 같은 세션의 최근 5턴 내 동일 조합은 중복 출력하지 않습니다.
- `effort-<level>` 스킬의 frontmatter(`effort:`)를 통해 승인 팝업 없이 해당 턴의 추론 강도를 바꿉니다.

### 동작 방식

`UserPromptSubmit` 훅(`auto_effort.py`)이 `target ≠ current`를 감지해 한 줄 안내를 추가하면, Claude가 작업 전에 `effort-<target>` 스킬을 호출해 그 턴의 추론 강도를 맞춥니다. 다음 턴에는 원래 세션 수준으로 자동 복귀합니다.

### 설치

```bash
git clone <repo-url> claude-auto-effort
cd claude-auto-effort
./install.sh
```

기본 실행은 스킬(`~/.claude/skills/`)과 훅(`~/.claude/hooks/auto-effort/`)만 복사하고 `settings.json`은 건드리지 않습니다. 출력된 JSON 스니펫을 `~/.claude/settings.json`에 추가하거나, 백업(`.bak`)과 함께 자동 병합하려면 아래처럼 실행하세요.

```bash
./install.sh --write-settings
```

### 제거

`~/.claude/hooks/auto-effort`와 `~/.claude/skills/{auto-effort,effort-*}`를 삭제하고, `~/.claude/settings.json`의 `UserPromptSubmit` 항목에서 `auto_effort.py`를 빼면 됩니다.

### 키워드 수정 및 한계

- `hooks/auto_effort.py` 상단의 규칙 목록을 수정하고 `python3 -m unittest discover -s tests`로 확인합니다.
- 스킬 `effort:`는 **현재 턴에만** 적용됩니다. 세션 전체 기본값을 바꾸려면 `/effort <level>`을 사용하세요.

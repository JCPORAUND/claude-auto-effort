# claude-auto-effort

Automatic per-turn reasoning effort selection for Claude Code using a lightweight `UserPromptSubmit` hook and effort-pinned skills.

## What it does

- **Claude judges effort itself on every turn.** The hook adds one line to each prompt with the session's *real* current effort (read from the transcript) and a regex hint. Once Claude understands the request, it picks the level. To go higher it calls `effort-<level>` first. To go lower it batches that call with its first tool calls, and skips it on turns that need no tools, because an extra call re-reads the whole context.
- **Regex hints cover the common cases.** These include relays, single-email deletes, short sends, lookups and short questions (`low`); work verbs such as fix, make, post, review, upgrade, 고쳐, 만들어, 올려 and 검토 (`medium`); deploys, payroll, transfers, force pushes and planning or design (`high`); and incident root cause and legal or labor disputes (`xhigh`). Acks and continuations (`ok`, `done`, `로그인했어`, `이어서`) keep the current level.
- **Noise is ignored.** Pasted content, `!` shell commands, fenced code, quoted lines, HTML comments and past-tense reports (`배포했어`, `deployed`) don't count. Relay or notification turns (cross-session messages, task notifications, subagent reports) get no line: they are short, and an extra call would cost more than it saves.
- **Model guidance (`[auto-model]`).**
  - Asks before starting the work: suggests Fable (or Mythos, for verified organizations) before multi-step planning on Opus or Sonnet, and suggests returning to Opus before executing a settled plan on Mythos or Fable.
  - Self-contained execution on Mythos or Fable can run directly in an `Agent` subagent with `model: "opus"`, and light subagent work gets `model: "sonnet"`.
  - The hook never switches models itself. On yes, Claude switches first with `set_session_model` in the desktop app, confirms the active model with `get_session`, and then runs the work in the same turn; when that tool is unavailable or refused, the user runs `/model`.
- **No approval prompts.** Four tiny `effort-<level>` skills set frontmatter `effort: <level>` for the rest of the turn.

## How it works

1. On every prompt, Claude Code runs `hooks/auto_effort.py` (`UserPromptSubmit`). It reads the tail of `transcript_path` for the current effort and the last seen model. The previous turn is found by its `promptId`, so messages sent mid-turn do not cut it short, and a one-turn skill override from that turn is rolled back. A `/model` switch made right before the prompt is written to the transcript only after the hook runs, so the model is marked unverified and Claude trusts the model ID in its own system prompt.
2. It injects `additionalContext` like:
   ```text
   [auto-effort] current=medium hint=high (계획). Once you understand the request, judge the level yourself ... Last seen model=opus (unverified: trust the model ID in your system prompt).
   [auto-model] looks like a planning turn (계획). If your system prompt's model ID is not Mythos or Fable and this sets the goal and approach for multi-step work: ask BEFORE planning (question card) to switch to Fable (/model fable); on yes, switch with set_session_model (session_id self) first, then plan in the same turn ...
   ```
3. Claude calls `Skill("effort-high")` first if needed. The next turn returns to the session default. Model suggestions repeat at most once per 5 prompts.

### Planner model setting

`~/.claude/auto-effort.json` (or env `AUTO_EFFORT_PLANNER`):

```json
{"planner": "fable"}
```

`fable` (default), `mythos`, or `off`. Mythos 5.2 is available only to organizations verified through Anthropic's verification programs, and it has the same specifications and pricing as Fable 5.2, so Fable is the right planner for most users. The `mythos-access` skill helps check access and apply.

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

## Windows (native Claude Code)

```powershell
git clone https://github.com/JCPORAUND/claude-auto-effort
cd claude-auto-effort
powershell -ExecutionPolicy Bypass -File .\install.ps1 -WriteSettings
```

- Copies the skills to `%USERPROFILE%\.claude\skills` and the hook to `%USERPROFILE%\.claude\hooks\auto-effort`.
- Finds Python via the `py` launcher, then `python` / `python3` (the Microsoft Store stub is skipped) and writes its absolute path into the hook command.
- Runs a self-test (prints `Self-test: PASS`), backs up `settings.json` and merges the hook entry. An older `effort_nudge.py` hook entry is replaced.
- The hook reads stdin as UTF-8 bytes, so non-ASCII prompts (e.g. Korean) work on Windows consoles.
- Uninstall: `powershell -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall`
- Using Claude Code inside WSL? Run `./install.sh` inside WSL instead.

## Uninstall

`./install.sh --uninstall` removes the skills, the hook and its `settings.json` entry (a `settings.json.bak` is kept). Or by hand:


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
- **Hints are regex; the decision is Claude's.** The hint is stdlib-only and zero-latency. Claude makes the final call after reading the request, and the reasoning it spends before the skill call runs at the previous level.
- **Model switches need the user's yes.** Skills and hooks cannot change the model. Claude asks before starting the work; on yes, in the desktop app it calls `set_session_model` first, checks the result with `get_session`, and does the work in the same turn (or delegates self-contained execution on Mythos or Fable to an Opus subagent). In auto mode or where that tool does not exist, Claude asks the user to run `/model ...`.

---

## 한국어

Claude Code가 작업 성격에 맞춰 턴 단위로 추론 강도(`effort`)를 자동 조절하도록 돕는 훅 + 스킬 모음입니다.

### 하는 일

- **매 턴 Claude가 직접 판정합니다.** 훅은 대화 기록에서 읽은 *실제* 현재 수준과 정규식 힌트를 한 줄로 붙입니다. Claude는 요청을 이해한 뒤 수준을 정합니다. 올릴 때는 `effort-<level>`을 먼저 부릅니다. 내릴 때는 첫 도구 호출과 같이 부르고, 도구가 필요 없는 짧은 답이면 부르지 않습니다. 호출이 한 번 늘면 문맥 전체를 다시 읽어서 아끼는 것보다 더 들기 때문입니다.
- **힌트 규칙:**
  - `low`: 전달, 메일 1통 삭제, 짧은 「보내」, 조회, 짧은 질문
  - `medium`: 고쳐, 만들어, 올려, 검토, 업그레이드 같은 작업 동사
  - `high`: 배포, 급여, 이체, 강제 푸시, 계획·설계
  - `xhigh`: 장애 원인, 소송, 노무 분쟁
  - 「응」, 「done」, 「로그인했어」, 「이어서」는 지금 수준을 그대로 유지합니다.
- **분류에서 빼는 것:** 붙여넣은 글, `!` 셸 명령, 코드 펜스, 인용줄, 이미 끝난 일을 알리는 말(「배포했어」)은 분류에 쓰지 않습니다. 세션 간 메시지와 알림 턴에는 안내를 붙이지 않습니다.
- **모델 안내 (`[auto-model]`):**
  - 작업을 시작하기 전에 먼저 묻습니다. Opus나 Sonnet에서 다단계 계획을 세우기 전에는 Fable(검증받은 조직은 Mythos)을, Mythos나 Fable에서 정해진 계획을 실행하기 전에는 Opus 전환을 제안합니다.
  - Mythos나 Fable에서 짧게 지시할 수 있는 독립 실행 작업은 묻지 않고 `model: "opus"` 하위 에이전트(`Agent`)로 바로 실행하고, 가벼운 하위 작업은 `model: "sonnet"`으로 보냅니다.
  - 사용자가 동의하면 데스크톱 앱에서는 작업 전에 `set_session_model`로 먼저 전환하고 `get_session`으로 확인한 뒤 같은 턴에서 작업을 진행합니다. 자동 모드에서 거절되거나 도구가 없는 곳에서는 `/model` 명령을 안내합니다.
  - 프롬프트 직전에 한 `/model` 전환은 훅이 돈 뒤에야 기록되므로, 안내 줄의 모델은 「마지막으로 본 모델」로만 표시하고 Claude는 자기 시스템 프롬프트의 모델 ID를 따릅니다.

### 동작 방식

`UserPromptSubmit` 훅(`auto_effort.py`)이 매 턴 한두 줄을 덧붙이면, Claude가 판정한 뒤 필요하면 `effort-<level>` 스킬을 먼저 부릅니다. 다음 턴에는 원래 세션 수준으로 돌아갑니다. 계획용 모델은 `~/.claude/auto-effort.json`의 `{"planner": "fable" | "mythos" | "off"}`로 정하고, 기본값은 `fable`입니다. Mythos 5.2는 Anthropic 검증 프로그램을 통과한 조직만 쓸 수 있고 Fable 5.2와 사양·가격이 같습니다. 권한 확인과 신청은 `mythos-access` 스킬이 도와줍니다.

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

### Windows

```powershell
git clone https://github.com/JCPORAUND/claude-auto-effort
cd claude-auto-effort
powershell -ExecutionPolicy Bypass -File .\install.ps1 -WriteSettings
```

`%USERPROFILE%\.claude`에 스킬과 훅을 복사하고, `py` 런처나 `python`으로 파이썬 경로를 찾아 훅 명령에 넣습니다. 자체 시험(`Self-test: PASS`) 뒤 `settings.json`을 백업하고 훅을 합칩니다. 한글 프롬프트도 UTF-8로 읽습니다. 제거는 `-Uninstall`, WSL에서는 `./install.sh`를 쓰세요.

### 제거

`./install.sh --uninstall`(Windows는 `install.ps1 -Uninstall`)로 지우거나, 직접 지우려면:


`~/.claude/hooks/auto-effort`와 `~/.claude/skills/{auto-effort,effort-*}`를 삭제하고, `~/.claude/settings.json`의 `UserPromptSubmit` 항목에서 `auto_effort.py`를 빼면 됩니다.

### 키워드 수정 및 한계

- `hooks/auto_effort.py` 상단의 규칙 목록을 수정하고 `python3 -m unittest discover -s tests`로 확인합니다.
- 스킬 `effort:`는 **현재 턴에만** 적용됩니다. 세션 전체 기본값을 바꾸려면 `/effort <level>`을 사용하세요.

---

## About / 만든 곳

Built and used every day by [ORAUND Coffee Roastery](https://oraund.com), a specialty coffee roastery in Gwangju-si, Gyeonggi-do, Korea, to run its own AI operations with Claude Code. Verified facts about ORAUND: https://facts.oraund.com

경기도 광주시의 스페셜티 커피 로스터리 [오라운트](https://oraund.com)가 만들어, 로스터리 운영용 Claude Code에 매일 쓰고 있습니다. 오라운트 사실 정리: https://facts.oraund.com

#!/usr/bin/env python3
"""UserPromptSubmit hook for Claude Code that recommends per-turn effort skills."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Dict, Optional, Tuple

VALID_LEVELS: Tuple[str, ...] = ("low", "medium", "high", "xhigh")
DEDUPE_WINDOW_PROMPTS = 5
MAX_LINE_LEN = 160
SHORT_SEND_MAX_WORDS = 6

# Harness blocks, fenced code blocks, and quoted lines are stripped before matching
# so session/agent names or pasted code/quotes never trigger a level.
_HARNESS_TAG_RE = re.compile(
    r"<(system-reminder|task-notification|cross-session-message|agent-message)\b[^>]*>.*?</\1\s*>",
    re.DOTALL | re.IGNORECASE,
)
_FENCED_BACKTICK_RE = re.compile(r"```[\s\S]*?```")
_FENCED_TILDE_RE = re.compile(r"~~~[\s\S]*?~~~")
_QUOTED_LINE_RE = re.compile(r"(?m)^[ \t]*>.*$")

# Ordered classification rules: first match wins, most specific first.
# Order: xhigh -> low_override -> high -> medium -> low.

XHIGH_RULES: Tuple[Tuple[str, re.Pattern], ...] = (
    # English compound terms
    ("incident root cause", re.compile(r"\bincident\s+root\s+cause\b", re.IGNORECASE)),
    ("root cause", re.compile(r"\broot\s+cause\b", re.IGNORECASE)),
    ("postmortem", re.compile(r"\bpost-?mortem\b", re.IGNORECASE)),
    ("outage cause", re.compile(r"\boutage\s+cause\b", re.IGNORECASE)),
    ("legal opinion", re.compile(r"\blegal\s+opinion\b", re.IGNORECASE)),
    ("lawsuit", re.compile(r"\blawsuit\b", re.IGNORECASE)),
    ("litigation", re.compile(r"\blitigation\b", re.IGNORECASE)),
    ("labor law", re.compile(r"\blabou?r\s+law\b", re.IGNORECASE)),
    ("employment dispute", re.compile(r"\bemployment\s+dispute\b", re.IGNORECASE)),
    ("contract termination", re.compile(r"\bcontract\s+termination\b", re.IGNORECASE)),
    ("damages", re.compile(r"\bdamages\b", re.IGNORECASE)),
    # Korean compound / specific terms (never bare "법")
    ("장애 원인", re.compile(r"장애\s*원인")),
    ("근본 원인", re.compile(r"근본\s*원인")),
    ("법률 검토", re.compile(r"법률\s*검토")),
    ("법률 판단", re.compile(r"법률\s*판단")),
    ("소송", re.compile(r"소송")),
    ("노무", re.compile(r"노무")),
    ("부당해고", re.compile(r"부당\s*해고")),
    ("손해배상", re.compile(r"손해\s*배상")),
    ("계약 해지", re.compile(r"계약\s*해지")),
)

# Money amounts never count as a short "send it" (e.g. "send $500 to Sam").
_MONEY_RE = re.compile(r"\d|[$€£¥₩]|\b(?:money|payment|usd|krw|won|dollars?)\b|원|돈|송금", re.IGNORECASE)

# Guard against treating permanent deletes as single-item trash overrides.
_PERMANENT_DELETE_GUARD_RE = re.compile(r"\bpermanent(?:ly)?\b|영구", re.IGNORECASE)

LOW_OVERRIDE_RELAY_RULES: Tuple[Tuple[str, re.Pattern], ...] = (
    ("relay", re.compile(r"\brelay\b", re.IGNORECASE)),
    ("forward", re.compile(r"(?<!look\s)\bforward\b", re.IGNORECASE)),
    ("pass along", re.compile(r"\bpass\s+(?:(?:this|it|that)\s+)?along\b", re.IGNORECASE)),
    ("send this to", re.compile(r"\bsend\s+(?:this|it|that)\s+to\s+\S+", re.IGNORECASE)),
    ("전달", re.compile(r"전달")),
    ("전해", re.compile(r"전해")),
    ("넘겨", re.compile(r"넘겨")),
)

LOW_OVERRIDE_SINGLE_EMAIL_RULES: Tuple[Tuple[str, re.Pattern], ...] = (
    (
        "delete single email",
        re.compile(
            r"\b(?:delete|remove|trash)\s+(?:this|that|the|one|1)\s+(?:email|e-mail|mail|message)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "move single email to trash",
        re.compile(
            r"\bmove\s+(?:this|that|the|one|1)\s+(?:email|e-mail|mail|message)\s+to\s+trash\b",
            re.IGNORECASE,
        ),
    ),
    (
        "메일 1통 삭제",
        re.compile(
            r"(?:메일|이메일|메시지|쪽지)\s*(?:1\s*통|한\s*통|하나|1\s*건|한\s*건|1\s*개|한\s*개)(?:를|을|만)?\s*(?:휴지통(?:으로)?|삭제|지워)"
        ),
    ),
    (
        "이 메일 지워",
        re.compile(
            r"(?:이|그)\s*(?:메일|이메일|메시지|쪽지)(?:를|을|도|만)?\s*(?:휴지통(?:으로)?|삭제|지워)"
        ),
    ),
)

LOW_OVERRIDE_SHORT_SEND_RULES: Tuple[Tuple[str, re.Pattern], ...] = (
    ("go ahead and send", re.compile(r"\bgo\s+ahead\s+and\s+send\b", re.IGNORECASE)),
    ("send it", re.compile(r"\bsend\s+(?:it|that|this|now)\b", re.IGNORECASE)),
    ("send", re.compile(r"\bsend\b", re.IGNORECASE)),
    ("보내", re.compile(r"보내")),
)

HIGH_RULES: Tuple[Tuple[str, re.Pattern], ...] = (
    # English
    ("deploy", re.compile(r"\bdeploy(?:ing|ed|ment|s)?\b", re.IGNORECASE)),
    ("release", re.compile(r"\brelease\b", re.IGNORECASE)),
    ("restart production", re.compile(r"\brestart\s+(?:prod|production)\b|\b(?:prod|production)\s+restart\b", re.IGNORECASE)),
    ("migrate", re.compile(r"\bmigrat(?:e|ing|ion|ions)\b", re.IGNORECASE)),
    ("drop table", re.compile(r"\bdrop\s+table\b", re.IGNORECASE)),
    ("rm -rf", re.compile(r"\brm\s+-(?:[a-zA-Z]*r[a-zA-Z]*f|[a-zA-Z]*f[a-zA-Z]*r)\b")),
    ("permanent delete", re.compile(r"\bpermanent(?:ly)?\s+delete\b|\bhard\s+delete\b", re.IGNORECASE)),
    ("payroll", re.compile(r"\bpayroll\b", re.IGNORECASE)),
    ("tax filing", re.compile(r"\btax\s+fil(?:ing|e)\b", re.IGNORECASE)),
    ("bank transfer", re.compile(r"\bbank\s+transfer\b|\bwire\s+transfer\b", re.IGNORECASE)),
    (
        "scheduled job install",
        re.compile(
            r"\b(?:install|add|register|create|set\s*up|enable)\s+(?:a\s+)?(?:cron(?:\s+job)?|crontab|scheduled\s+job)\b"
            r"|\b(?:cron(?:\s+job)?|scheduled\s+job)\s+install\b"
            r"|\bcrontab\s+-[er]\b",
            re.IGNORECASE,
        ),
    ),
    (
        "force push",
        re.compile(
            r"\bforce[\s-]+push\b|\bgit\s+push\s+(?:[^\n]*?\s)?(?:-f|--force(?:-with-lease)?)\b",
            re.IGNORECASE,
        ),
    ),
    # Korean
    ("배포", re.compile(r"배포")),
    ("재시작", re.compile(r"재시작")),
    ("영구 삭제", re.compile(r"영구\s*삭제")),
    ("급여", re.compile(r"급여")),
    ("세금계산서", re.compile(r"세금\s*계산서")),
    ("이체", re.compile(r"이체")),
    ("예약 작업 등록", re.compile(r"예약\s*작업\s*등록")),
    ("DB 수정", re.compile(r"db\s*수정", re.IGNORECASE)),
)

MEDIUM_RULES: Tuple[Tuple[str, re.Pattern], ...] = (
    # Bulk delete
    (
        "bulk delete",
        re.compile(
            r"\bbulk\s+delete\b|\b(?:delete|remove)\s+(?:all|these|those|multiple|many|several|\d+)\b",
            re.IGNORECASE,
        ),
    ),
    ("전부 지워", re.compile(r"(?:전부|모두|일괄)\s*(?:지워|삭제)")),
    (
        "여러 개 삭제",
        re.compile(
            r"여러\s*개[^\n]{0,12}(?:지워|삭제)|(?:지워|삭제)[^\n]{0,12}여러\s*개"
            r"|(?:[2-9]|\d{2,})\s*(?:개|통|건)\s*(?:지워|삭제)"
        ),
    ),
    # Ordinary creation / editing / coding
    ("draft", re.compile(r"\bdraft\b", re.IGNORECASE)),
    ("write", re.compile(r"\bwrite\b", re.IGNORECASE)),
    ("edit", re.compile(r"\bedit\b", re.IGNORECASE)),
    ("fix", re.compile(r"\bfix\b", re.IGNORECASE)),
    ("refactor", re.compile(r"\brefactor\b", re.IGNORECASE)),
    ("build", re.compile(r"\bbuild\b", re.IGNORECASE)),
    ("코드 수정", re.compile(r"코드\s*수정")),
    ("초안", re.compile(r"초안")),
    ("작성", re.compile(r"작성")),
    ("정리", re.compile(r"정리")),
)

LOW_RULES: Tuple[Tuple[str, re.Pattern], ...] = (
    ("lookup", re.compile(r"\blook\s*up\b|\blookup\b", re.IGNORECASE)),
    ("status", re.compile(r"\bstatus\b", re.IGNORECASE)),
    ("list", re.compile(r"\blist\b", re.IGNORECASE)),
    ("show", re.compile(r"\bshow\b", re.IGNORECASE)),
    ("what is", re.compile(r"\bwhat(?:'s|\s+is)\b", re.IGNORECASE)),
    ("how much", re.compile(r"\bhow\s+much\b", re.IGNORECASE)),
    ("조회", re.compile(r"조회")),
    ("상태", re.compile(r"상태")),
    ("보여줘", re.compile(r"보여줘")),
    ("얼마", re.compile(r"얼마")),
    ("몇", re.compile(r"몇")),
    ("확인만", re.compile(r"확인만")),
    ("읽어", re.compile(r"읽어")),
)


def strip_noise(prompt: str) -> str:
    """Remove harness blocks, fenced code blocks, and quoted lines before classifying."""
    text = _HARNESS_TAG_RE.sub(" ", prompt)
    text = _FENCED_BACKTICK_RE.sub(" ", text)
    text = _FENCED_TILDE_RE.sub(" ", text)
    text = _QUOTED_LINE_RE.sub(" ", text)
    return text.strip()


def _first_match(
    text: str, rules: Tuple[Tuple[str, re.Pattern], ...]
) -> Optional[str]:
    for label, pattern in rules:
        if pattern.search(text):
            return label
    return None


def _has_other_task_words(text: str) -> bool:
    return (
        _first_match(text, HIGH_RULES) is not None
        or _first_match(text, MEDIUM_RULES) is not None
    )


def classify_prompt(prompt: str) -> Tuple[Optional[str], Optional[str]]:
    """Classify prompt into (target_level, matched_term) using ordered rules."""
    if not prompt or not prompt.strip():
        return None, None

    cleaned = strip_noise(prompt)
    if not cleaned:
        return None, None

    # 1. xhigh (compound terms only)
    matched = _first_match(cleaned, XHIGH_RULES)
    if matched:
        return "xhigh", matched

    # 2. low overrides (checked BEFORE high)
    matched = _first_match(cleaned, LOW_OVERRIDE_RELAY_RULES)
    if matched:
        return "low", matched

    if not _PERMANENT_DELETE_GUARD_RE.search(cleaned):
        matched = _first_match(cleaned, LOW_OVERRIDE_SINGLE_EMAIL_RULES)
        if matched:
            return "low", matched

    if (len(cleaned.split()) <= SHORT_SEND_MAX_WORDS and not _has_other_task_words(cleaned)
            and not _MONEY_RE.search(cleaned)):
        matched = _first_match(cleaned, LOW_OVERRIDE_SHORT_SEND_RULES)
        if matched:
            return "low", matched

    # 3. high
    matched = _first_match(cleaned, HIGH_RULES)
    if matched:
        return "high", matched

    # 4. medium
    matched = _first_match(cleaned, MEDIUM_RULES)
    if matched:
        return "medium", matched

    # 5. low
    matched = _first_match(cleaned, LOW_RULES)
    if matched:
        return "low", matched

    return None, None


def get_current_effort(payload: dict) -> Optional[str]:
    """Return current effort level from payload['effort']['level'] or CLAUDE_EFFORT env."""
    effort_obj = payload.get("effort")
    if isinstance(effort_obj, dict):
        raw_level = effort_obj.get("level")
        if isinstance(raw_level, str) and raw_level.strip():
            return raw_level.strip().lower()

    env_level = os.environ.get("CLAUDE_EFFORT", "").strip().lower()
    if env_level:
        return env_level
    return None


def format_nudge(target: str, current: Optional[str], matched: str) -> Optional[str]:
    """Build the one-line nudge (<= 160 chars), or None if output should be suppressed."""
    if target not in VALID_LEVELS:
        return None

    if current is None:
        if target not in ("high", "xhigh"):
            return None
        current_label = "unknown"
    else:
        if target == current:
            return None
        current_label = current

    prefix = (
        f'[auto-effort] target={target} current={current_label} '
        f'— invoke Skill "effort-{target}" before starting ('
    )
    suffix = ")."
    clean_matched = " ".join(matched.split())
    max_matched_len = MAX_LINE_LEN - len(prefix) - len(suffix)
    if max_matched_len < 1:
        return (prefix.rstrip("(").rstrip() + ".")[:MAX_LINE_LEN]
    if len(clean_matched) > max_matched_len:
        clean_matched = clean_matched[: max_matched_len - 1].rstrip() + "…"
    return f"{prefix}{clean_matched}{suffix}"


def _state_dir() -> Path:
    override = os.environ.get("AUTO_EFFORT_STATE_DIR", "").strip()
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / "claude_auto_effort"


def _check_and_update_dedupe(
    session_id: str,
    target: Optional[str],
    current: Optional[str],
    wants_emit: bool,
) -> bool:
    """Advance session prompt turn; suppress same (target, current) within 5 prompts."""
    if not session_id:
        return wants_emit
    try:
        sdir = _state_dir()
        sdir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(
            session_id.encode("utf-8", errors="ignore")
        ).hexdigest()[:20]
        spath = sdir / f"{digest}.json"

        turn = 0
        emitted: Dict[str, int] = {}
        if spath.is_file():
            raw = json.loads(spath.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                turn = int(raw.get("turn", 0))
                raw_emitted = raw.get("emitted")
                if isinstance(raw_emitted, dict):
                    for k, v in raw_emitted.items():
                        if isinstance(k, str) and isinstance(v, int):
                            emitted[k] = v

        turn += 1
        # Prune stale entries outside the dedupe window.
        emitted = {
            k: v
            for k, v in emitted.items()
            if (turn - v) <= DEDUPE_WINDOW_PROMPTS
        }

        should_emit = False
        if wants_emit and target:
            key = f"{target}:{current or 'unknown'}"
            last_turn = emitted.get(key)
            if last_turn is None or (turn - last_turn) > DEDUPE_WINDOW_PROMPTS:
                should_emit = True
                emitted[key] = turn

        spath.write_text(
            json.dumps({"turn": turn, "emitted": emitted}),
            encoding="utf-8",
        )
        return should_emit
    except Exception:
        # State file errors fail open.
        return wants_emit


def process_payload(payload: dict) -> Optional[str]:
    """Process parsed hook payload and return additionalContext line or None."""
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None

    session_id = payload.get("session_id")
    session_str = session_id.strip() if isinstance(session_id, str) else ""

    target, matched = classify_prompt(prompt)
    current = get_current_effort(payload)
    line = format_nudge(target, current, matched or "") if target else None
    should_emit = _check_and_update_dedupe(
        session_str, target, current, wants_emit=bool(line)
    )
    return line if (line and should_emit) else None


def main() -> int:
    try:
        raw_stdin = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        if not raw_stdin or not raw_stdin.strip():
            return 0
        payload = json.loads(raw_stdin)
        if not isinstance(payload, dict):
            return 0

        line = process_payload(payload)
        if line:
            out = {
                "hookSpecificOutput": {
                    "hookEventName": "UserPromptSubmit",
                    "additionalContext": line,
                }
            }
            sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
        return 0
    except Exception:
        return 0


if __name__ == "__main__":
    sys.exit(main())

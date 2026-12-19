#!/usr/bin/env python3
"""UserPromptSubmit hook for Claude Code: per-turn effort and model guidance (v2).

Every real user turn gets one short line with the session's real current effort and
model (read from the transcript) and a regex hint, and asks Claude to judge the effort
level itself once it understands the request. Planning turns get a one-line suggestion
to plan on the planner model (Fable by default, Mythos for verified organizations), and
execution turns on that model get a suggestion to switch back to Opus. The hook never
changes the model itself: only the user can.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

VALID_LEVELS: Tuple[str, ...] = ("low", "medium", "high", "xhigh")
LEVEL_RANK = {lvl: i for i, lvl in enumerate(VALID_LEVELS)}
DEDUPE_WINDOW_PROMPTS = 5
DEDUPE_WINDOWS = {"plan": 5, "execute": 20, "plan-self": 3, "execute-self": 3}
MAX_LINE_LEN = 480
SHORT_SEND_MAX_WORDS = 6
LONG_PROMPT_CHARS = 300
TRANSCRIPT_WINDOWS: Tuple[int, ...] = (262144, 2097152, 16777216)

PLANNER_CHOICES = ("mythos", "fable", "off")
PLANNER_MODEL_ALIAS = {"mythos": "claude-mythos-5-2", "fable": "fable"}
PLANNER_LABEL = {"mythos": "Mythos", "fable": "Fable"}

# ---------------------------------------------------------------------------
# Noise stripping
# ---------------------------------------------------------------------------

_HARNESS_TAGS = (
    "system-reminder",
    "task-notification",
    "cross-session-message",
    "agent-message",
    "side-sessions-event",
)
_HARNESS_TAG_RE = re.compile(
    r"<(" + "|".join(_HARNESS_TAGS) + r")\b[^>]*>.*?</\1\s*>",
    re.DOTALL | re.IGNORECASE,
)
_HARNESS_ANY_RE = re.compile(r"<(?:" + "|".join(_HARNESS_TAGS) + r")\b", re.IGNORECASE)
_PASTED_RE = re.compile(r"<pasted_content\b[^>]*>.*?</pasted_content\s*>", re.DOTALL | re.IGNORECASE)
_SHELL_RE = re.compile(r"<(bash-input|bash-stdout|bash-stderr)\b[^>]*>.*?</\1\s*>", re.DOTALL | re.IGNORECASE)
_SHELL_START_RE = re.compile(r"^\s*<bash-(?:input|stdout|stderr)\b", re.IGNORECASE)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCED_BACKTICK_RE = re.compile(r"```[\s\S]*?```")
_FENCED_TILDE_RE = re.compile(r"~~~[\s\S]*?~~~")
_QUOTED_LINE_RE = re.compile(r"(?m)^[ \t]*>.*$")


def strip_noise(prompt: str) -> str:
    """Remove harness blocks, pasted content, shell blocks, code, comments and quotes."""
    text = _HARNESS_TAG_RE.sub(" ", prompt)
    text = _PASTED_RE.sub(" ", text)
    text = _SHELL_RE.sub(" ", text)
    text = _HTML_COMMENT_RE.sub(" ", text)
    text = _FENCED_BACKTICK_RE.sub(" ", text)
    text = _FENCED_TILDE_RE.sub(" ", text)
    text = _QUOTED_LINE_RE.sub(" ", text)
    return text.strip()


def prompt_kind(prompt: str, cleaned: str) -> str:
    """'shell' for the user's own ! commands, 'harness' for relay/notification turns, else 'user'."""
    if _SHELL_START_RE.search(prompt):
        return "shell"
    if not cleaned and _HARNESS_ANY_RE.search(prompt):
        return "harness"
    return "user"


# ---------------------------------------------------------------------------
# Rules. Order: xhigh -> low overrides -> high -> medium -> low -> fallbacks.
# ---------------------------------------------------------------------------

Rules = Tuple[Tuple[str, "re.Pattern[str]"], ...]

XHIGH_RULES: Rules = (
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
    ("장애 원인", re.compile(r"장애\s*원인")),
    ("근본 원인", re.compile(r"근본\s*원인")),
    ("법률 검토", re.compile(r"법률\s*검토")),
    ("법률 판단", re.compile(r"법률\s*판단")),
    ("소송", re.compile(r"소송")),
    # 노무 only with an analysis word; a plain relay to the labor attorney is not xhigh.
    ("노무 검토", re.compile(r"노무[^\n]{0,15}(?:검토|판단|분석|의견|대응|분쟁)|(?:검토|판단|분석|대응|분쟁)[^\n]{0,15}노무")),
    ("부당해고", re.compile(r"부당\s*해고")),
    ("손해배상", re.compile(r"손해\s*배상")),
    ("계약 해지", re.compile(r"계약\s*해지")),
)

_MONEY_RE = re.compile(
    r"\d|[$€£¥₩]|\b(?:money|payment|usd|krw|won|dollars?)\b|원|돈|송금", re.IGNORECASE
)
_PERMANENT_DELETE_GUARD_RE = re.compile(r"\bpermanent(?:ly)?\b|영구", re.IGNORECASE)

# Work verbs: when present, a relay/send phrase does not make the turn low.
WORK_VERB_RE = re.compile(
    r"\b(?:review|upgrade|improve|make|build|fix|write|draft|edit|create|implement|"
    r"analy[sz]e|summari[sz]e|research|investigate|design(?!\s+team)|plan|refactor|compare|prepare|install|post|upload)\b"
    r"|검토|분석|정리|요약|만들|고쳐|고치|수정|개선|업그레이드|작성|조사|설계|기획|바꿔|비교|준비|설치",
    re.IGNORECASE,
)

LOW_OVERRIDE_RELAY_RULES: Rules = (
    ("relay", re.compile(r"\brelay\b", re.IGNORECASE)),
    ("forward", re.compile(r"(?<!look\s)\bforward\b", re.IGNORECASE)),
    ("pass along", re.compile(r"\bpass\s+(?:(?:this|it|that)\s+)?along\b", re.IGNORECASE)),
    ("send this to", re.compile(r"\bsend\s+(?:this|it|that)\s+to\s+\S+", re.IGNORECASE)),
    ("let X know", re.compile(r"\blet\s+\S+\s+know\b", re.IGNORECASE)),
    ("전달", re.compile(r"전달")),
    ("전해", re.compile(r"전해")),
    ("넘겨", re.compile(r"넘겨")),
    ("한테 보내", re.compile(r"(?:한테|에게|께)\s*(?:보내|알려)")),
)

LOW_OVERRIDE_SINGLE_EMAIL_RULES: Rules = (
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
        re.compile(r"(?:이|그)\s*(?:메일|이메일|메시지|쪽지)(?:를|을|도|만)?\s*(?:휴지통(?:으로)?|삭제|지워)"),
    ),
)

LOW_OVERRIDE_SHORT_SEND_RULES: Rules = (
    ("go ahead and send", re.compile(r"\bgo\s+ahead\s+and\s+send\b", re.IGNORECASE)),
    ("send it", re.compile(r"\bsend\s+(?:it|that|this|now)\b", re.IGNORECASE)),
    ("send", re.compile(r"\bsend\b", re.IGNORECASE)),
    ("보내", re.compile(r"보내")),
    ("지워", re.compile(r"^\s*(?:delete|지워|삭제)\s*[.!]?\s*$", re.IGNORECASE)),
)

# Past tense / already done: a report, not a request (e.g. "배포했어", "we deployed").
# These spans are removed before HIGH matching, so "어제 배포했어, 다시 배포해" is still high.
PAST_TENSE_RE = re.compile(
    r"(?:배포|재시작|이체|삭제|설치|등록)\s*(?:했어요|했어|했습니다|했음|됐어|됐습니다|완료)"
    r"|\b(?:i|we|it)\s+(?:already\s+|just\s+)?(?:deployed|restarted|released|migrated)\b"
    r"|\bit'?s\s+(?:deployed|live)\b",
    re.IGNORECASE,
)

PLANNING_RULES: Rules = (
    ("plan", re.compile(
        r"\b(?:plan|design|architect)\s+(?:the|this|a|an|out|how|our|for)\b"
        r"|\b(?:make|write|draft|create|build|need|want|come\s+up\s+with)\s+(?:a|an|the)\s+(?:\w+\s+)?(?:plan|roadmap|strategy|design|architecture)\b"
        r"|\bplanning\b|\blet'?s\s+plan\b|\bhow\s+should\s+we\b|\broadmap\b|\barchitecture\b",
        re.IGNORECASE)),
    ("계획", re.compile(r"계획\s*(?:을|를|부터|도)?\s*(?:세워|세우|짜|잡|만들|수립)|계획안|계획해")),
    ("설계", re.compile(r"설계\s*(?:해|하자|하고|부터|안\b|를\s*(?:해|짜|잡)|을\s*(?:해|짜|잡))|아키텍처|로드맵")),
    ("기획", re.compile(r"기획\s*(?:해|하자|하고|부터|안\b)")),
    ("전략", re.compile(r"전략\s*(?:을|를)?\s*(?:세워|세우|짜|수립|잡)")),
    ("구조", re.compile(r"구조\s*(?:를|을)?\s*(?:짜|잡|설계)")),
    ("어떻게 진행", re.compile(r"어떻게\s*(?:진행|접근)할지|진행\s*방법\s*(?:을|를)?\s*(?:정|잡)")),
)

HIGH_RULES: Rules = (
    ("deploy", re.compile(r"\bdeploy(?:ing|ment|s)?\b", re.IGNORECASE)),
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
        re.compile(r"\bforce[\s-]+push\b|\bgit\s+push\s+(?:[^\n]*?\s)?(?:-f|--force(?:-with-lease)?)\b", re.IGNORECASE),
    ),
    ("배포", re.compile(r"배포")),
    ("재시작", re.compile(r"재시작")),
    ("영구 삭제", re.compile(r"영구\s*삭제")),
    ("급여", re.compile(r"급여")),
    ("세금계산서", re.compile(r"세금\s*계산서")),
    ("이체", re.compile(r"이체")),
    ("예약 작업 등록", re.compile(r"예약\s*작업\s*등록")),
    ("DB 수정", re.compile(r"db\s*수정", re.IGNORECASE)),
)

MEDIUM_RULES: Rules = (
    (
        "bulk delete",
        re.compile(r"\bbulk\s+delete\b|\b(?:delete|remove)\s+(?:all|these|those|multiple|many|several|\d+)\b", re.IGNORECASE),
    ),
    ("전부 지워", re.compile(r"(?:전부|모두|일괄)\s*(?:지워|삭제)")),
    (
        "여러 개 삭제",
        re.compile(
            r"여러\s*개[^\n]{0,12}(?:지워|삭제)|(?:지워|삭제)[^\n]{0,12}여러\s*개"
            r"|(?:[2-9]|\d{2,})\s*(?:개|통|건)\s*(?:지워|삭제)"
        ),
    ),
    ("draft", re.compile(r"\bdraft\b", re.IGNORECASE)),
    ("write", re.compile(r"\bwrite\b", re.IGNORECASE)),
    ("edit", re.compile(r"\bedit\b", re.IGNORECASE)),
    ("fix", re.compile(r"\bfix\b", re.IGNORECASE)),
    ("refactor", re.compile(r"\brefactor\b", re.IGNORECASE)),
    ("build", re.compile(r"\bbuild\b", re.IGNORECASE)),
    ("review", re.compile(r"\breview\b", re.IGNORECASE)),
    ("upgrade/improve", re.compile(r"\bupgrade\b|\bimprove\b", re.IGNORECASE)),
    ("make/create", re.compile(r"\b(?:make|create|implement|add)\b", re.IGNORECASE)),
    ("post/upload", re.compile(r"\bpost\b|\bupload\b|\bpublish\b", re.IGNORECASE)),
    ("analyze/research", re.compile(r"\banaly[sz]e\b|\bresearch\b|\binvestigate\b|\bsummari[sz]e\b", re.IGNORECASE)),
    ("코드 수정", re.compile(r"코드\s*수정")),
    ("초안", re.compile(r"초안")),
    ("작성", re.compile(r"작성")),
    ("정리", re.compile(r"정리")),
    ("고쳐/수정", re.compile(r"고쳐|고치|수정")),
    ("만들어", re.compile(r"만들어|만들자|만들기")),
    ("바꿔", re.compile(r"바꿔|바꾸")),
    ("올려/게시", re.compile(r"올려|게시|업로드")),
    ("검토/분석", re.compile(r"검토|분석|조사|요약")),
    ("개선/업그레이드", re.compile(r"개선|업그레이드|추가해")),
    ("update/install/prepare", re.compile(r"\bupdate\b|\binstall\b|\bprepare\b|\bfill\s+(?:out|in)\b|\bcompare\b", re.IGNORECASE)),
    ("설치/준비/비교", re.compile(r"설치|준비|비교|옮겨|나눠|채워")),
)

LOW_RULES: Rules = (
    ("lookup", re.compile(r"\blook\s*up\b|\blookup\b", re.IGNORECASE)),
    ("status", re.compile(r"\bstatus\b", re.IGNORECASE)),
    ("list", re.compile(r"\blist\b", re.IGNORECASE)),
    ("show", re.compile(r"\bshow\b", re.IGNORECASE)),
    ("check", re.compile(r"\bcheck\b", re.IGNORECASE)),
    ("read", re.compile(r"\bread\b", re.IGNORECASE)),
    ("what is", re.compile(r"\bwhat(?:'s|\s+is)\b", re.IGNORECASE)),
    ("how much", re.compile(r"\bhow\s+much\b", re.IGNORECASE)),
    ("조회", re.compile(r"조회")),
    ("상태", re.compile(r"상태")),
    ("보여줘", re.compile(r"보여줘")),
    ("얼마", re.compile(r"얼마")),
    ("몇", re.compile(r"몇")),
    ("확인", re.compile(r"확인")),
    ("읽어", re.compile(r"읽어")),
    ("열어", re.compile(r"열어")),
)

# Acknowledgements and continuations: keep the previous level, no hint.
ACK_RE = re.compile(
    r"^\s*(?:ok(?:ay)?|yes|yep|y|no|nope|sure|go(?:\s+ahead)?|continue|resume|next|done|thanks?|thank\s+you|"
    r"응|어|네|넵|예|아니|ㅇㅇ|ㅇㅋ|좋아|그래|진행해?|계속(?:해)?|이어서[^\n]{0,30}|됐어|했어|"
    r"[가-힣]{1,6}했어(?:요)?|[가-힣]{1,6}켰어|됐습니다|완료|logged\s+in|"
    r"(?:logged\s+in|[가-힣]{1,6}했어)[.,]?\s*(?:go\s+ahead|다시\s*해|해\s*줘|진행해?))\s*[.!~]*\s*$",
    re.IGNORECASE,
)
SHORT_QUESTION_MAX_CHARS = 60


def _first_match(text: str, rules: Rules) -> Optional[str]:
    for label, pattern in rules:
        if pattern.search(text):
            return label
    return None


def is_planning(text: str) -> Optional[str]:
    return _first_match(text, PLANNING_RULES)


def classify(prompt: str) -> Tuple[Optional[str], Optional[str], bool]:
    """Return (level, matched_term, is_planning). level: None (no hint), 'keep' (ack), or a level."""
    if not prompt or not prompt.strip():
        return None, None, False
    cleaned = strip_noise(prompt)
    if not cleaned:
        return None, None, False

    if ACK_RE.match(cleaned):
        return "keep", "ack", False

    matched = _first_match(cleaned, XHIGH_RULES)
    if matched:
        return "xhigh", matched, False

    planning = is_planning(cleaned)
    has_work = bool(WORK_VERB_RE.search(cleaned)) or planning is not None
    pasted = bool(_PASTED_RE.search(prompt))
    no_past = PAST_TENSE_RE.sub(" ", cleaned)
    past = no_past != cleaned
    high = _first_match(no_past, HIGH_RULES)

    if not has_work and not pasted and high is None:
        matched = _first_match(cleaned, LOW_OVERRIDE_RELAY_RULES)
        if matched:
            return "low", matched, False

    if not _PERMANENT_DELETE_GUARD_RE.search(cleaned):
        matched = _first_match(cleaned, LOW_OVERRIDE_SINGLE_EMAIL_RULES)
        if matched:
            return "low", matched, False

    if (
        len(cleaned.split()) <= SHORT_SEND_MAX_WORDS
        and not has_work
        and not pasted
        and high is None
        and not _MONEY_RE.search(cleaned)
    ):
        matched = _first_match(cleaned, LOW_OVERRIDE_SHORT_SEND_RULES)
        if matched:
            return "low", matched, False

    if high:
        return "high", high, False
    if planning:
        return "high", planning, True

    matched = _first_match(cleaned, MEDIUM_RULES)
    if matched:
        return "medium", matched, False

    if past:
        return "low", "already done", False

    one_line = "\n" not in cleaned.strip()
    if one_line and cleaned.rstrip().endswith("?") and len(cleaned) <= SHORT_QUESTION_MAX_CHARS:
        return "low", "short question", False

    matched = _first_match(cleaned, LOW_RULES)
    if matched:
        return "low", matched, False

    if len(cleaned) > LONG_PROMPT_CHARS or cleaned.count("\n") >= 4:
        return "medium", "long request", False

    return None, None, False


def classify_prompt(prompt: str) -> Tuple[Optional[str], Optional[str]]:
    level, term, _ = classify(prompt)
    return level, term


# ---------------------------------------------------------------------------
# Session state: real current effort and model from the transcript tail.
# ---------------------------------------------------------------------------

_SET_MODEL_RE = re.compile(r"Set model to `?([A-Za-z0-9_.\-\[\]]+)`?")


def _read_tail(path: Path, nbytes: int) -> Tuple[str, bool]:
    """Return (text, whole_file) for the last `nbytes` of the file, cut at a line start."""
    size = path.stat().st_size
    with path.open("rb") as fh:
        whole = size <= nbytes
        if not whole:
            fh.seek(size - nbytes)
            fh.readline()
        return fh.read().decode("utf-8", errors="replace"), whole


def _main_entries(data: str) -> List[dict]:
    out: List[dict] = []
    for line in data.splitlines():
        if '"assistant"' not in line and '"user"' not in line:
            continue
        try:
            entry = json.loads(line)
        except Exception:
            continue
        if isinstance(entry, dict) and not entry.get("isSidechain") and entry.get("type") in ("user", "assistant"):
            out.append(entry)
    return out


def _assistant_model(entry: dict) -> Optional[str]:
    msg = entry.get("message")
    raw = msg.get("model") if isinstance(msg, dict) else None
    if not isinstance(raw, str) or not raw.strip() or raw.startswith("<"):
        return None  # "<synthetic>" and other placeholders
    return raw.strip()


def _group_turns(entries: List[dict]) -> List[List[dict]]:
    """Split main-thread entries into turns.

    A turn starts at a user entry whose promptId differs from the current turn's. Entries
    written during a turn (tool results, skill bodies, compaction summaries, messages the
    user sent mid-turn) carry the turn's promptId, so they stay in it. Without promptId
    (older versions), a plain typed prompt starts a turn unless the last assistant entry
    stopped for tool use, i.e. the turn was still running when it was written.
    """
    turns: List[List[dict]] = []
    cur: Optional[List[dict]] = None
    cur_pid: Optional[str] = None
    last_stop: Optional[str] = None
    for entry in entries:
        if entry.get("type") == "user":
            pid = entry.get("promptId") if isinstance(entry.get("promptId"), str) else None
            msg = entry.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            plain = (isinstance(content, str) and not entry.get("isMeta")
                     and not content.lstrip().startswith("<"))
            if cur is None:
                new = True
            elif pid is not None and cur_pid is not None:
                new = pid != cur_pid
            else:
                new = plain and last_stop != "tool_use"
            if new:
                cur = []
                turns.append(cur)
                cur_pid = pid
            elif cur_pid is None:
                cur_pid = pid  # a window that starts mid-turn adopts that turn's promptId
        else:
            if _assistant_model(entry) is None:
                continue
            msg = entry.get("message")
            last_stop = msg.get("stop_reason") if isinstance(msg, dict) else None
            if cur is None:
                cur = []
                turns.append(cur)
        cur.append(entry)
    return turns


def _skill_level(entry: dict) -> Optional[str]:
    skill = entry.get("invokedSkill")
    name = skill.get("name") if isinstance(skill, dict) else skill
    if isinstance(name, str) and name.startswith("effort-"):
        return name[len("effort-"):].strip().lower() or None
    return None


def _is_interrupt(entry: dict) -> bool:
    msg = entry.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, str):
        return content.lstrip().startswith("[Request interrupted by user")
    if isinstance(content, list):
        return any(isinstance(b, dict) and isinstance(b.get("text"), str)
                   and b["text"].lstrip().startswith("[Request interrupted by user") for b in content)
    return False


def _turn_effort(turn: List[dict]) -> Optional[str]:
    """Session effort implied by one turn.

    An effort-<level> skill only lasts one turn: once the turn has ended, the effort
    recorded before the first such skill is the session effort. While the turn is still
    running (last assistant entry stopped for tool use), the live effort is used, and a
    skill loaded after that entry already applies.
    """
    latest: Optional[str] = None
    before_skill: Optional[str] = None
    skill_seen = False
    pending_skill: Optional[str] = None
    last_stop: Optional[str] = None
    for entry in turn:
        if entry.get("type") == "assistant":
            raw = entry.get("effort") or entry.get("perTurnEffort")
            if isinstance(raw, str) and raw.strip():
                latest = raw.strip().lower()
                if not skill_seen:
                    before_skill = latest
            msg = entry.get("message")
            last_stop = msg.get("stop_reason") if isinstance(msg, dict) else None
            pending_skill = None
        else:
            level = _skill_level(entry)
            if level:
                skill_seen = True
                pending_skill = level
            elif _is_interrupt(entry):
                last_stop = "interrupted"  # Esc during a tool call: the turn has ended
    if last_stop == "tool_use":
        return pending_skill or latest
    return before_skill if skill_seen else latest


def read_transcript_state(path: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Return (session effort, last seen model id) from the tail of the main-thread transcript.

    Effort comes from the last turn that has an assistant reply (see _turn_effort). The
    read window grows until it holds that turn's first entry, since one long turn can be
    megabytes. The model is the last one seen on disk: an assistant reply or a later
    `/model` switch. A `/model` run right before the current prompt is written to disk
    together with the prompt, after this hook reads the file, so the model can be stale.
    """
    if not path:
        return None, None
    try:
        p = Path(path).expanduser()
    except Exception:
        return None, None
    effort: Optional[str] = None
    model: Optional[str] = None
    for nbytes in TRANSCRIPT_WINDOWS:
        try:
            data, whole = _read_tail(p, nbytes)
        except Exception:
            return None, None
        entries = _main_entries(data)
        model = None
        for entry in entries:
            if entry.get("type") == "assistant":
                model = _assistant_model(entry) or model
            else:
                msg = entry.get("message")
                content = msg.get("content") if isinstance(msg, dict) else None
                if isinstance(content, str) and "local-command-stdout" in content:
                    found = _SET_MODEL_RE.search(content)
                    if found:
                        model = found.group(1)
        turns = _group_turns(entries)
        last = max((i for i, t in enumerate(turns) if any(e.get("type") == "assistant" for e in t)), default=None)
        # The window must hold the turn's first entry: a turn before it, or the file start.
        complete = whole or (last is not None and last > 0)
        effort = None
        if complete and last is not None:
            effort = _turn_effort(turns[last])
            # A turn that loaded an effort skill before any reply (e.g. typed /effort-high)
            # records no pre-skill effort: fall back to the turn before it.
            for prev in range(last - 1, -1 if whole else 0, -1):  # turn 0 may be cut off
                if effort is not None:
                    break
                if any(e.get("type") == "assistant" for e in turns[prev]):
                    effort = _turn_effort(turns[prev])
        if complete:
            break
    return effort, model


def get_current_effort(payload: dict) -> Optional[str]:
    """Payload effort, then CLAUDE_EFFORT, then the transcript."""
    effort_obj = payload.get("effort")
    if isinstance(effort_obj, dict):
        raw_level = effort_obj.get("level")
        if isinstance(raw_level, str) and raw_level.strip():
            return raw_level.strip().lower()
    env_level = os.environ.get("CLAUDE_EFFORT", "").strip().lower()
    if env_level:
        return env_level
    return None


def model_family(model: Optional[str]) -> Optional[str]:
    if not model:
        return None
    low = model.lower()
    for fam in ("mythos", "fable", "opus", "sonnet", "haiku"):
        if fam in low:
            return fam
    return None


def planner_setting() -> str:
    """'fable' (default), 'mythos' for accounts with Mythos access, or 'off'."""
    raw = os.environ.get("AUTO_EFFORT_PLANNER", "").strip().lower()
    if not raw:
        cfg = Path(os.environ.get("AUTO_EFFORT_CONFIG", "~/.claude/auto-effort.json")).expanduser()
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("planner"), str):
                raw = data["planner"].strip().lower()
        except Exception:
            raw = ""
    return raw if raw in PLANNER_CHOICES else "fable"


# ---------------------------------------------------------------------------
# Output lines
# ---------------------------------------------------------------------------

def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_LINE_LEN else text[: MAX_LINE_LEN - 1].rstrip() + "…"


def effort_line(level: Optional[str], term: Optional[str], current: Optional[str], family: Optional[str]) -> str:
    cur = current or "unknown"
    if level == "keep":
        hint = f"hint=keep ({term})"
    elif level in VALID_LEVELS:
        hint = f"hint={level} ({term})"
    else:
        hint = "hint=none"
    line = (
        f"[auto-effort] current={cur} {hint}. Once you understand the request, judge the level yourself "
        f"(the hint is regex only). Higher than current: call Skill \"effort-<level>\" first. Lower: batch that "
        f"call with your first tool calls, and skip it if the turn needs no tools. Same: proceed."
    )
    if family:
        # A /model run just before this prompt is not on disk yet, so this can be stale.
        line += f" Last seen model={family} (unverified: trust the model ID in your system prompt)."
    if level == "low":
        line += ' Light subagent work: model "sonnet".'
    return _clip(line)


def self_switch_setting() -> bool:
    """True when the user has opted in to Claude switching its own model (config "self_switch": true)."""
    raw = os.environ.get("AUTO_EFFORT_SELF_SWITCH", "").strip().lower()
    if raw:
        return raw in ("1", "true", "yes", "on")
    cfg = Path(os.environ.get("AUTO_EFFORT_CONFIG", "~/.claude/auto-effort.json")).expanduser()
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
        return isinstance(data, dict) and data.get("self_switch") is True
    except Exception:
        return False


def model_line(planning: Optional[str], level: Optional[str], family: Optional[str], planner: str,
               self_switch: bool = False) -> Tuple[Optional[str], Optional[str]]:
    """Return (dedupe key, line) for a model suggestion, or (None, None)."""
    if planner == "off" or family is None:
        return None, None
    strong = family in ("mythos", "fable")
    if self_switch:
        if planning and not strong:
            return "plan-self", _clip(
                f"[auto-model] looks like a planning turn ({planning}). The user opted in to self-switching: if your "
                f"model ID is not Mythos or Fable and this sets the goal and approach for multi-step work, switch now "
                f"with set_session_model (session_id self, model {PLANNER_MODEL_ALIAS[planner]}) before planning and say "
                f"so in one line; the app's approval prompt is the user's yes. No such tool: suggest /model."
            )
        if strong and not planning and level in ("low", "medium", "keep", None):
            return "execute-self", _clip(
                f"[auto-model] not a planning turn. The user opted in to self-switching: if your model ID is Mythos or "
                f"Fable and the goal and approach are settled, switch now with set_session_model (session_id self, "
                f"model claude-opus-5-5) and say so in one line; the switch applies from your next request. No such tool: suggest /model opus."
            )
        return None, None
    if planning and not strong:
        extra = ' No Mythos access? Skill "mythos-access".' if planner == "fable" else ""
        return "plan", _clip(
            f"[auto-model] looks like a planning turn ({planning}). If your model ID is not "
            f"Mythos or Fable and this sets the goal and approach for multi-step work, tell the user "
            f"in one line that planning is better on "
            f"{PLANNER_LABEL[planner]} (/model {PLANNER_MODEL_ALIAS[planner]}) and ask; on yes, switch yourself with set_session_model (session_id self) if available, else they run /model; if declined, proceed.{extra}"
        )
    if strong and not planning and level in ("low", "medium", "keep"):
        return "execute", _clip(
            f"[auto-model] not a planning turn. If your system prompt's model ID is Mythos or Fable and the goal "
            f"and approach are settled, offer once to switch back to Opus (/model opus) to save cost; on yes, switch yourself "
            f"with set_session_model (session_id self) if you have it."
        )
    return None, None


# ---------------------------------------------------------------------------
# Dedupe state (model suggestions only)
# ---------------------------------------------------------------------------

def _state_dir() -> Path:
    override = os.environ.get("AUTO_EFFORT_STATE_DIR", "").strip()
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / "claude_auto_effort"


def _dedupe(session_id: str, key: Optional[str]) -> bool:
    """Advance the session turn counter; True if `key` may be emitted now."""
    if not session_id:
        return key is not None
    try:
        sdir = _state_dir()
        sdir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(session_id.encode("utf-8", errors="ignore")).hexdigest()[:20]
        spath = sdir / f"{digest}.json"
        turn = 0
        emitted: Dict[str, int] = {}
        if spath.is_file():
            raw = json.loads(spath.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                turn = int(raw.get("turn", 0))
                raw_emitted = raw.get("emitted")
                if isinstance(raw_emitted, dict):
                    emitted = {k: v for k, v in raw_emitted.items() if isinstance(k, str) and isinstance(v, int)}
        turn += 1
        emitted = {k: v for k, v in emitted.items() if (turn - v) <= DEDUPE_WINDOWS.get(k, DEDUPE_WINDOW_PROMPTS)}
        ok = False
        if key is not None and key not in emitted:
            ok = True
            emitted[key] = turn
        spath.write_text(json.dumps({"turn": turn, "emitted": emitted}), encoding="utf-8")
        return ok
    except Exception:
        return key is not None


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def process_payload(payload: dict) -> Optional[str]:
    """Return the additionalContext text for this prompt, or None."""
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    session_id = payload.get("session_id")
    session_str = session_id.strip() if isinstance(session_id, str) else ""

    cleaned = strip_noise(prompt)
    if prompt_kind(prompt, cleaned) != "user":
        # The user's own ! shell commands and relay/notification turns: stay silent.
        # Relay turns are short, so an extra effort call would cost more than it saves.
        return None

    transcript = payload.get("transcript_path")
    t_effort, t_model = read_transcript_state(transcript if isinstance(transcript, str) else None)
    current = get_current_effort(payload) or t_effort
    family = model_family(t_model)

    level, term, planning = classify(prompt)
    lines: List[str] = [effort_line(level, term, current, family)]
    key, mline = model_line(term if planning else None, level, family, planner_setting(), self_switch_setting())
    if _dedupe(session_str, key) and mline:
        lines.append(mline)
    return "\n".join(lines)


def main() -> int:
    try:
        raw_stdin = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        if not raw_stdin or not raw_stdin.strip():
            return 0
        payload = json.loads(raw_stdin)
        if not isinstance(payload, dict):
            return 0
        text = process_payload(payload)
        if text:
            out = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}
            sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
        return 0
    except Exception:
        return 0


if __name__ == "__main__":
    sys.exit(main())

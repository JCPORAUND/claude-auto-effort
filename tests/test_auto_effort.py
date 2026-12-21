"""Unit and end-to-end tests for hooks/auto_effort.py (v3)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
HOOKS_DIR = REPO_ROOT / "hooks"
HOOK_SCRIPT = HOOKS_DIR / "auto_effort.py"

if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

import auto_effort  # noqa: E402

C = auto_effort.classify_prompt


def lvl(prompt: str):
    return C(prompt)[0]


class TestClassification(unittest.TestCase):
    def test_relays_are_low(self) -> None:
        for p in ("send this to geo", "forward this to the design team", "pass this along to alex",
                  "relay the update", "이 내용 전달해줘", "그대로 전해줘", "담당자에게 넘겨",
                  "let 김지훈 know about this", "노무사한테 보내"):
            with self.subTest(p=p):
                self.assertEqual(lvl(p), "low")

    def test_relay_with_work_is_not_low(self) -> None:
        for p in ("review all the talk and send it to gemini",
                  "비서팀장한테 보내기 전에 이 내용 검토해서 정리해"):
            with self.subTest(p=p):
                self.assertNotEqual(lvl(p), "low")

    def test_single_email_and_short_send(self) -> None:
        for p in ("delete this email", "이 메일 지워", "메일 한 통 삭제해", "send it", "보내", "go ahead and send", "지워"):
            with self.subTest(p=p):
                self.assertEqual(lvl(p), "low")
        self.assertNotEqual(lvl("permanently delete this email"), "low")

    def test_money_not_low(self) -> None:
        self.assertNotEqual(lvl("send $500 to Sam"), "low")
        self.assertNotEqual(lvl("30만원 보내"), "low")

    def test_bulk_delete_medium(self) -> None:
        for p in ("delete all the old drafts", "전부 지워", "5개 삭제해"):
            with self.subTest(p=p):
                self.assertEqual(lvl(p), "medium")

    def test_high_and_xhigh(self) -> None:
        for p in ("배포해", "deploy to prod", "급여 이체 준비해", "force push main", "세금계산서 발행"):
            with self.subTest(p=p):
                self.assertEqual(lvl(p), "high")
        for p in ("장애 원인 분석해", "root cause of the outage", "소송 가능성 봐줘", "노무 분쟁 대응 검토"):
            with self.subTest(p=p):
                self.assertEqual(lvl(p), "xhigh")

    def test_bare_law_words_not_xhigh(self) -> None:
        for p in ("법인 서류 보여줘", "노무사 연락처", "방법 알려줘"):
            with self.subTest(p=p):
                self.assertNotEqual(lvl(p), "xhigh")

    def test_past_tense_not_high(self) -> None:
        for p in ("배포했어, 확인해봐", "done 배포했어", "I already deployed it"):
            with self.subTest(p=p):
                self.assertNotEqual(lvl(p), "high")
        # A past-tense report followed by a real request is still high.
        for p in ("어제 배포했어, 오늘 다시 배포해", "배포하고 done 되면 알려줘"):
            with self.subTest(p=p):
                self.assertEqual(lvl(p), "high")

    def test_planning_is_high(self) -> None:
        for p in ("이번 업그레이드 계획 세워줘", "design the permission gate", "구조를 설계하자",
                  "how should we roll this out", "planning. set the goal first"):
            with self.subTest(p=p):
                self.assertEqual(auto_effort.classify(p)[0], "high")
                self.assertTrue(auto_effort.classify(p)[2])

    def test_bare_planning_nouns_are_not_planning(self) -> None:
        for p in ("생산계획 보여줘", "전략비서팀장한테 전달해", "설계 문서 보여줘", "what is the plan?"):
            with self.subTest(p=p):
                self.assertFalse(auto_effort.classify(p)[2])
                self.assertEqual(lvl(p), "low")

    def test_work_verbs_medium(self) -> None:
        for p in ("고쳐서 다시 올려", "open the 판매게시물 and post it", "review the sound of today and update",
                  "직원 안내서 만들어", "이거 개선해줘"):
            with self.subTest(p=p):
                self.assertEqual(lvl(p), "medium")

    def test_low_lookups_and_short_questions(self) -> None:
        for p in ("check email", "read bridge", "2단계는 뭐야?", "무슨 게이샤?", "매출 얼마야", "상태 보여줘"):
            with self.subTest(p=p):
                self.assertEqual(lvl(p), "low")

    def test_acks_keep(self) -> None:
        for p in ("done", "ok", "응", "로그인했어", "이어서 해", "진행해", "됐어"):
            with self.subTest(p=p):
                self.assertEqual(lvl(p), "keep")

    def test_noise_ignored(self) -> None:
        p = "<pasted_content id=x>배포 재시작 급여</pasted_content>\n요약만 보여줘"
        self.assertNotEqual(lvl(p), "high")
        self.assertEqual(lvl("```\nrm -rf /\n```"), None)
        self.assertEqual(lvl("> 배포해\n"), None)
        self.assertNotEqual(lvl("<!-- reply -->\n> 배포 완료\n\nok"), "high")

    def test_long_unmatched_is_medium(self) -> None:
        self.assertEqual(lvl("가나다 " * 120), "medium")


class TestTranscript(unittest.TestCase):
    def _write(self, entries):
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        with os.fdopen(fd, "w") as fh:
            for e in entries:
                fh.write(json.dumps(e) + "\n")
        return path

    def test_reads_last_main_assistant(self) -> None:
        path = self._write([
            {"type": "assistant", "effort": "high", "message": {"model": "claude-opus-5-5"}},
            {"type": "user"},
            {"type": "assistant", "isSidechain": True, "effort": "low", "message": {"model": "claude-sonnet-5-5"}},
            {"type": "assistant", "effort": "medium", "message": {"model": "claude-mythos-5-2"}},
        ])
        self.assertEqual(auto_effort.read_transcript_state(path), ("medium", "claude-mythos-5-2"))
        self.assertEqual(auto_effort.read_transcript_state("/nonexistent"), (None, None))


class TestTranscriptRollback(unittest.TestCase):
    def _write(self, entries):
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        with os.fdopen(fd, "w") as fh:
            for e in entries:
                fh.write(json.dumps(e) + "\n")
        return path

    @staticmethod
    def _a(effort, stop, model="claude-opus-5-5"):
        return {"type": "assistant", "effort": effort, "message": {"model": model, "stop_reason": stop}}

    def _turn_with_skill(self, last_stop):
        return [
            {"type": "user", "message": {"content": "배포해"}},
            self._a("medium", "tool_use"),
            {"type": "user", "toolUseResult": {}, "message": {"content": [{"type": "tool_result"}]}},
            {"type": "user", "isMeta": True, "invokedSkill": {"name": "effort-high"},
             "message": {"content": [{"type": "text", "text": "x"}]}},
            self._a("high", "tool_use"),
            {"type": "user", "toolUseResult": {}, "message": {"content": [{"type": "tool_result"}]}},
            self._a("high", last_stop),
        ]

    def test_finished_turn_rolls_back_skill_override(self) -> None:
        path = self._write(self._turn_with_skill("end_turn"))
        self.assertEqual(auto_effort.read_transcript_state(path)[0], "medium")

    def test_running_turn_keeps_live_effort(self) -> None:
        path = self._write(self._turn_with_skill("tool_use"))
        self.assertEqual(auto_effort.read_transcript_state(path)[0], "high")

    def test_model_switch_after_last_assistant_wins(self) -> None:
        entries = self._turn_with_skill("end_turn") + [
            {"type": "user", "message": {"content": "<local-command-stdout>Set model to `claude-mythos-5-2`</local-command-stdout>"}},
        ]
        path = self._write(entries)
        self.assertEqual(auto_effort.read_transcript_state(path), ("medium", "claude-mythos-5-2"))

    def test_synthetic_model_skipped(self) -> None:
        path = self._write([self._a("low", "end_turn"), self._a(None, None, model="<synthetic>")])
        self.assertEqual(auto_effort.read_transcript_state(path), ("low", "claude-opus-5-5"))


class TestTurnBoundaries(unittest.TestCase):
    """Regressions for 2026-12-18: current=high after a finished effort-high turn."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write(self, entries):
        path = os.path.join(self.tmp.name, "t.jsonl")
        with open(path, "w") as fh:
            for e in entries:
                fh.write(json.dumps(e) + "\n")
        return path

    @staticmethod
    def _a(effort, stop, model="claude-mythos-5-2", pad=0):
        content = [{"type": "text", "text": "x" * pad}] if pad else [{"type": "tool_use"}]
        return {"type": "assistant", "effort": effort, "message": {"model": model, "stop_reason": stop, "content": content}}

    @staticmethod
    def _u(content, pid, **extra):
        entry = {"type": "user", "promptId": pid, "message": {"content": content}}
        entry.update(extra)
        return entry

    def _result(self, pid, pad=0):
        return self._u([{"type": "tool_result", "content": "y" * pad}], pid)

    def _skill(self, pid, level="high"):
        return self._u([{"type": "text", "text": "Effort is set"}], pid, isMeta=True,
                       invokedSkill={"name": f"effort-{level}"})

    def _skill_turn(self, pid="p1", mid=None, pad=0, steps=3):
        entries = [self._u("검토 다시해봐", pid), self._a("medium", "tool_use"), self._result(pid), self._skill(pid)]
        if mid is not None:
            entries.append(mid)
        for _ in range(steps):
            entries += [self._a("high", "tool_use", pad=pad), self._result(pid, pad=pad)]
        entries.append(self._a("high", "end_turn"))
        return entries

    def test_mid_turn_plain_message_keeps_rollback(self) -> None:
        # A message typed (or a compaction summary written) mid-turn is a plain user string
        # with the turn's promptId: it must not count as the start of the turn.
        path = self._write(self._skill_turn(mid=self._u("with mythos", "p1")))
        self.assertEqual(auto_effort.read_transcript_state(path)[0], "medium")

    def test_mid_turn_plain_message_without_prompt_id(self) -> None:
        entries = self._skill_turn(mid=self._u("with mythos", "p1"))
        for e in entries:
            e.pop("promptId", None)
        self.assertEqual(auto_effort.read_transcript_state(self._write(entries))[0], "medium")

    def test_turn_longer_than_first_window(self) -> None:
        # The real turn was 746 KB; the old reader saw only the last 256 KiB and missed the skill.
        entries = [self._a("low", "end_turn")] + self._skill_turn(pad=60000, steps=8)
        path = self._write(entries)
        self.assertGreater(os.path.getsize(path), auto_effort.TRANSCRIPT_WINDOWS[0] * 2)
        self.assertEqual(auto_effort.read_transcript_state(path)[0], "medium")

    def test_previous_turn_skill_does_not_leak(self) -> None:
        entries = self._skill_turn("p1") + [self._u("다음 일", "p2"), self._a("medium", "end_turn")]
        self.assertEqual(auto_effort.read_transcript_state(self._write(entries))[0], "medium")

    def test_new_prompt_after_interrupted_tool_use_is_new_turn(self) -> None:
        entries = [self._u("a", "p1"), self._a("medium", "tool_use"), self._skill("p1"),
                   self._a("high", "tool_use"),
                   self._u("nevermind", "p2"), self._a("low", "end_turn")]
        self.assertEqual(auto_effort.read_transcript_state(self._write(entries))[0], "low")

    def test_running_turn_with_fresh_skill_uses_skill_level(self) -> None:
        entries = [self._u("a", "p1"), self._a("medium", "tool_use"), self._result("p1"), self._skill("p1", "xhigh")]
        self.assertEqual(auto_effort.read_transcript_state(self._write(entries))[0], "xhigh")

    def test_interrupted_turn_rolls_back(self) -> None:
        entries = [self._u("a", "p1"), self._a("medium", "tool_use"), self._result("p1"), self._skill("p1"),
                   self._a("high", "tool_use"),
                   self._u([{"type": "text", "text": "[Request interrupted by user for tool use]"}], "p1")]
        self.assertEqual(auto_effort.read_transcript_state(self._write(entries))[0], "medium")

    def test_skill_before_any_reply_falls_back_to_previous_turn(self) -> None:
        entries = [self._u("x", "p0"), self._a("medium", "end_turn"),
                   self._u("<command-name>/effort-high</command-name>", "p1"), self._skill("p1"),
                   self._a("high", "end_turn")]
        self.assertEqual(auto_effort.read_transcript_state(self._write(entries))[0], "medium")

    def test_model_switch_not_yet_on_disk(self) -> None:
        # Shape seen at hook time on 2026-12-18 after `/model claude-opus-5-5`: the
        # local-command entries are flushed together with the prompt, after the hook reads.
        before = self._skill_turn()
        self.assertEqual(auto_effort.read_transcript_state(self._write(before)), ("medium", "claude-mythos-5-2"))
        after = before + [
            self._u("<local-command-caveat>x</local-command-caveat>", "p2", isMeta=True),
            self._u("<command-name>/model</command-name>", "p2"),
            self._u("<local-command-stdout>Set model to `claude-opus-5-5`</local-command-stdout>", "p2"),
        ]
        self.assertEqual(auto_effort.read_transcript_state(self._write(after)), ("medium", "claude-opus-5-5"))


class TestModelLine(unittest.TestCase):
    def test_planning_on_opus_suggests_planner(self) -> None:
        key, line = auto_effort.model_line("설계", "high", "opus", "mythos")
        self.assertEqual(key, "plan")
        self.assertIn("/model claude-mythos-5-2", line)
        self.assertNotIn("mythos-access", line)
        key, line = auto_effort.model_line("plan", "high", "sonnet", "fable")
        self.assertIn("/model fable", line)
        self.assertIn("mythos-access", line)

    def test_execution_on_strong_suggests_opus(self) -> None:
        for fam, label in (("mythos", "Mythos"), ("fable", "Fable")):
            for lv in ("low", "medium", "keep", None):
                key, line = auto_effort.model_line(None, lv, fam, "mythos", strong_run=3)
                self.assertEqual(key, "execute")
                self.assertIn("/model opus", line)
                self.assertIn(f"{label} for 3 turn(s)", line)
                self.assertIn("BEFORE", line)

    def test_no_line_cases(self) -> None:
        self.assertEqual(auto_effort.model_line("설계", "high", "mythos", "mythos"), (None, None))
        self.assertEqual(auto_effort.model_line(None, "medium", "opus", "mythos"), (None, None))
        self.assertEqual(auto_effort.model_line(None, "high", "mythos", "mythos"), (None, None))
        self.assertEqual(auto_effort.model_line(None, "xhigh", "mythos", "mythos"), (None, None))
        self.assertEqual(auto_effort.model_line("설계", "high", "opus", "off"), (None, None))
        self.assertEqual(auto_effort.model_line("설계", "high", None, "mythos"), (None, None))

    def test_both_lines_contain_before_and_fit_max_line_len(self) -> None:
        for planner in ("fable", "mythos"):
            _, pline = auto_effort.model_line("scheduled job install", "high", "opus", planner)
            self.assertIn("BEFORE", pline)
            self.assertLessEqual(len(pline), auto_effort.MAX_LINE_LEN)
            self.assertNotIn("…", pline)
        for fam in ("mythos", "fable"):
            _, eline = auto_effort.model_line(None, None, fam, "fable", strong_run=12)
            self.assertIn("BEFORE", eline)
            self.assertLessEqual(len(eline), auto_effort.MAX_LINE_LEN)
            self.assertNotIn("…", eline)

    def test_self_switch_config_has_no_effect(self) -> None:
        import inspect
        self.assertEqual(len(inspect.signature(auto_effort.model_line).parameters), 5)
        self.assertFalse(hasattr(auto_effort, "self_switch_setting"))
        for planner in ("fable", "mythos"):
            _, pline = auto_effort.model_line("architecture", "high", "opus", planner)
            self.assertLessEqual(len(pline), auto_effort.MAX_LINE_LEN)
            self.assertNotIn("…", pline)
            self.assertIn("if refused or unavailable, ask the user to type /model", pline)
        _, eline = auto_effort.model_line(None, "medium", "mythos", "mythos", strong_run=2)
        self.assertLessEqual(len(eline), auto_effort.MAX_LINE_LEN)
        self.assertNotIn("…", eline)
        self.assertIn("/model opus if refused or unavailable", eline)
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "c.json")
            tpath = os.path.join(d, "t.jsonl")
            with open(cfg, "w", encoding="utf-8") as fh:
                json.dump({"planner": "fable", "self_switch": True}, fh)
            with open(tpath, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"type": "assistant", "effort": "medium", "message": {"model": "claude-opus-5-5"}}) + "\n")
            old_cfg = os.environ.get("AUTO_EFFORT_CONFIG")
            old_state = os.environ.get("AUTO_EFFORT_STATE_DIR")
            os.environ["AUTO_EFFORT_CONFIG"] = cfg
            os.environ["AUTO_EFFORT_STATE_DIR"] = d
            try:
                out = auto_effort.process_payload({
                    "prompt": "업그레이드 계획 세워줘",
                    "session_id": "s-noself",
                    "transcript_path": tpath,
                })
                self.assertIn("[auto-model] looks like a planning turn", out)
                self.assertIn("on yes, switch with set_session_model", out)
                self.assertNotIn("opted in", out)
            finally:
                if old_cfg is None:
                    os.environ.pop("AUTO_EFFORT_CONFIG", None)
                else:
                    os.environ["AUTO_EFFORT_CONFIG"] = old_cfg
                if old_state is None:
                    os.environ.pop("AUTO_EFFORT_STATE_DIR", None)
                else:
                    os.environ["AUTO_EFFORT_STATE_DIR"] = old_state


class TestEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        self.env["AUTO_EFFORT_STATE_DIR"] = self.tmp.name
        self.env["AUTO_EFFORT_CONFIG"] = os.path.join(self.tmp.name, "none.json")
        self.env.pop("CLAUDE_EFFORT", None)
        self.env.pop("AUTO_EFFORT_PLANNER", None)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, payload):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        proc = subprocess.run([sys.executable, str(HOOK_SCRIPT)], input=raw, capture_output=True,
                              env=self.env, timeout=20)
        text = None
        if proc.stdout.strip():
            text = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
        return proc, text

    def _transcript(self, effort="medium", model="claude-opus-5-5"):
        path = os.path.join(self.tmp.name, "t.jsonl")
        with open(path, "w") as fh:
            fh.write(json.dumps({"type": "assistant", "effort": effort, "message": {"model": model}}) + "\n")
        return path

    def test_every_user_turn_gets_self_judge_line(self) -> None:
        t = self._transcript("medium")
        for p in ("배포해", "check email", "random words here", "응"):
            with self.subTest(p=p):
                _, text = self._run({"prompt": p, "session_id": "s1", "transcript_path": t})
                self.assertIn("[auto-effort] current=medium", text)
                self.assertIn("judge the level", text)

    def test_low_hint_mentions_sonnet(self) -> None:
        _, text = self._run({"prompt": "check email", "session_id": "s2", "transcript_path": self._transcript()})
        self.assertIn("hint=low", text)
        self.assertIn('model "sonnet"', text)

    def test_shell_turn_silent(self) -> None:
        _, text = self._run({"prompt": "<bash-input>./deploy.sh</bash-input>", "session_id": "s3"})
        self.assertIsNone(text)

    def test_harness_turn_silent(self) -> None:
        for msg in ('<cross-session-message from="x">배포 끝</cross-session-message>',
                    '<agent-message from="a">report</agent-message>',
                    '<task-notification><status>completed</status></task-notification>'):
            with self.subTest(msg=msg):
                _, text = self._run({"prompt": msg, "session_id": "s4", "transcript_path": self._transcript("xhigh")})
                self.assertIsNone(text)

    def test_line_shows_model_and_rules(self) -> None:
        _, text = self._run({"prompt": "배포해", "session_id": "s4b", "transcript_path": self._transcript("medium")})
        self.assertIn("current=medium hint=high", text)
        self.assertIn("Last seen model=opus (unverified: trust the model ID in your system prompt)", text)
        self.assertIn("Higher than current", text)
        self.assertIn("skip it if the turn needs no tools", text)

    def test_bare_noun_gets_no_model_line(self) -> None:
        _, text = self._run({"prompt": "전략비서팀장한테 전달해", "session_id": "s4c", "transcript_path": self._transcript()})
        self.assertNotIn("[auto-model]", text)

    def test_execute_suggestion_window_is_five(self) -> None:
        t = self._transcript("medium", "claude-mythos-5-2")
        seen = []
        texts = []
        for _ in range(7):
            # "random words here" yields hint=none (level None), verifying execute fires on None too.
            _, text = self._run({"prompt": "random words here", "session_id": "s4d", "transcript_path": t})
            seen.append("[auto-model]" in text)
            texts.append(text)
        self.assertEqual(seen, [True, False, False, False, False, True, False])
        self.assertIn("Mythos for 1 turn(s)", texts[0])
        self.assertIn("Mythos for 6 turn(s)", texts[5])

    def test_strong_run_counts_and_resets_on_planning_or_non_strong(self) -> None:
        import hashlib
        sid = "s-strong-run"
        digest = hashlib.sha1(sid.encode("utf-8")).hexdigest()[:20]
        spath = Path(self.tmp.name) / f"{digest}.json"
        t_strong = self._transcript("medium", "claude-fable-5-2")
        t_opus = os.path.join(self.tmp.name, "t_opus.jsonl")
        with open(t_opus, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "assistant", "effort": "medium", "message": {"model": "claude-opus-5-5"}}) + "\n")

        self._run({"prompt": "고쳐서 올려", "session_id": sid, "transcript_path": t_strong})
        self.assertEqual(json.loads(spath.read_text(encoding="utf-8"))["strong_run"], 1)
        self._run({"prompt": "random note", "session_id": sid, "transcript_path": t_strong})
        self.assertEqual(json.loads(spath.read_text(encoding="utf-8"))["strong_run"], 2)

        # Planning turn on strong model resets strong_run to 0.
        self._run({"prompt": "업그레이드 계획 세워줘", "session_id": sid, "transcript_path": t_strong})
        self.assertEqual(json.loads(spath.read_text(encoding="utf-8"))["strong_run"], 0)

        # Count up again, then reset when transcript shows non-strong family.
        _, text = self._run({"prompt": "check status", "session_id": sid, "transcript_path": t_strong})
        self.assertEqual(json.loads(spath.read_text(encoding="utf-8"))["strong_run"], 1)
        self._run({"prompt": "check status", "session_id": sid, "transcript_path": t_opus})
        self.assertEqual(json.loads(spath.read_text(encoding="utf-8"))["strong_run"], 0)

    def test_old_state_file_without_strong_run_is_tolerated(self) -> None:
        import hashlib
        sid = "s-legacy-state"
        digest = hashlib.sha1(sid.encode("utf-8")).hexdigest()[:20]
        spath = Path(self.tmp.name) / f"{digest}.json"
        spath.write_text(json.dumps({"turn": 4, "emitted": {}}), encoding="utf-8")
        t = self._transcript("medium", "claude-mythos-5-2")
        proc, text = self._run({"prompt": "just a plain note", "session_id": sid, "transcript_path": t})
        self.assertEqual(proc.returncode, 0)
        self.assertIn("hint=none", text)
        self.assertIn("Mythos for 1 turn(s)", text)
        saved = json.loads(spath.read_text(encoding="utf-8"))
        self.assertEqual(saved["turn"], 5)
        self.assertEqual(saved["strong_run"], 1)

    def test_payload_effort_wins_over_transcript(self) -> None:
        _, text = self._run({"prompt": "배포해", "session_id": "s5", "effort": {"level": "xhigh"},
                             "transcript_path": self._transcript("low")})
        self.assertIn("current=xhigh", text)

    def test_planner_suggestion_deduped(self) -> None:
        t = self._transcript("medium", "claude-opus-5-5")
        _, first = self._run({"prompt": "업그레이드 계획 세워줘", "session_id": "s6", "transcript_path": t})
        self.assertIn("[auto-model]", first)
        _, second = self._run({"prompt": "업그레이드 계획 세워줘", "session_id": "s6", "transcript_path": t})
        self.assertNotIn("[auto-model]", second)

    def test_planner_config_file(self) -> None:
        _, text = self._run({"prompt": "design the gate", "session_id": "s7a", "transcript_path": self._transcript()})
        self.assertIn("/model fable", text)  # default planner
        cfg = os.path.join(self.tmp.name, "cfg.json")
        with open(cfg, "w") as fh:
            json.dump({"planner": "mythos"}, fh)
        self.env["AUTO_EFFORT_CONFIG"] = cfg
        _, text = self._run({"prompt": "design the gate", "session_id": "s7", "transcript_path": self._transcript()})
        self.assertIn("/model claude-mythos-5-2", text)

    def test_execution_on_mythos_suggests_opus(self) -> None:
        t = self._transcript("medium", "claude-mythos-5-2")
        _, text = self._run({"prompt": "고쳐서 올려", "session_id": "s8", "transcript_path": t})
        self.assertIn("/model opus", text)

    def test_stale_model_is_marked_unverified(self) -> None:
        t = self._transcript("medium", "claude-mythos-5-2")
        _, text = self._run({"prompt": "고쳐서 올려", "session_id": "s8b", "transcript_path": t})
        self.assertNotIn("current=medium model=", text)
        self.assertIn("Last seen model=mythos (unverified: trust the model ID in your system prompt)", text)
        self.assertIn("If your system prompt's model ID is Mythos or Fable", text)

    def test_korean_utf8_stdin(self) -> None:
        _, text = self._run('{"prompt":"배포해","session_id":"s9","effort":{"level":"medium"}}'.encode("utf-8"))
        self.assertIn("hint=high", text)

    def test_malformed_stdin_silent(self) -> None:
        for raw in (b"", b"  \n", b"{bad", b'["x"]', b"{}", b'{"prompt": 123}', b"\xff\xfe"):
            with self.subTest(raw=raw):
                proc, text = self._run(raw)
                self.assertEqual(proc.returncode, 0)
                self.assertIsNone(text)
                self.assertEqual(proc.stderr, b"")


if __name__ == "__main__":
    unittest.main()

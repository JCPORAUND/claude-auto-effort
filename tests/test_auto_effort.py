"""Unit and end-to-end tests for hooks/auto_effort.py."""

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


class TestClassification(unittest.TestCase):
    """Verify ordered classification rules and real misfire regressions."""

    def test_real_misfire_relay_send_this_to(self) -> None:
        level, _ = auto_effort.classify_prompt("send this to geo")
        self.assertEqual(level, "low")

        for prompt in (
            "forward this to the design team",
            "pass this along to alex",
            "relay the update",
            "이 내용 전달해줘",
            "그대로 전해줘",
            "담당자에게 넘겨",
        ):
            with self.subTest(prompt=prompt):
                lvl, _ = auto_effort.classify_prompt(prompt)
                self.assertEqual(lvl, "low")

    def test_real_misfire_single_email_delete(self) -> None:
        for prompt in (
            "delete this email",
            "move this email to trash",
            "메일 1통 삭제",
            "이 메일 지워",
            "이 메시지 삭제해줘",
        ):
            with self.subTest(prompt=prompt):
                level, _ = auto_effort.classify_prompt(prompt)
                self.assertEqual(level, "low")

    def test_permanent_delete_overrides_single_email(self) -> None:
        for prompt in (
            "permanently delete this email",
            "이 메일 영구 삭제해",
        ):
            with self.subTest(prompt=prompt):
                level, _ = auto_effort.classify_prompt(prompt)
                self.assertEqual(level, "high")

    def test_real_misfire_short_send(self) -> None:
        for prompt in (
            "보내",
            "그대로 보내줘",
            "send it",
            "go ahead and send",
            "ok go ahead and send it",
        ):
            with self.subTest(prompt=prompt):
                level, _ = auto_effort.classify_prompt(prompt)
                self.assertEqual(level, "low")

    def test_short_send_does_not_override_other_tasks_or_long_prompts(self) -> None:
        level, _ = auto_effort.classify_prompt("초안 작성해서 보내")
        self.assertEqual(level, "medium")

        level, _ = auto_effort.classify_prompt("급여 이체 보내")
        self.assertEqual(level, "high")

        long_prompt = "please review every detail carefully and then send it tomorrow morning"
        level, _ = auto_effort.classify_prompt(long_prompt)
        self.assertIsNone(level)

    def test_bulk_delete_is_medium(self) -> None:
        for prompt in (
            "delete these 12 files",
            "delete all old logs",
            "전부 지워",
            "여러 개 삭제해줘",
            "임시 파일 5개 지워",
        ):
            with self.subTest(prompt=prompt):
                level, _ = auto_effort.classify_prompt(prompt)
                self.assertEqual(level, "medium")

    def test_harness_blocks_and_code_and_quotes_ignored(self) -> None:
        prompt = (
            '<cross-session-message from-name="법무관리">hi</cross-session-message> '
            "상태 보여줘"
        )
        level, _ = auto_effort.classify_prompt(prompt)
        self.assertEqual(level, "low")

        with_system = (
            "<system-reminder>incident root cause deploy drop table</system-reminder>\n"
            "<task-notification>법률 검토 배포</task-notification>\n"
            "<agent-message from='소송팀'>rm -rf /</agent-message>\n"
            "```bash\nrm -rf /tmp/build && git push --force\n```\n"
            "> 장애 원인 분석해달라고 했는데\n"
            "list the files"
        )
        level, _ = auto_effort.classify_prompt(with_system)
        self.assertEqual(level, "low")

        only_noise = "<cross-session-message from-name='노무팀'>배포해</cross-session-message>"
        level, _ = auto_effort.classify_prompt(only_noise)
        self.assertIsNone(level)

    def test_no_xhigh_on_bare_law_or_common_korean_words(self) -> None:
        for prompt in (
            "방법 알려줘",
            "사용법 알려줘",
            "법인 정보 확인",
            "법무팀 이름만 적어둬",
            "법",
            "law",
        ):
            with self.subTest(prompt=prompt):
                level, _ = auto_effort.classify_prompt(prompt)
                self.assertNotEqual(level, "xhigh")

    def test_high_and_xhigh_core_cases(self) -> None:
        self.assertEqual(auto_effort.classify_prompt("배포해")[0], "high")
        self.assertEqual(auto_effort.classify_prompt("장애 원인 찾아")[0], "xhigh")
        self.assertEqual(auto_effort.classify_prompt("급여 이체 파일 만들어")[0], "high")

        for prompt in (
            "write a postmortem for the outage",
            "find the incident root cause",
            "check labor law implications",
            "review contract termination damages",
            "법률 검토 부탁해",
            "부당해고 노무 이슈",
            "손해배상 소송 대응",
            "계약 해지 조건 검토",
        ):
            with self.subTest(xhigh_prompt=prompt):
                self.assertEqual(auto_effort.classify_prompt(prompt)[0], "xhigh")

        for prompt in (
            "deploy to staging",
            "restart production API",
            "run db migrate",
            "drop table old_events",
            "rm -rf dist",
            "install a cron job",
            "git push --force origin main",
            "세금계산서 발행",
            "예약 작업 등록해줘",
            "DB 수정 필요해",
        ):
            with self.subTest(high_prompt=prompt):
                self.assertEqual(auto_effort.classify_prompt(prompt)[0], "high")

    def test_medium_and_low_and_unmatched(self) -> None:
        self.assertEqual(auto_effort.classify_prompt("refactor the parser")[0], "medium")
        self.assertEqual(auto_effort.classify_prompt("코드 수정해줘")[0], "medium")
        self.assertEqual(auto_effort.classify_prompt("what is the current status?")[0], "low")
        self.assertEqual(auto_effort.classify_prompt("얼마인지 확인만 해줘")[0], "low")
        self.assertEqual(auto_effort.classify_prompt("hello there"), (None, None))


class TestHookIOAndDedupe(unittest.TestCase):
    """Test subprocess execution, current-effort gating, formatting, dedupe, and errors."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.state_dir = self._tmpdir.name

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _run_hook(
        self,
        stdin_bytes: bytes,
        env_extra: dict | None = None,
    ) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env.pop("CLAUDE_EFFORT", None)
        env["AUTO_EFFORT_STATE_DIR"] = self.state_dir
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, str(HOOK_SCRIPT)],
            input=stdin_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            check=False,
        )

    def _run_payload(
        self, payload: dict, env_extra: dict | None = None
    ) -> tuple[int, dict | None]:
        proc = self._run_hook(
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            env_extra=env_extra,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", "replace"))
        self.assertEqual(proc.stderr, b"")
        out = proc.stdout.decode("utf-8").strip()
        if not out:
            return proc.returncode, None
        return proc.returncode, json.loads(out)

    def test_silent_when_effort_matches_target(self) -> None:
        _, out = self._run_payload(
            {
                "prompt": "배포해",
                "session_id": "sess-same",
                "effort": {"level": "high"},
            }
        )
        self.assertIsNone(out)

    def test_printed_when_effort_differs_and_format_valid(self) -> None:
        _, out = self._run_payload(
            {
                "prompt": "배포해",
                "session_id": "sess-diff",
                "effort": {"level": "medium"},
            }
        )
        self.assertIsNotNone(out)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertNotIn("\n", ctx)
        self.assertLessEqual(len(ctx), 160)
        self.assertEqual(
            ctx,
            '[auto-effort] target=high current=medium — invoke Skill "effort-high" before starting (배포).',
        )

    def test_current_unknown_prints_for_high_and_xhigh_only(self) -> None:
        _, out_high = self._run_payload({"prompt": "배포해", "session_id": "sess-u1"})
        self.assertIsNotNone(out_high)
        self.assertIn(
            "target=high current=unknown",
            out_high["hookSpecificOutput"]["additionalContext"],
        )

        _, out_xhigh = self._run_payload(
            {"prompt": "장애 원인 찾아", "session_id": "sess-u2"}
        )
        self.assertIsNotNone(out_xhigh)
        self.assertIn(
            "target=xhigh current=unknown",
            out_xhigh["hookSpecificOutput"]["additionalContext"],
        )

        _, out_low = self._run_payload(
            {"prompt": "상태 보여줘", "session_id": "sess-u3"}
        )
        self.assertIsNone(out_low)

        _, out_med = self._run_payload(
            {"prompt": "refactor this function", "session_id": "sess-u4"}
        )
        self.assertIsNone(out_med)

    def test_env_claude_effort_fallback(self) -> None:
        _, out = self._run_payload(
            {"prompt": "상태 보여줘", "session_id": "sess-env"},
            env_extra={"CLAUDE_EFFORT": "high"},
        )
        self.assertIsNotNone(out)
        self.assertIn(
            "target=low current=high",
            out["hookSpecificOutput"]["additionalContext"],
        )

    def test_dedupe_within_five_prompts(self) -> None:
        base = {
            "prompt": "배포해",
            "session_id": "sess-dedupe",
            "effort": {"level": "medium"},
        }
        # Turn 1: emits
        _, out1 = self._run_payload(base)
        self.assertIsNotNone(out1)

        # Turns 2..6 (within last 5 prompts): silent for same target & current
        for _ in range(5):
            _, out_dup = self._run_payload(base)
            self.assertIsNone(out_dup)

        # Turn 7 (6 prompts later): emits again
        _, out7 = self._run_payload(base)
        self.assertIsNotNone(out7)

    def test_dedupe_allows_different_current_or_target_or_session(self) -> None:
        _, out1 = self._run_payload(
            {
                "prompt": "배포해",
                "session_id": "sess-a",
                "effort": {"level": "medium"},
            }
        )
        self.assertIsNotNone(out1)

        # Different current -> emits
        _, out_diff_curr = self._run_payload(
            {
                "prompt": "배포해",
                "session_id": "sess-a",
                "effort": {"level": "low"},
            }
        )
        self.assertIsNotNone(out_diff_curr)

        # Different target -> emits
        _, out_diff_target = self._run_payload(
            {
                "prompt": "상태 보여줘",
                "session_id": "sess-a",
                "effort": {"level": "medium"},
            }
        )
        self.assertIsNotNone(out_diff_target)

        # Different session -> emits
        _, out_diff_sess = self._run_payload(
            {
                "prompt": "배포해",
                "session_id": "sess-b",
                "effort": {"level": "medium"},
            }
        )
        self.assertIsNotNone(out_diff_sess)

    def test_malformed_stdin_exits_zero_silently(self) -> None:
        cases = (
            b"",
            b"   \n",
            b"{not valid json",
            b'["list", "not", "dict"]',
            b"{}",
            b'{"prompt": 123}',
            b"\xff\xfe\xfd",
        )
        for raw in cases:
            with self.subTest(raw=raw):
                proc = self._run_hook(raw)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, b"")
                self.assertEqual(proc.stderr, b"")


class TestUtf8Stdin(unittest.TestCase):
    def test_korean_bytes_on_stdin(self):
        import subprocess
        hook = str(HOOKS_DIR / "auto_effort.py")
        payload = '{"prompt":"배포해","session_id":"utf8-test-%d","effort":{"level":"medium"}}' % os.getpid()
        r = subprocess.run([sys.executable, hook], input=payload.encode("utf-8"),
                           capture_output=True, timeout=20)
        self.assertIn(b"effort-high", r.stdout)


class TestMoneyGuard(unittest.TestCase):
    def test_send_money_not_low(self):
        from auto_effort import classify_prompt
        self.assertNotEqual(classify_prompt("send $500 to Sam")[0], "low")
        self.assertNotEqual(classify_prompt("30만원 보내")[0], "low")


if __name__ == "__main__":
    unittest.main()

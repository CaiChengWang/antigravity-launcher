import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "Resources"), str(ROOT / "windows")]
import launcher as core

EOF = 'API error (attempt 2): Post "https://daily-cloudcode-pa.googleapis.com/v1internal:streamGenerateContent": EOF'


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.folder = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.now = time.time()
        self.stack.enter_context(patch.object(time, "time", lambda: self.now))
        self.stack.enter_context(patch.object(time, "monotonic", lambda: self.now))
        self.stack.enter_context(patch.object(core, "STATE", self.folder))
        self.events = []
        self.stack.enter_context(patch.object(core, "event_listener", self.events.append))
        self.monitor = core.AutoSwitch(1234, self.folder / "brain")
        self.connected = self.stack.enter_context(patch.object(self.monitor, "connected", return_value=True))
        self.switch = Mock()
        self.tick(0)

    def tick(self, seconds=5, node="A"):
        self.now += seconds
        self.monitor.tick(node, self.switch)

    def record(self, error=EOF, kind="ERROR_MESSAGE", conversation="one", source="SYSTEM", age=0):
        p = self.monitor.feed.root / conversation / ".system_generated/logs/transcript_full.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        self.now += 0.001
        record = dict(
            created_at=datetime.fromtimestamp(self.now - age, timezone.utc).isoformat(),
            step_index=int(self.now * 1000),
            type=kind,
            status="DONE",
            source=source,
            error=error,
        )
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        os.utime(p, (self.now, self.now))
        self.now += 0.001  # The reader observes the event after its serialized timestamp.

    def fail_twice(self):
        self.record()
        self.record()

    def toggle(self, enabled):
        core.secure_json(self.folder / "auto-switch.json", enabled)

    def test_requires_fresh_distinct_system_errors_in_same_conversation(self):
        self.record(age=10)
        self.record(age=9)
        self.record(source="USER")
        self.record(kind="USER_INPUT")
        self.record()
        self.record(conversation="two")
        self.tick()
        self.tick()
        self.switch.assert_not_called()
        self.record(error="HTTP 403: User location is not supported for the API use.")
        self.tick()
        self.switch.assert_called_once_with("A", self.monitor)
        self.connected.assert_not_called()

    def test_success_new_turn_and_expired_errors_break_streak(self):
        self.record()
        self.record(kind="PLANNER_RESPONSE")
        self.record()
        self.record(kind="USER_INPUT")
        self.record()
        self.tick()
        self.tick(91)
        self.record()
        self.tick()
        self.switch.assert_not_called()
        self.record()
        self.tick()
        self.switch.assert_called_once()

    def test_disabled_and_previous_node_failures_are_not_replayed(self):
        self.toggle(False)
        self.fail_twice()
        self.tick(65)
        self.toggle(True)
        self.tick()
        self.fail_twice()
        self.tick(node="B")
        self.tick(node="B")
        self.switch.assert_not_called()
        self.connected.assert_not_called()

    def test_account_errors_pause_until_rearmed(self):
        self.fail_twice()
        self.record(error="resource_exhausted: quota exceeded")
        self.tick()
        self.fail_twice()
        self.tick(65)
        self.assertTrue(self.monitor.paused)
        self.connected.assert_not_called()
        self.switch.assert_not_called()
        self.toggle(False)
        self.tick()
        self.toggle(True)
        self.tick()
        self.fail_twice()
        self.tick()
        self.switch.assert_called_once()

    def test_network_failures_must_be_consecutive_and_cooldown_is_respected(self):
        self.connected.side_effect = [False, True, False, False]
        for _ in range(3):
            self.tick(60)
        self.switch.assert_not_called()
        self.tick(60)
        self.switch.assert_called_once()
        self.fail_twice()
        self.tick(89)
        self.switch.assert_called_once()
        self.tick(205)
        self.fail_twice()
        self.tick(6)
        self.assertEqual(self.switch.call_count, 2)

    def exercise_switch(self, during_cli):
        actual = ["A"]
        live, probe = self.folder / "live", self.folder / "probe"

        def api(folder, path, payload=None, **kwargs):
            self.assertEqual(folder, live)
            if path == "/connections":
                return {"connections": []}
            if payload:
                actual.append(payload["name"])
            return {"now": actual[-1]}

        self.stack.enter_context(patch.object(core, "api", api))
        self.stack.enter_context(patch.object(core, "select_node"))
        self.stack.enter_context(patch.object(core, "network_check", return_value="Test"))
        cli = self.stack.enter_context(patch.object(core, "cli_check", side_effect=during_cli))

        def switch(previous, guard):
            core.switch_node(
                live,
                {"nodes": list("ABCDE")},
                previous,
                "",
                lambda: True,
                lambda: contextlib.nullcontext((probe, 4567)),
                Path(sys.executable),
                guard,
            )

        self.switch.side_effect = switch
        return actual, cli

    def test_restored_conversation_with_new_error_cancels_commit(self):
        def recover(*args, **kwargs):
            self.record(kind="PLANNER_RESPONSE")
            self.record()

        actual, cli = self.exercise_switch(recover)
        self.fail_twice()
        self.tick()
        cli.assert_called_once()
        self.assertEqual(actual, ["A"])

    def test_disable_during_probe_cancels_commit(self):
        actual, cli = self.exercise_switch(lambda *args, **kwargs: self.toggle(False))
        self.fail_twice()
        self.tick()
        cli.assert_called_once()
        self.assertEqual(actual, ["A"])

    def test_network_recovery_during_model_test_cancels_commit(self):
        actual, cli = self.exercise_switch(None)
        self.connected.side_effect = [False, False, True]
        self.tick(60)
        self.tick(60)
        cli.assert_called_once()
        self.assertEqual(actual, ["A"])

    def test_failed_candidates_continue_in_same_scan_and_only_verified_candidate_commits(self):
        actual, cli = self.exercise_switch([core.TryNext("模型超时") for _ in range(3)] + [None])
        self.fail_twice()
        self.tick()
        self.assertEqual([c.kwargs["route_node"] for c in cli.call_args_list], list("BCDE"))
        self.assertEqual(actual, ["A", "E"])
        self.assertIn("switched", [e["kind"] for e in self.events])

    def test_recovery_stops_search_before_more_model_probes(self):
        def recover_then_fail(*args, **kwargs):
            self.record(kind="PLANNER_RESPONSE")
            raise core.TryNext("候选节点连接失败")

        actual, cli = self.exercise_switch(recover_then_fail)
        self.fail_twice()
        self.tick()
        cli.assert_called_once()
        self.assertEqual(actual, ["A"])

    def test_missing_login_during_probe_keeps_current_node_and_pauses(self):
        actual, cli = self.exercise_switch(core.LoginRequired("需要登录"))
        self.fail_twice()
        self.tick()
        self.assertTrue(self.monitor.paused)
        self.assertEqual(actual, ["A"])
        cli.assert_called_once()


if __name__ == "__main__":
    unittest.main()

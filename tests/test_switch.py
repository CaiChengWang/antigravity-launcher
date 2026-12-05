import contextlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "Resources"), str(ROOT / "windows")]
import launcher as core

real_cli_check = core.cli_check


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.live, self.probe = Path("live"), Path("probe")
        self.node = "A"
        self.puts = []
        self.stack.enter_context(patch.object(core, "event_listener", lambda _: None))
        self.stack.enter_context(patch.object(core, "api", self.controller))
        self.stack.enter_context(patch.object(core, "select_node"))
        self.stack.enter_context(patch.object(core, "network_check", return_value="Test"))
        self.cli = self.stack.enter_context(patch.object(core, "cli_check"))

    def controller(self, folder, path, payload=None, **kwargs):
        self.assertEqual(folder, self.live)
        if path == "/connections":
            return {"connections": []}
        self.assertEqual(path, "/proxies/" + core.GROUP)
        if payload is not None:
            self.puts.append(payload["name"])
            self.node = payload["name"]
        return {"now": self.node}

    def switch(self, target=""):
        core.switch_node(
            self.live,
            {"nodes": list("ABCDE")},
            "A",
            target,
            lambda: True,
            lambda: contextlib.nullcontext((self.probe, 7890)),
            Path(sys.executable),
        )

    def test_retry_after_region_error(self):
        self.cli.side_effect = [core.TryNext("地区不可用"), None]
        self.switch()
        self.assertEqual(self.puts, ["C"])
        self.assertEqual([c.kwargs["route_node"] for c in self.cli.call_args_list], ["B", "C"])
        self.assertTrue(all(c.args[:2] == (self.probe, 7890) for c in self.cli.call_args_list))

    def test_login_and_quota_keep_selection(self):
        for reason in (core.LoginRequired("登录"), core.Stop("额度")):
            with self.subTest(reason=reason):
                self.cli.reset_mock()
                self.cli.side_effect = reason
                with self.assertRaisesRegex(core.Stop, "保留当前节点 A"):
                    self.switch()
                self.cli.assert_called_once()
                self.assertEqual(self.puts, [])

    def test_probe_budget(self):
        self.cli.side_effect = core.TryNext("模型超时")
        with self.assertRaisesRegex(core.Stop, "已试 3 个"):
            self.switch()
        self.assertEqual(self.cli.call_count, 3)
        self.assertEqual(self.puts, [])

    def test_changed_live_node_is_preserved(self):
        self.cli.side_effect = lambda *a, **kw: setattr(self, "node", "C")
        self.switch("B")
        self.assertEqual(self.puts, [])
        self.assertEqual(self.node, "C")

    def test_model_reply_requires_observed_route(self):
        # Call the unpatched implementation for this check.
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(core, "no_proxy_env", return_value={}),
            patch.object(
                core,
                "cli_output",
                side_effect=[(0, "[]", ""), (0, '{"status":"success","response":"AGY_OK"}', "")],
            ),
            patch.object(
                core, "observe_model_route", return_value=contextlib.nullcontext(Mock(is_set=lambda: False))
            ),
        ):
            with self.assertRaisesRegex(core.TryNext, "未观察到"):
                real_cli_check(Path(tmp), 7890, Path(sys.executable), route_node="B")


if __name__ == "__main__":
    unittest.main()

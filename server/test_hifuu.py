"""离线测试。不读取实际 API Key，不请求外部网络。"""
import io
import json
import os
from concurrent.futures import Future
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

import deploy
import hifuu
import setup_proxy
import terminal_link
import tui
import win_terminal


def turn(target="renko", text="你好", shared=False, session="a" * 32):
    return dict(session=session, target=target, text=text, shared=shared, request_id=uuid.uuid4().hex)


class ClubTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.club = hifuu.Club(hifuu.Settings(), self.path)

    def test_cards(self):
        for who, other in [("renko", "merry"), ("merry", "renko")]:
            prompt = hifuu.make_payload(who, "你好", [])["system_instruction"]["parts"][0]["text"]
            self.assertIn(hifuu.card(who), prompt)
            self.assertIn(hifuu.card("world"), prompt)
            self.assertNotIn(hifuu.card(other), prompt)
            self.assertNotIn("喂给 Gemini 的使用建议", prompt)

    @patch("hifuu.generate")
    def test_night_speakers_and_scope(self, generate):
        club = hifuu.Club(hifuu.Settings(key="dummy"), self.path)
        generate.return_value = "私下回答"
        club.chat(turn(text="私下暗号"))
        session = "night-" + "a"*32
        topic = "如果列车开进了梦里"
        generate.reset_mock()
        generate.side_effect = ["莲子：假如不停站呢？", "梅莉：那我就再睡一会。", "还睡啊？"]
        first = club.night_step(session, 0, topic)
        self.assertEqual(first, dict(target="renko", reply="假如不停站呢？"))
        self.assertEqual(club.night_step(session, 0, topic), first)
        self.assertEqual(club.night_step(session, 1)["target"], "merry")
        self.assertEqual(club.night_step(session, 2)["target"], "renko")
        self.assertEqual(generate.call_count, 3)
        for i, call in enumerate(generate.call_args_list):
            payload = call.args[1]
            prompt = payload["system_instruction"]["parts"][0]["text"]
            self.assertIn(hifuu.card("world"), prompt)
            self.assertIn(hifuu.card("merry" if i == 1 else "renko"), prompt)
            self.assertNotIn(hifuu.card("renko" if i == 1 else "merry"), prompt)
            self.assertNotIn("私下", str(payload["contents"]))
            self.assertEqual(str(payload["contents"]).count(topic), 1)
            self.assertEqual(payload["contents"][-1]["role"], "user")
        self.assertEqual(generate.call_args_list[1].args[1]["contents"][0]["parts"][-1]["text"],
                         "莲子：假如不停站呢？")
        messages = generate.call_args.args[1]["contents"]
        self.assertEqual([msg["role"] for msg in messages], ["user", "model", "user"])
        self.assertEqual(messages[1]["parts"][0]["text"], first["reply"])
        self.assertEqual(messages[-1]["parts"][0]["text"], "梅莉：那我就再睡一会。")
        self.assertEqual(len(club.sessions()["sessions"]), 1)
        self.assertEqual(club.sessions(include_nights=True)["sessions"][0]["title"], topic)
        self.assertEqual(len(club.history("a"*32)), 1)
        self.assertEqual([row["question"] for row in club.history(session)], [topic, "", ""])
        with self.assertRaises(hifuu.Problem):
            club.chat(turn(session=session))
        with self.assertRaises(hifuu.Problem):
            club.night_step("a"*32, 0, "话题")

    @patch("hifuu.generate")
    def test_night_recovery(self, generate):
        session = "night-" + "e"*32
        cfg = hifuu.Settings(key="dummy")
        club = hifuu.Club(cfg, self.path)
        generate.side_effect = ["第一句", hifuu.Problem("429"), "梅莉：哦。\n莲子：是吗？", "第二句"]
        for index, topic in [(0, "   "), (1, None), (-1, None), (False, "话题")]:
            with self.assertRaises(hifuu.Problem):
                club.night_step(session, index, topic)
        generate.assert_not_called()
        club.night_step(session, 0, "话题")
        with self.assertRaises(hifuu.Problem):
            club.night_step(session, 0, "更改话题")
        with self.assertRaises(hifuu.Problem):
            club.night_step(session, 1, "插话")
        with self.assertRaisesRegex(hifuu.Problem, "429"):
            club.night_step(session, 1)
        with self.assertRaisesRegex(hifuu.Problem, "单人台词"):
            club.night_step(session, 1)
        self.assertEqual(len(club.history(session)), 1)
        reopened = hifuu.Club(cfg, self.path)
        self.assertEqual(reopened.night_step(session, 1), dict(target="merry", reply="第二句"))
        self.assertEqual(generate.call_count, 4)

    def test_night_history_limit_and_export(self):
        session = "night-" + "b"*32
        self.club.chat(turn(text="私人记录"))
        self.club.night_step(session, 0, "月亮")
        for i in range(1, 17):
            self.club.night_step(session, i)
        rows = self.club.history(session)
        self.assertEqual(len(rows), 17)
        history = self.club.history(session, "merry", True)
        self.assertEqual(len(history), hifuu.HISTORY_LIMIT)
        self.assertIn("月亮", str(hifuu.night_payload("merry", rows[0]["question"], history)["contents"]))
        with patch.object(hifuu, "DATA", self.path):
            path = Path(tui.export_night(rows))
            self.assertNotEqual(str(path), tui.export_night(rows))
        self.assertTrue(path.is_absolute())
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text.count("话题：月亮"), 1)
        self.assertEqual(text.count("\n莲子："), 9)
        self.assertEqual(text.count("\n梅莉："), 8)
        self.assertNotIn("私人记录", text)
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_night_stop_while_pending(self):
        app = tui.Terminal.__new__(tui.Terminal)
        app.night, app.menu = True, None
        app.open_session(night=True)
        app.input.value = "试试"
        app.status = {"online": True}
        app.lines, app.w = [], 80
        app.playing, app.left = True, 6
        app.pending = Future()
        app.handle("\x1b")
        self.assertTrue(app.stopping)
        app.pending.set_result({"target": "renko", "reply": "看得见吗？"})
        with patch.object(hifuu, "DATA", self.path):
            app.advance_night()
            app.advance_night()
        self.assertFalse(app.playing)
        self.assertIsNone(app.pending)
        self.assertIn("莲子：看得见吗？", Path(app.saved_path).read_text(encoding="utf-8"))
        app.pending = Future()
        app.playing = True
        app.pending.set_exception(hifuu.Problem("HTTP 429"))
        app.advance_night()
        self.assertFalse(app.playing)
        self.assertIn("429", app.notice)
        self.assertEqual(len(app.rows), 1)

    @patch("hifuu.http.client.HTTPSConnection")
    def test_503_survives_ssh(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 503
        response.getheader.return_value = "27"
        cfg = hifuu.Settings(key="dummy")
        with self.assertRaises(hifuu.Unavailable) as error:
            hifuu.generate(cfg, {})
        self.assertEqual(error.exception.retry_after, 27)
        self.assertEqual(hifuu.retry_after_seconds("invalid"), 0)
        with patch("hifuu.time.time", return_value=0):
            self.assertEqual(hifuu.retry_after_seconds("Thu, 01 Jan 1970 00:00:18 GMT"), 18)
        with patch("terminal_link.Backend") as backend, patch("sys.stdin", io.StringIO('{"action":"night"}\n')), \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            backend.return_value.call.side_effect = error.exception
            terminal_link.serve(True)
        client = Mock(stdin=io.StringIO(), stdout=io.StringIO(output.getvalue()))
        with self.assertRaises(hifuu.Unavailable) as received:
            terminal_link.Remote(client).call("night")
        self.assertEqual(received.exception.retry_after, 27)
        self.assertGreaterEqual(tui.retry_plan(received.exception, 1)[0], 27)
        self.assertNotIn(cfg.key, output.getvalue())

    def make_night_ui(self):
        app = tui.Terminal.__new__(tui.Terminal)
        app.night, app.menu, app.pending = True, None, None
        app.batch = 0
        app.open_session(night=True)
        app.input.value = "星图"
        app.status = {"online": True}
        app.lines, app.w = [], 80
        app.backend = Mock()
        app.start_night()
        return app

    def test_auto_night_retries_only_failed_line(self):
        app = self.make_night_ui()
        app.advance_night()
        app.backend.call.assert_not_called()  # 额度提示期间允许取消
        app.backend.call.side_effect = [
            {"target": "renko", "reply": "一"}, hifuu.Unavailable(23),
            hifuu.Unavailable(), {"target": "merry", "reply": "二"}, hifuu.Unavailable(),
        ]
        for i, retries in enumerate([0, 1, 2, 0, 1]):
            app.next_line = 0
            app.advance_night()
            app.pending.exception(timeout=3)
            app.advance_night()
            self.assertTrue(app.playing)
            self.assertEqual(app.retries, retries)
            if i == 1:
                self.assertIn("23 秒", app.notice)
                app.advance_night()
                self.assertEqual(app.backend.call.call_count, 2)
        calls = app.backend.call.call_args_list
        self.assertEqual([c.kwargs["index"] for c in calls], [0, 1, 1, 1, 2])
        self.assertEqual(calls[1], calls[3])
        self.assertEqual([r["reply"] for r in app.rows], ["一", "二"])
        with patch.object(hifuu, "DATA", self.path):
            app.handle("\x1b")
        self.assertTrue(Path(app.saved_path).is_file())
        app.next_line = 0
        app.advance_night()
        self.assertEqual(app.backend.call.call_count, 5)

    def test_night_retries_are_bounded(self):
        app = self.make_night_ui()
        app.backend.call.side_effect = hifuu.Unavailable()
        for _ in range(tui.MAX_RETRIES + 1):
            app.next_line = 0
            app.advance_night()
            app.pending.exception(timeout=3)
            app.advance_night()
        self.assertFalse(app.playing)
        self.assertIn("503", app.notice)
        self.assertEqual(app.input.value, "星图")
        self.assertFalse(app.rows)
        self.assertEqual(len({str(c) for c in app.backend.call.call_args_list}), 1)
        app.advance_night()
        self.assertEqual(app.backend.call.call_count, tui.MAX_RETRIES+1)

    def test_private_chat_503_keeps_request_and_draft(self):
        app = self.make_night_ui()
        app.open_session()
        app.target = "renko"
        app.input = tui.Editor("晚安")
        app.draw, app.win = Mock(), Mock()
        app.backend.call.side_effect = [hifuu.Unavailable(), {"reply": "晚安！"}]
        with patch("tui.retry_plan", return_value=(0, "重试")):
            app.send()
        self.assertEqual(app.backend.call.call_args_list[0], app.backend.call.call_args_list[1])
        self.assertEqual(len(app.rows), 1)
        app.input = tui.Editor("明天见")
        app.backend.call.side_effect = hifuu.Unavailable()
        app.win.get_wch.return_value = "\x1b"
        app.send()
        self.assertEqual(app.input.value, "明天见")
        self.assertEqual(app.backend.call.call_count, 3)

    def test_scope(self):
        app = self.club
        app.chat(turn("merry", "私人暗号"))
        app.chat(turn("renko", "独自出发"))
        app.chat(turn("merry", "车站集合", True))
        sid = "a" * 32
        self.assertEqual(len(app.history(sid)), 3)
        self.assertEqual(len(app.history(sid, "merry", True)), 1)
        self.assertEqual(app.history("b" * 32, "renko"), [])
        visible = app.history(sid, "renko")
        payload = hifuu.make_payload("renko", "在哪里", visible)
        messages = payload["contents"]
        self.assertEqual([m["role"] for m in messages], ["user", "model", "user"])
        self.assertNotIn("私人暗号", str(messages))
        self.assertIn("车站集合", messages[-1]["parts"][0]["text"])
        self.assertIn("梅莉", messages[-1]["parts"][0]["text"])
        self.assertEqual(messages[-1]["parts"][-1]["text"], "在哪里")

    def test_limit_and_retry(self):
        data = turn()
        self.assertEqual(self.club.chat(data), self.club.chat(data))
        self.assertEqual(len(self.club.history(data["session"])), 1)
        with self.assertRaises(hifuu.Problem):
            self.club.chat({**data, "text": "不是同一条"})
        for n in range(14):
            self.club.chat(turn(text=str(n)))
        visible = self.club.history(data["session"], "renko")
        self.assertEqual(len(visible), 12)
        self.assertEqual(visible[0]["question"], "2")

    @patch("hifuu.http.client.HTTPSConnection")
    def test_proxy_and_rest(self, connection):
        cfg = hifuu.Settings(key="test-only", proxy_port=7890)
        response = io.BytesIO(json.dumps({"candidates": [{"content": {"parts": [
            {"text": "隐藏", "thought": True}, {"text": "回答"}]}, "finishReason": "STOP"}]}).encode())
        response.status = 200
        client = connection.return_value
        client.getresponse.return_value = response
        self.assertEqual(hifuu.generate(cfg, {"contents": []}), "回答")
        self.assertEqual(connection.call_args.args, ("127.0.0.1", 7890))
        self.assertTrue(connection.call_args.kwargs["context"].check_hostname)
        client.set_tunnel.assert_called_once_with("generativelanguage.googleapis.com", 443)
        args, kwargs = client.request.call_args
        self.assertEqual(args, ("POST", f"/v1beta/models/{cfg.model}:generateContent"))
        self.assertEqual(kwargs["headers"]["x-goog-api-key"], cfg.key)
        self.assertNotIn(cfg.key, str(kwargs["body"]))

    @patch("hifuu.http.client.HTTPSConnection")
    def test_failure_and_storage(self, connection):
        connection.return_value.getresponse.return_value.status = 429
        app = hifuu.Club(hifuu.Settings(key="test-only"), self.path)
        self.club.chat(turn())
        with self.assertRaisesRegex(hifuu.Problem, "429"):
            app.chat(turn())
        connection.return_value.set_tunnel.assert_not_called()
        self.assertFalse(app.sessions()["sessions"])
        self.assertEqual(len(self.club.sessions()["sessions"]), 1)

    def test_check_ssh_does_not_deploy(self):
        remote = "hifuu@10.1.2.3"
        with patch("sys.argv", ["deploy.py", remote, "--check-ssh"]), \
             patch("deploy.bundle") as pack, \
             patch("deploy.subprocess.call", return_value=0) as ssh:
            self.assertEqual(deploy.main(), 0)
            pack.assert_not_called()
            ssh.assert_called_once_with([*deploy.SSH, "-T", remote, deploy.LOGIN_CHECK])
            self.assertNotIn("tar ", deploy.LOGIN_CHECK)

    def test_package(self):
        with tarfile.open(fileobj=io.BytesIO(deploy.bundle())) as bundle:
            has_core = (hifuu.HERE / setup_proxy.NAME).is_file()
            self.assertEqual(len(bundle.getnames()), 12 + int(has_core))
            self.assertIn("server/terminal_link.py", bundle.getnames())
            self.assertIn("server/clash.py", bundle.getnames())
            self.assertIn("server/tui.py", bundle.getnames())
            self.assertFalse(any(n.endswith((".rar", "/config.ini", ".sqlite3")) for n in bundle.getnames()))
            bundle.extractall(self.path, filter="data")
        with patch.object(hifuu, "CARDS", self.path / hifuu.CARDS.name):
            for which in hifuu.FILES:
                self.assertTrue(hifuu.card(which))
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(hifuu.Settings.load(self.path / "server/config.example.ini"), hifuu.Settings())

    def test_settings(self):
        path = self.path / "config.ini"
        path.write_text("[other]\nkeep=yes\n", encoding="utf-8")
        cfg = hifuu.Settings("dummy-file-key", "demo-model", 7890)
        cfg.save(path)
        with patch.dict("os.environ", {"GEMINI_API_KEY": "dummy-env-key"}):
            self.assertEqual(hifuu.Settings.load(path).key, "dummy-env-key")
            self.assertEqual(hifuu.Settings.load(path, use_env=False), cfg)
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertIn("[other]", path.read_text(encoding="utf-8"))
        for invalid in (hifuu.Settings(proxy_port=65536), hifuu.Settings(model="bad/name"),
                        hifuu.Settings(key="bad\nkey")):
            with self.assertRaises(hifuu.Problem):
                invalid.save(path)
        self.assertEqual(hifuu.Settings.load(path, use_env=False), cfg)
        hifuu.Settings().save(path)
        self.assertFalse(hifuu.Settings.load(path, use_env=False).key)

    def test_unicode(self):
        self.assertEqual(list(tui.wrap("莲子A\nB梅莉", 4)), ["莲子", "A", "B梅", "莉"])
        self.assertEqual(tui.Editor("key-secret").visible(5, True), ("****", 4))
        self.assertEqual(tui.Editor("hello梅莉").visible(5), ("梅莉", 4))
        self.assertNotIn("\x1b", tui.clean("\x1b[2J"))

    def test_editor_wrap(self):
        editor = tui.Editor("一二三四五")
        self.assertEqual(tui.editor_lines(editor, 4, 2), (["三四", "五"], 1, 2))
        editor.pos = 1
        self.assertEqual(tui.editor_lines(editor, 4, 2), (["一二", "三四"], 0, 2))
        self.assertEqual(tui.editor_lines(tui.Editor("满行"), 4, 2), (["满行", ""], 1, 0))

    def test_windows_console_events(self):
        def key(char, vk=0):
            r = win_terminal._Record()
            r.kind = 1
            r.event.key = win_terminal._Key(True, 1, vk, 0, char, 0)
            return r

        wheel = win_terminal._Record()
        wheel.kind = 2
        wheel.event.mouse = win_terminal._Mouse(13, 9, 120 << 16, 0, 4)
        events = iter([key("梅"), key("\ud83c"), key("\udf19"), key("\0", 38), wheel, key("\x03")])
        window = win_terminal.Window(lambda: next(events))
        self.assertEqual(window.get_wch(), "梅")
        self.assertEqual(window.get_wch(), "🌙")
        self.assertEqual(window.get_wch(), win_terminal.KEY_UP)
        self.assertEqual(window.get_wch(), win_terminal.KEY_MOUSE)
        self.assertEqual(win_terminal.getmouse(), (0, 13, 9, 0, win_terminal.BUTTON4_PRESSED))
        with self.assertRaises(KeyboardInterrupt):
            window.get_wch()

    def test_terminal_link(self):
        # 模拟服务器家目录，不能读写开发机的真实密钥。
        env = dict(os.environ, HOME=str(self.path), USERPROFILE=str(self.path))
        env.pop("GEMINI_API_KEY", None)
        cfg = self.path / ".config/hifuu/config.ini"
        hifuu.Settings("test-secret", "old").save(cfg)
        command = [sys.executable, "-B", "-X", "utf8", str(hifuu.HERE / "terminal_link.py")]
        with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf-8") as proc:
            link = terminal_link.Remote(proc)
            status = link.call("status")
            settings = link.call("settings")
            self.assertTrue(settings["has_key"])
            self.assertNotIn("test-secret", str([settings, status]))
            link.call("save", key=None, model="new", port=0)
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=5), 0)
        self.assertEqual(hifuu.Settings.load(cfg, use_env=False), hifuu.Settings("test-secret", "new"))
        with subprocess.Popen(command + ["--demo"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf-8") as proc:
            link = terminal_link.Remote(proc)
            self.assertFalse(link.call("status")["online"])
            with self.assertRaises(hifuu.Problem):
                link.call("settings")
            request = turn("merry", "梅莉，\n晚安！")
            reply = link.call("chat", **request)
            self.assertIn("梅莉", reply["reply"])
            self.assertEqual(link.call("history", session=request["session"])[0]["question"], request["text"])
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=5), 0)

    @unittest.skipUnless(os.name == "posix", "Linux flock")
    def test_terminal_and_web(self):
        other = hifuu.Club(hifuu.Settings(), self.path)
        with other.generating():
            with self.assertRaises(hifuu.Problem) as error:
                self.club.chat(turn())
            self.assertEqual(error.exception.code, 409)
        self.club.chat(turn())
        self.assertEqual(other.history("a" * 32), self.club.history("a" * 32))


if __name__ == "__main__":
    unittest.main()

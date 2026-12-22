"""Ubuntu 可选的集成测试。用临时 HOME 和独立 tmux 套接字，不访问网络。"""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import deploy
import hifuu
import setup_proxy


@unittest.skipUnless(os.name == "posix", "需要 Linux 伪终端")
class RedrawTest(unittest.TestCase):
    def test_menu_restores_full_chinese_lines(self):
        # 验证实际传给 SSH 客户端的字节。只检查窗口内存看不出半个汉字被覆盖。
        import select
        import termios

        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        termios.tcsetwinsize(slave, (40, 158))

        def expect(phrase):
            output = bytearray()
            deadline = time.monotonic() + 4
            while phrase.encode() not in output:
                timeout = deadline - time.monotonic()
                if timeout <= 0 or not select.select([master], [], [], timeout)[0]:
                    self.fail(f"终端没有重画 {phrase!r}，收到 {output.decode(errors='replace')!r}")
                output.extend(os.read(master, 8192))
            return output

        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, TERM="xterm-256color", LANG="C.UTF-8")
            with subprocess.Popen([sys.executable, "-B", hifuu.HERE / "tui.py", "--demo"],
                                  stdin=slave, stdout=slave, stderr=slave, env=env) as proc:
                try:
                    hint = "按 Tab 打开菜单，切换角色或继续旧会话。"
                    greeting = "今晚，想和莲子聊点什么？".encode()
                    expect(hint)
                    for key in (b"\r", b"\x1b"):
                        os.write(master, b"\t\x1bOC")  # Tab → 会话
                        expect("最早的记录")
                        os.write(master, key)
                        self.assertIn(greeting, expect(hint))
                    os.write(master, "未发送的草稿".encode())
                    expect("稿")
                    os.write(master, b"\x0c")
                    self.assertIn(greeting, expect("未发送的草稿"))
                finally:
                    proc.terminate()


@unittest.skipUnless(os.name == "posix" and shutil.which("tmux"), "需要 Linux 和 tmux")
class TerminalTest(unittest.TestCase):
    def test_local_input_over_pipe(self):
        # 代替 SSH 的本地管道只记录本测试合成的请求，实际运行客户端和服务端。
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            env = dict(HOME=directory, LANG="C.UTF-8", TERM="xterm-256color",
                       PATH=f"{directory}:/usr/bin:/bin")
            command = ["tmux", "-S", str(home / "tmux.sock"), "-f", "/dev/null"]
            wire = home / "requests"
            ssh = home / "ssh"
            ssh.write_text('#!/bin/bash\ntee "$HOME/requests" | /bin/sh -c "${!#}"\n')
            ssh.chmod(0o700)
            app = home / ".local/share/hifuu/app"
            app.mkdir(parents=True)
            (app / "server").symlink_to(hifuu.HERE)
            (app / hifuu.CARDS.name).symlink_to(hifuu.CARDS)

            def tmux(*args, check=True):
                return subprocess.run(command + list(args), env=env, check=check, text=True,
                                      capture_output=True, timeout=8).stdout

            def wait(needle):
                for _ in range(120):
                    page = tmux("capture-pane", "-p")
                    if needle in page:
                        return page
                    time.sleep(.04)
                self.fail(f"{needle} 未出现\n{page}")

            def requests():
                return [json.loads(line) for line in wire.read_text().splitlines()]

            try:
                tmux("new-session", "-d", "-x", "80", "-y", "22",
                     'exec env TERM=xterm-256color python3 -B "$HOME/.local/share/hifuu/app/server/tui.py"'
                     ' --ssh test@localhost --demo -renko')
                wait("本地输入")
                greeting = "能一起去看星星吗？" * 5
                tmux("send-keys", "-l", greeting+"误")
                tmux("send-keys", "BSpace", "Tab", "Down", "Enter")
                wait("梅莉  /  私聊")
                view = tmux("capture-pane", "-p", "-e")
                self.assertNotIn("48;5;54", view.splitlines()[0])
                self.assertIn("48;5;54", tmux("capture-pane", "-p", "-e", "-S", "4", "-E", "4"))
                self.assertIn("48;5;54", tmux("capture-pane", "-p", "-e", "-S", "18", "-E", "18"))
                self.assertNotIn("误", view)
                self.assertEqual(requests(), [{"action": "status"}])
                tmux("send-keys", "Enter")
                wait("已加载共同经历和梅莉")
                self.assertEqual([r["action"] for r in requests()], ["status", "chat"])
                self.assertEqual(requests()[1]["text"], greeting)
                self.assertEqual(requests()[1]["target"], "merry")
                tmux("send-keys", "Tab", "Right", "Down", "Enter")
                wait("谈话记录")
                tmux("send-keys", "Enter")
                wait("已加载共同经历和梅莉")
                self.assertEqual([r["action"] for r in requests()][2:], ["sessions", "history"])
                tmux("send-keys", "Tab", "Up", "Enter")
                wait("莲子  /  私聊")
                self.assertNotIn("48;5;54", tmux("capture-pane", "-p", "-e"))
                self.assertEqual(len(requests()), 4)
                tmux("send-keys", "-l", "私聊草稿")
                tmux("send-keys", "Tab", "Up", "Enter")
                page = wait("持续长谈")
                self.assertNotIn("私聊草稿", page)
                tmux("send-keys", "Tab", "Right", "Right", "Down", "Enter")
                wait("每次 2 条")
                tmux("send-keys", "-l", "雨天的月亮")
                tmux("send-keys", "Enter")
                wait("请注意额度消耗")
                tmux("send-keys", "Escape")
                wait("已停止，尚无发言")
                self.assertEqual(len(requests()), 4)
                tmux("send-keys", "Enter")
                page = wait("本次长谈结束")
                self.assertIn("莲子  〔离线演示 · 第 1 条〕", page)
                self.assertIn("梅莉  〔离线演示 · 第 2 条〕", page)
                self.assertNotIn("你 〔", page)
                tmux("send-keys", "-l", "不能插话")
                tmux("send-keys", "Escape")
                page = wait("对话保存至")
                files = list((home / ".local/share/hifuu/exports").glob("*.txt"))
                self.assertEqual(len(files), 1)
                self.assertIn(str(files[0]), "".join(line.strip() for line in page.splitlines()))
                self.assertNotIn("私聊草稿", files[0].read_text())
                pair = requests()[4:]
                self.assertEqual([r["action"] for r in pair], ["night", "night"])
                self.assertEqual([r["index"] for r in pair], [0, 1])
                self.assertEqual(pair[0]["topic"], "雨天的月亮")
                self.assertNotIn("topic", pair[1])
                self.assertNotIn("不能插话", str(pair))
                tmux("send-keys", "Tab", "Down", "Enter")
                wait("私聊草稿")
                tmux("send-keys", "Tab", "Right", "Down", "Enter")
                wait("〔长谈〕雨天的月亮")
                tmux("send-keys", "Enter")
                wait("已说 2 条")
                tmux("send-keys", "Enter")
                wait("本次长谈结束")
                self.assertEqual([r["index"] for r in requests() if r["action"] == "night"], list(range(4)))
                tmux("send-keys", "Tab", "Right", "Right", "Up", "Enter")
                wait("持续长谈")
                tmux("send-keys", "Enter")
                wait("请注意额度消耗")
                wait("已说 7 条")
                tmux("send-keys", "Space")
                wait("长谈已暂停")
                count = len(requests())
                time.sleep(.7)
                self.assertEqual(len(requests()), count)
                tmux("send-keys", "Space")
                wait("已说 8 条")
                tmux("send-keys", "C-c")
            finally:
                tmux("kill-server", check=False)

    def test_ssh_workflow(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            env = dict(HOME=directory, LANG="C.UTF-8", TERM="xterm-256color",
                       PATH=f"{home}/.local/bin:/usr/bin:/bin")
            command = ["tmux", "-S", str(home / "tmux.sock"), "-f", "/dev/null"]

            def tmux(*args, check=True):
                return subprocess.run(command + list(args), env=env, check=check, text=True,
                                      capture_output=True, timeout=8).stdout

            def keys(*args):
                tmux("send-keys", *args)

            def screen(needle, window=None):
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    page = tmux("capture-pane", "-p", *(["-t", window] if window else []))
                    if needle in page:
                        return page
                    time.sleep(.04)
                self.fail(f"没有找到 {needle!r}，终端内容为\n{page}")

            def install():
                subprocess.run(["/bin/sh", "-c", deploy.INSTALL], env=env,
                               input=deploy.bundle(), check=True, timeout=15)

            install()
            try:
                tmux("new-session", "-d", "-x", "92", "-y", "24", "hifuu -renko")
                screen("尚未配置内置订阅")
                keys("Enter")
                screen("粘贴 HTTPS 链接")
                keys("-l", "https://example.invalid/secret-token")
                self.assertNotIn("secret-token", screen("********"))
                keys("Enter")
                screen("将联网下载订阅")
                keys("Enter")
                screen("尚未配置内置订阅")
                keys("Escape")
                screen("莲子  /  私聊")
                keys("-l", "你好，莲子")
                screen("你好，莲子")
                keys("Enter")
                screen("已加载共同经历和莲子")
                keys("Tab")
                screen("│ * 莲子")
                keys("Down", "Enter")
                screen("梅莉  /  私聊")
                keys("Tab", "Right", "Right", "Down", "Enter")
                screen("本轮两人可见")
                keys("-l", "一起去京都")
                keys("Enter")
                screen("已加载共同经历和梅莉")
                keys("C-n")
                screen("新会话")
                keys("Tab", "Right", "Down", "Enter")
                screen("谈话记录")
                keys("Enter")
                screen("一起去京都")
                for n in range(8):
                    keys("-l", f"去看星星 {n}")
                    keys("Enter")
                screen("去看星星 7")
                keys("-l", "还没发的中文草稿")
                keys("Up")
                page = screen("距底部 1 行")
                self.assertIn("还没发的中文草稿", page)
                keys("PageUp", "PageUp")
                page = screen("你好，莲子")
                self.assertIn("还没发的中文草稿", page)
                self.assertIn("秘封俱乐部", page.splitlines()[0])
                keys("C-t")
                screen("去看星星 7")
                keys("Tab", "Right", "Right", "Right")
                screen("Clash 订阅与节点")
                keys("Escape")
                screen("还没发的中文草稿")
                keys("C-g")
                screen("Gemini 设置")
                keys("Enter")
                screen("输入新密钥")
                keys("-l", "test-key")
                self.assertNotIn("test-key", screen("********"))
                keys("Enter", "Down", "Enter", "C-u")
                keys("-l", "mock-model")
                keys("Enter", "Down", "Enter", "C-u", "7", "8", "9", "0", "Enter")
                screen("7890")
                keys("Down", "Down", "Down", "Enter")
                screen("mock-model")
                config = home / ".config/hifuu/config.ini"
                self.assertEqual(hifuu.Settings.load(config, use_env=False),
                                 hifuu.Settings("test-key", "mock-model", 7890))
                install()
                self.assertEqual(hifuu.Settings.load(config, use_env=False).key, "test-key")
                tmux("respawn-pane", "-k", "hifuu -merry --demo")
                screen("梅莉  /  私聊")
                tmux("resize-window", "-x", "55", "-y", "15")
                screen("离线联调")
                keys("C-g")
                screen("去掉该参数")
                if not (setup_proxy.HERE / setup_proxy.NAME).exists():
                    return
                # 从本地导入假节点，验证两个不同终端的进程和监听端口相互独立。
                fixture = home / "nodes.yaml"
                fixture.write_text("proxies:\n  - {name: One, type: http, server: 127.0.0.1, port: 1}\n"
                                   "  - {name: Two, type: http, server: 127.0.0.1, port: 2}\n")
                tmux("resize-window", "-x", "92", "-y", "24")
                tmux("respawn-pane", "-k", "exec hifuu -renko")
                screen("沿用外部代理端口 7890")
                keys("Down", "Enter")
                screen("节点文件")
                keys("-l", str(fixture))
                keys("Enter")
                screen("将导入文件")
                keys("Down", "Enter")
                screen("共 2 个节点")
                profile = home / ".config/hifuu/tui-clash.json"
                self.assertEqual(profile.stat().st_mode & 0o777, 0o600)
                keys("C-p")
                first = int(re.search(r"127\.0\.0\.1:(\d+)", screen("切换节点"))[1])
                keys("Down", "Down", "Enter")
                screen("选择节点")
                keys("Down", "Enter")
                screen("已切换节点")
                self.assertIn('"selected": "Two"', profile.read_text())
                original = tmux("display-message", "-p", "#{pane_id}").strip()
                second = tmux("new-window", "-P", "-F", "#{pane_id}", "exec hifuu -merry").strip()
                screen("梅莉  /  私聊  /  Clash 已开", second)
                tmux("send-keys", "-t", second, "C-p")
                other = int(re.search(r"127\.0\.0\.1:(\d+)", screen("切换节点", second))[1])
                self.assertNotEqual(first, other)

                def listening(port):
                    with socket.socket() as conn:
                        conn.settimeout(.2)
                        return conn.connect_ex(("127.0.0.1", port)) == 0

                def closed(port):
                    for _ in range(80):
                        if not listening(port):
                            return
                        time.sleep(.05)
                    self.fail("关闭终端后代理仍然在监听")

                self.assertTrue(listening(first) and listening(other))
                pid = int(tmux("display-message", "-p", "-t", second, "#{pane_pid}"))
                os.kill(pid, signal.SIGHUP)
                closed(other)
                self.assertTrue(listening(first))
                tmux("send-keys", "-t", original, "C-c")
                closed(first)
                # 模拟 Windows 经 SSH 传入数据。失败不改旧配置，新订阅保留仍存在的选择。
                baseline = profile.read_bytes()
                packet = setup_proxy.tui_package(fixture.read_bytes().replace(b"One", b"New"))
                def remote_import(data):
                    return subprocess.run(["/bin/sh", "-c", setup_proxy.TUI_IMPORT],
                                          input=data, env=env, timeout=15, capture_output=True)
                self.assertNotEqual(remote_import(packet[:-1]).returncode, 0)
                self.assertEqual(profile.read_bytes(), baseline)
                result = remote_import(packet)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("New", profile.read_text())
                self.assertIn('"selected": "Two"', profile.read_text())
                self.assertFalse((home / ".config/systemd/user/hifuu-proxy.service").exists())
                self.assertFalse(list((home / ".local/share/hifuu").glob("hifuu-*")))
            finally:
                tmux("kill-server", check=False)


if __name__ == "__main__":
    unittest.main()

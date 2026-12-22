"""终端的服务器操作。既可在当前进程调用，也可经一条 SSH 标准输入输出连接调用。"""
from contextlib import contextmanager
import json
import os
import re
import sqlite3
import subprocess
import sys

import clash
import hifuu


class Backend:
    def __init__(self, demo):
        self.cfg = hifuu.Settings() if demo else hifuu.Settings.load()
        self.club = hifuu.Club(self.cfg)
        self.proxy = None if demo else clash.Session()

    def close(self):
        if self.proxy:
            self.proxy.close()

    def status(self):
        p = self.proxy
        return dict(online=bool(self.cfg.key), model=self.cfg.model, port=self.cfg.proxy_port,
                    required=bool(p and p.required), running=bool(p and p.running))

    def call(self, action, **args):
        if action == "status":
            return self.status()
        if action == "sessions":
            return self.club.sessions(include_nights=args.get("include_nights", False))["sessions"]
        if action == "history":
            return self.club.history(args["session"])
        if action in ("chat", "night"):
            self.club.cfg = self.proxy.route(self.cfg) if self.proxy else self.cfg
            if action == "night":
                return self.club.night_step(**args)
            return self.club.chat(args)
        if self.proxy is None:
            raise hifuu.Problem("离线演示不允许访问设置或订阅。")

        if action == "settings":
            cfg = hifuu.Settings.load(use_env=False)
            # 永远不把已保存的密钥或环境变量值发给前端。
            return dict(has_key=bool(cfg.key), model=cfg.model, port=cfg.proxy_port,
                        env="GEMINI_API_KEY" in os.environ)
        if action in ("probe", "save"):
            key = args["key"]
            if key is None:
                key = hifuu.Settings.load(use_env=False).key
            draft = hifuu.Settings.validated(key, args["model"], args["port"])
            if action == "probe":
                hifuu.probe(self.proxy.route(draft))
                return
            draft.save()
            self.cfg = hifuu.Settings.load()
            self.club = hifuu.Club(self.cfg)
            return self.status()

        p = self.proxy
        if action == "nodes":
            return dict(old=clash.OLD_NODES.is_file(), names=p.core.names if p.running else [],
                        selected=p.core.selected if p.running else "", port=p.core.port if p.running else 0)
        if action == "restore":
            p.restore()
        elif action == "select":
            p.select(args["name"])
        elif action == "forget":
            p.forget()
        elif action == "install":
            source = args["source"]
            value = str(clash.OLD_NODES) if source == "old" else args["value"]
            p.install(clash.read_nodes(value, source == "url"))
        else:
            raise hifuu.Problem("未知终端操作。")
        return dict(self.status(), count=len(p.core.names) if p.running else 0)


def serve(demo):
    """仅通过 SSH 的管道通信，不在服务器监听端口。"""
    backend = Backend(demo)
    try:
        for line in sys.stdin:
            try:
                request = json.loads(line)
                result = {"data": backend.call(**request)}
            except hifuu.Unavailable as exc:
                result = {"error": str(exc), "upstream_status": 503, "retry_after": exc.retry_after}
            except (hifuu.Problem, clash.ProxyError) as exc:
                result = {"error": str(exc)}
            except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
                result = {"error": "服务器处理失败，请检查配置、权限和程序版本。"}
            print(json.dumps(result, ensure_ascii=False), flush=True)
    finally:
        backend.close()


class Disconnected(Exception):
    pass


class Remote:
    def __init__(self, proc):
        self.proc = proc

    def call(self, action, **args):
        packet = json.dumps(dict(action=action, **args), ensure_ascii=False)
        try:
            self.proc.stdin.write(packet + "\n")
            self.proc.stdin.flush()
            response = json.loads(self.proc.stdout.readline())
            if response.get("upstream_status") == 503:
                raise hifuu.Unavailable(response.get("retry_after", 0))
            if "error" in response:
                raise hifuu.Problem(response["error"])
            return response["data"]
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            raise Disconnected("SSH 已断开或协议不匹配。请检查服务器版本，重连后先查看会话，避免重复发送。") from None


@contextmanager
def connect(destination, demo):
    if not destination:
        backend = Backend(demo)
        try:
            yield backend
        finally:
            backend.close()
        return
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]*", destination):
        raise hifuu.Problem("请使用 SSH 主机别名或 用户名@服务器地址。")
    command = 'exec /usr/bin/python3 -B -X utf8 "$HOME/.local/share/hifuu/app/server/terminal_link.py"'
    if demo:
        command += " --demo"
    with subprocess.Popen(["ssh", "-T", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15",
                           "-o", "ServerAliveCountMax=3", destination, command],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          encoding="utf-8") as proc:
        try:
            yield Remote(proc)
        finally:
            # EOF 让远端正常清理本次终端的代理。不要在异常时自动重发聊天。
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    if sys.stdin.isatty():
        sys.exit("请通过 tui.py --ssh 启动本地终端。")
    try:
        serve("--demo" in sys.argv)
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    except (OSError, sqlite3.Error, hifuu.Problem):
        sys.exit("服务器无法打开配置或会话库。")

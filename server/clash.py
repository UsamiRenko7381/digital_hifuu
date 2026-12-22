"""仅用于当前 Linux 终端的 Mihomo 子进程，不控制系统已有的代理。"""
import ctypes
from dataclasses import replace
import gzip
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile
import time

import hifuu
from setup_proxy import MAX_SIZE, ProxyError, download, kernel, nodes


PROFILE = hifuu.CONFIG.parent / "tui-clash.json"
OLD_NODES = hifuu.CONFIG.parent / "mihomo/nodes.yaml"

# 使用本地文件型节点集合。没有定时更新、测速或 TCP 管理面板。
TEMPLATE = """\
mixed-port: {port}
allow-lan: false
bind-address: 127.0.0.1
external-controller-unix: {controller}
log-level: silent
mode: rule
profile:
  store-selected: false
proxy-providers:
  nodes:
    type: file
    path: ./nodes.yaml
proxy-groups:
  - name: Hifuu
    type: select
    use: [nodes]
    empty-fallback: REJECT
rules:
  - DOMAIN,{host},Hifuu
  - MATCH,REJECT
"""


def read_nodes(value, remote):
    if remote:
        if not value.lower().startswith("https://"):
            raise ProxyError("订阅地址需要以 https:// 开头。")
        raw = download(value, MAX_SIZE, timeout=15)
    else:
        path = Path(value).expanduser()
        if not path.is_file():
            raise ProxyError("找不到节点文件，请输入服务器上的文件路径。")
        with path.open("rb") as src:
            raw = src.read(MAX_SIZE + 1)
    try:
        return nodes(raw).decode("utf-8")
    except UnicodeError:
        raise ProxyError("无法读取节点，请检查订阅格式。") from None


class Core:
    """一个内核实例只属于创建它的终端。"""

    def __init__(self, data):
        self.data = data
        self.temp = None
        self.process = None
        self.names = []
        self.selected = ""

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def close(self):
        if self.alive():
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.temp:
            self.temp.cleanup()
            self.temp = None

    def api(self, path, body=None):
        conn = http.client.HTTPConnection("localhost", timeout=1)
        try:
            conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            conn.sock.settimeout(1)
            conn.sock.connect(str(self.controller))
            conn.request("GET" if body is None else "PUT", path,
                         body=None if body is None else json.dumps(body).encode(),
                         headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status not in (200, 204):
                raise ProxyError("内核未接受节点配置。")
            if body is None:
                return json.load(response)
        except (OSError, http.client.HTTPException, ValueError):
            raise ProxyError("无法连接到本次终端的 Clash 内核。") from None
        finally:
            conn.close()

    def select(self, name):
        if name not in self.names:
            raise ProxyError("选定的节点不存在。")
        self.api("/proxies/Hifuu", {"name": name})
        self.selected = name

    def start(self, previous=""):
        packed = kernel(local_only=True)
        self.temp = tempfile.TemporaryDirectory(prefix="hifuu-", dir=hifuu.DATA)
        root = Path(self.temp.name)
        self.controller = root / "control.sock"
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            self.port = reserve.getsockname()[1]
        binary = root / "mihomo"
        binary.write_bytes(gzip.decompress(packed))
        binary.chmod(0o700)
        (root / "nodes.yaml").write_text(self.data, encoding="utf-8")
        (root / "config.yaml").write_text(TEMPLATE.format(
            port=self.port, host=hifuu.HOST, controller=json.dumps(str(self.controller))
        ), encoding="utf-8")

        # 即使父进程被强制终止，Linux 也会给这个子进程发送 SIGTERM。
        parent = os.getpid()
        prctl = ctypes.CDLL(None).prctl

        def tie_to_parent():
            if prctl(1, signal.SIGTERM, 0, 0, 0) != 0 or os.getppid() != parent:
                os._exit(1)

        self.process = subprocess.Popen(
            [binary, "-d", root], cwd=root, preexec_fn=tie_to_parent, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={"HOME": str(root), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
        deadline = time.monotonic() + 5
        loaded = False
        while self.alive() and time.monotonic() < deadline:
            try:
                if self.controller.exists():
                    group = self.api("/proxies/Hifuu")
                    loaded = True
                    self.names = [s for s in group["all"] if s not in ("REJECT", "DIRECT", "COMPATIBLE")]
                    if self.names:
                        self.select(previous if previous in self.names else self.names[0])
                        with socket.create_connection(("127.0.0.1", self.port), timeout=.4):
                            return
            except (OSError, ProxyError):
                pass
            time.sleep(.05)
        if not self.alive():
            raise ProxyError("Clash 内核提前退出，请检查内核版本和运行权限。")
        if loaded and not self.names:
            raise ProxyError("Clash 未加载到有效节点，请检查订阅格式及协议。")
        raise ProxyError("Clash 就绪超时，请检查内核和本机端口。")


class Session:
    def __init__(self, path=PROFILE):
        self.path = path
        self.core = None
        self.required = path.exists()

    @property
    def running(self):
        return self.core is not None and self.core.alive()

    def close(self):
        if self.core:
            self.core.close()
            self.core = None

    def forget(self):
        self.path.unlink(missing_ok=True)
        self.required = False
        self.close()

    def save(self, core):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = tempfile.NamedTemporaryFile("w", dir=self.path.parent, encoding="utf-8", delete=False)
        try:
            with temp:
                json.dump({"nodes": core.data, "selected": core.selected}, temp, ensure_ascii=False)
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp.name, self.path)
        finally:
            Path(temp.name).unlink(missing_ok=True)

    def restore(self):
        try:
            profile = json.loads(self.path.read_text(encoding="utf-8"))
            data = profile["nodes"]
            if not isinstance(data, str) or not data:
                raise ValueError()
            self.install(data, profile["selected"], save=False)
        except (KeyError, TypeError, ValueError, OSError):
            raise ProxyError("订阅存档无法读取，请重新导入。") from None

    def install(self, data, previous="", *, save=True):
        candidate = Core(data)
        try:
            candidate.start(previous)
            if save:
                self.save(candidate)
        except BaseException:
            candidate.close()
            raise
        old, self.core = self.core, candidate
        self.required = True
        if old:
            old.close()

    def select(self, name):
        old = self.core.selected
        self.core.select(name)
        try:
            self.save(self.core)
        except OSError:
            self.core.select(old)
            raise

    def route(self, cfg):
        if not self.required or not cfg.key:
            return cfg
        if not self.running:
            raise hifuu.Problem("内置 Clash 已停止，本次未直连。按 Ctrl+P 重试。")
        return replace(cfg, proxy_port=self.core.port)

"""临时代理测试。仅使用本机模拟节点，不传入真实订阅。"""
import base64
import contextlib
import gzip
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
from pathlib import Path
import platform
import socket
import ssl
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import clash
import hifuu
import setup_proxy


class ProxyTests(unittest.TestCase):
    @patch("setup_proxy.build_opener")
    def test_download_errors(self, opener):
        url = "https://example.invalid/download?token=never-print-me"
        for failure, expected in [
            (HTTPError(url, 403, url, {}, None), "HTTP 403"),
            (URLError(socket.gaierror(url)), "DNS"),
            (URLError(ssl.SSLCertVerificationError(url)), "证书"),
            (TimeoutError(url), "超时"),
            (ConnectionRefusedError(url), "拒绝"),
            (ValueError(url), "格式"),
        ]:
            opener.return_value.open.side_effect = failure
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), self.assertRaisesRegex(setup_proxy.ProxyError, expected) as result:
                setup_proxy.download(url, 1024)
            if isinstance(failure, HTTPError):
                self.assertTrue(failure.closed)
            self.assertNotIn("never-print-me", stderr.getvalue())
            self.assertNotIn("never-print-me", str(result.exception))
            self.assertNotIn("example.invalid", str(result.exception))
        opener.return_value.open.side_effect = None
        response = opener.return_value.open.return_value.__enter__.return_value
        response.headers = {"Content-Length": "900"}
        response.read.return_value = b"truncated"
        with self.assertRaisesRegex(setup_proxy.ProxyError, "不完整"):
            setup_proxy.download(url, 1024)

    def test_import_formats(self):
        data = b"proxies:\n  - {name: local, type: http, server: 127.0.0.1, port: 1}"
        for raw in (data, base64.b64encode(data), gzip.compress(data)):
            self.assertEqual(setup_proxy.tui_package(raw), len(data).to_bytes(4, "big") + data)
        for payload, hint in [(b"proxies: []", "为空"), (b"<!doctype html><html>", "网页"),
                              (b"proxy-providers:\n", "引用"), (b"\x1f\x8b\xad", "损坏")]:
            with self.assertRaisesRegex(setup_proxy.ProxyError, hint):
                setup_proxy.tui_package(payload)

    def test_import_and_rollback(self):
        url = "https://example.invalid/token"
        fixture = b"proxies:\n  - {type: http, name: test, server: 127.0.0.1, port: 1}"
        with patch("clash.download", return_value=fixture) as request:
            with self.assertRaises(clash.ProxyError):
                clash.read_nodes("http://example.invalid", True)
            request.assert_not_called()
            data = clash.read_nodes(url, True)
            request.assert_called_once_with(url, setup_proxy.MAX_SIZE, timeout=15)
        with tempfile.TemporaryDirectory() as folder, patch("clash.Core") as factory:
            path = Path(folder) / "profile.json"
            session = clash.Session(path)
            current = factory.return_value
            current.data, current.selected, current.port = data, "test", 30001
            session.install(data)
            saved = path.read_bytes()
            self.assertNotIn(url.encode(), saved)
            original = hifuu.Settings("dummy", proxy_port=17890)
            self.assertEqual(session.route(original).proxy_port, 30001)
            factory.reset_mock(return_value=True)
            bad = factory.return_value
            bad.start.side_effect = clash.ProxyError("invalid")
            with self.assertRaises(clash.ProxyError):
                session.install("broken")
            bad.close.assert_called_once()
            self.assertIs(session.core, current)
            current.close.assert_not_called()
            self.assertEqual(path.read_bytes(), saved)
            current.alive.return_value = False
            with self.assertRaises(hifuu.Problem):
                session.route(original)
            session.forget()
            self.assertFalse(path.exists())
            self.assertEqual(session.route(original), original)

    def test_inputs(self):
        link = b"ss://placeholder@127.0.0.1:12345"
        self.assertEqual(setup_proxy.nodes(base64.b64encode(link)), link)
        self.assertEqual(setup_proxy.nodes(link), link)
        for payload in [b"", b"<html>denied</html>", b"proxy-providers:\n  remote:\n",
                        b"https://example.com/not-a-node"]:
            with self.assertRaises(setup_proxy.ProxyError):
                setup_proxy.nodes(payload)

    @unittest.skipUnless(platform.system() == "Linux" and platform.machine() == "x86_64"
                         and (setup_proxy.HERE / setup_proxy.NAME).is_file(),
                         "需要 Linux amd64 和已下载的内核")
    def test_offline_core(self):
        subprocess.run(["/bin/sh", "-n"], input=setup_proxy.INSTALL.encode(), check=True)

        class MockNode(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_CONNECT(self):
                self.send_response(200)
                self.end_headers()

            def do_GET(self):
                self.send_response(204)
                self.send_header("X-Test-Proxy", "hifuu")
                self.end_headers()

            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), MockNode) as node:
            node.daemon_threads = True
            threading.Thread(target=node.serve_forever, daemon=True).start()
            provider = (f"proxies:\n  - name: local-test\n    type: http\n"
                        f"    server: 127.0.0.1\n    port: {node.server_port}\n").encode()
            root = Path(folder)
            with patch.object(hifuu, "DATA", root):
                session = clash.Session(root / "session.json")
                try:
                    session.install(provider.decode())
                    conn = http.client.HTTPConnection("127.0.0.1", session.core.port, timeout=2)
                    conn.set_tunnel(hifuu.HOST, 443)
                    try:
                        conn.request("GET", "/offline-check")
                        self.assertEqual(conn.getresponse().getheader("X-Test-Proxy"), "hifuu")
                    finally:
                        conn.close()
                    other = http.client.HTTPConnection("127.0.0.1", session.core.port, timeout=2)
                    other.set_tunnel("example.invalid", 443)
                    try:
                        with self.assertRaises((OSError, http.client.HTTPException)):
                            other.request("GET", "/blocked")
                            other.getresponse()
                    finally:
                        other.close()
                finally:
                    session.close()
            pack = setup_proxy.package(provider)
            with tarfile.open(fileobj=io.BytesIO(pack)) as archive:
                archive.extractall(folder, filter="data")
            binary = root / "mihomo"
            binary.write_bytes(gzip.decompress((root / "mihomo.gz").read_bytes()))
            binary.chmod(0o700)
            subprocess.run([binary, "-t", "-d", root], timeout=10, check=True)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            config = root / "config.yaml"
            text = config.read_text(encoding="utf-8").replace("mixed-port: 7890", f"mixed-port: {port}")
            text = text.replace("https://www.gstatic.com/generate_204", "http://127.0.0.1/test")
            config.write_text(text, encoding="utf-8")
            proc = subprocess.Popen([binary, "-d", root], cwd=root)
            try:
                for _ in range(10):
                    self.assertIsNone(proc.poll())
                    client = http.client.HTTPConnection("127.0.0.1", port, timeout=0.8)
                    try:
                        client.set_tunnel("127.0.0.1", 1)
                        client.request("GET", "/offline-check")
                        response = client.getresponse()
                        if response.getheader("X-Test-Proxy") == "hifuu":
                            return
                    except (OSError, http.client.HTTPException):
                        pass
                    finally:
                        client.close()
                    time.sleep(0.05)
                self.fail("请求未到达本机模拟节点")
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                node.shutdown()


if __name__ == "__main__":
    unittest.main()

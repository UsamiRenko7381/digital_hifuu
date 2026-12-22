"""在 Windows 下载订阅并通过 SSH 安装无界面的 Linux Mihomo。"""
import argparse
import base64
import binascii
import errno
import getpass
import gzip
import hashlib
import http.client
import io
import ipaddress
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import tarfile
import zlib
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, HTTPRedirectHandler, build_opener


HERE = Path(__file__).resolve().parent
VERSION = "1.19.35"
NAME = f"mihomo-linux-amd64-compatible-v{VERSION}.gz"
URL = f"https://github.com/MetaCubeX/mihomo/releases/download/v{VERSION}/{NAME}"
SHA256 = "798912cbd19709af3851cfa774870c60750f6475d78dbf3379b56c68cd81ed6f"
MAX_SIZE = 8 * 1024 * 1024


class ProxyError(Exception):
    """可在终端直接展示，不能包含订阅凭据。"""


class HTTPSOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ProxyError("下载失败：重定向目标不是 HTTPS。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_error(exc):
    # 只返回已知原因，不打印原异常、响应正文、域名或订阅路径。
    if isinstance(exc, HTTPError):
        reason = {
            400: "请检查链接是否完整", 401: "请检查订阅凭据",
            403: "服务拒绝本次下载，请检查订阅权限",
            404: "未找到订阅，请检查链接", 410: "资源已失效",
            429: "请求过于频繁，请稍后再试",
        }.get(exc.code, "请检查下载服务状态")
        return f"HTTP {exc.code}，{reason}。"
    if isinstance(exc, URLError):
        exc = exc.reason
    if isinstance(exc, socket.gaierror):
        return "DNS 解析失败，请检查网络或域名。"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "TLS 证书验证失败，请检查系统时间和 CA。"
    if isinstance(exc, ssl.SSLError):
        return "TLS 握手失败。"
    if isinstance(exc, TimeoutError):
        return "连接或读取超时。"
    if isinstance(exc, ConnectionRefusedError):
        return "连接被拒绝。"
    if isinstance(exc, (ConnectionError, http.client.IncompleteRead)):
        return "连接中断或响应不完整。"
    if isinstance(exc, OSError) and exc.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH):
        return "网络或目标主机不可达。"
    if isinstance(exc, (ValueError, http.client.InvalidURL)):
        return "HTTPS 链接格式错误，请检查是否有空格或多余字符。"
    return "未收到有效响应，可改用本地文件。"


def download(url, limit, timeout=45):
    url = url.strip()
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or any(c.isspace() for c in url):
            raise ValueError()
        req = Request(url, headers={"User-Agent": f"mihomo/{VERSION}", "Accept-Encoding": "identity"})
        with build_opener(HTTPSOnly).open(req, timeout=timeout) as response:
            data = response.read(limit + 1)
            length = response.headers.get("Content-Length", "")
            if length.isdecimal() and len(data) < int(length) <= limit:
                raise ProxyError("下载失败：响应不完整，请稍后再试。")
    except ProxyError:
        raise
    except HTTPError as exc:
        # HTTPError 同时持有响应流，交给垃圾回收可能在 ResourceWarning 中暴露 URL。
        with exc:
            raise ProxyError("下载失败：" + download_error(exc)) from None
    except Exception as exc:
        raise ProxyError("下载失败：" + download_error(exc)) from None
    if not data:
        raise ProxyError("下载失败：服务返回了空内容。")
    if len(data) > limit:
        raise ProxyError(f"下载失败：文件超过 {limit // 1048576} MiB。")
    return data


def kernel(*, local_only=False):
    path = HERE / NAME
    if local_only and not path.is_file():
        raise ProxyError("缺少内核，请从电脑重新部署含内核的版本。")
    data = path.read_bytes() if path.is_file() else download(URL, 64 * 1024 * 1024)
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ProxyError("Mihomo 内核校验失败，请重新下载官方版本。")
    return data


def nodes(data):
    if not 0 < len(data) <= MAX_SIZE:
        raise ProxyError("订阅为空或超过 8 MiB。")
    if data.startswith(b"\x1f\x8b"):
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as src:
                data = src.read(MAX_SIZE + 1)
        except (OSError, EOFError, zlib.error):
            raise ProxyError("格式错误：gzip 订阅损坏。") from None
        if len(data) > MAX_SIZE:
            raise ProxyError("订阅解压后超过 8 MiB。")
    data = data.removeprefix(b"\xef\xbb\xbf").strip()
    if re.match(rb"(?i)<(?:!doctype|html|head|body)", data):
        raise ProxyError("格式错误：返回的是网页，请使用订阅下载链接。")
    if not re.search(rb"(?m)^[a-zA-Z0-9+.-]+://", data) and b":" not in data:
        flat = b"".join(data.split())
        try:
            data = base64.b64decode(flat + b"=" * (-len(flat) % 4), altchars=b"-_", validate=True)
            data = data.removeprefix(b"\xef\xbb\xbf").strip()
        except binascii.Error:
            pass
    if re.search(rb'(?m)^["\x27]?proxies["\x27]?\s*:', data):
        if re.search(rb"(?m)^proxies:\s*\[\s*\]\s*$", data):
            raise ProxyError("格式错误：订阅的节点列表为空。")
        return data
    if re.search(rb"(?m)^proxy-providers\s*:", data):
        raise ProxyError("只有远程节点引用，请导出含 proxies 的文件。")
    if re.search(rb"(?mi)^(?:ss|ssr|vmess|vless|trojan|hysteria2?|hy2|tuic|anytls|socks5?|wireguard|mieru|snell)://", data):
        return data
    raise ProxyError("没有识别到节点，请使用带 proxies 的 YAML 或节点订阅。")


def package(data):
    files = {"mihomo.gz": kernel(), "nodes.yaml": nodes(data),
             "config.yaml": (HERE / "mihomo-local.yaml").read_bytes(),
             "hifuu-proxy.service": (HERE / "hifuu-proxy.service").read_bytes()}
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, content in files.items():
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(content), 0o600
            archive.addfile(entry, io.BytesIO(content))
    return stream.getvalue()


def tui_package(raw):
    data = nodes(raw)
    try:
        data.decode("utf-8")
    except UnicodeError:
        raise ProxyError("节点文件编码错误，请使用 UTF-8。") from None
    # 明确长度，防止 SSH 意外中断时把不完整的订阅存入正式档案。
    return len(data).to_bytes(4, "big") + data


# 兼容已部署的终端版。链接不进入远端命令行，数据只通过 SSH 标准输入传输。
TUI_IMPORT = r"""
set -eu
umask 077
app="$HOME/.local/share/hifuu/app/server"
if [ ! -f "$app/clash.py" ]; then
    echo '服务器缺少内置 Clash 版，请先运行 deploy.py --terminal-only。' >&2
    exit 1
fi
cd "$app"
exec /usr/bin/python3 -B -X utf8 -c '
import sys
import json
from clash import Session, ProxyError, MAX_SIZE
packet = sys.stdin.buffer.read(MAX_SIZE + 5)
if not 4 < len(packet) <= MAX_SIZE + 4 or int.from_bytes(packet[:4], "big") != len(packet) - 4:
    sys.exit("传输不完整，未应用订阅。")
session = Session()
previous = ""
try:
    if session.path.exists():
        try:
            previous = json.loads(session.path.read_text(encoding="utf-8"))["selected"]
        except (ValueError, TypeError, KeyError):
            pass
    session.install(packet[4:].decode("utf-8"), previous)
    print("已验证并保存", len(session.core.names), "个节点。请重新打开 Hifuu 终端。")
except ProxyError as exc:
    sys.exit(str(exc))
except (OSError, ValueError):
    sys.exit("服务器验证或写入失败，请检查内核、目录权限和剩余空间。")
finally:
    session.close()
'
"""


INSTALL = r"""
set -eu
umask 077
test "$(uname -m)" = x86_64 || { echo '需要 Linux x86_64。' >&2; exit 1; }
bin="$HOME/.local/bin/mihomo"
cfg="$HOME/.config/hifuu/mihomo"
unit="$HOME/.config/systemd/user/hifuu-proxy.service"
if [ ! -f "$cfg/.hifuu-managed" ] && { [ -e "$bin" ] || [ -e "$cfg/config.yaml" ] || [ -e "$cfg/nodes.yaml" ] || [ -e "$unit" ]; }; then
    echo '已存在手动安装的 Mihomo 或配置，未覆盖。请参阅 README 第 4 节。' >&2
    exit 1
fi
systemctl --user show-environment >/dev/null
stage=$(mktemp -d "$HOME/.hifuu-proxy.XXXXXXXX")
trap 'rm -r -- "$stage"' EXIT
tar -xf - -C "$stage"
cd "$stage"
echo 'KERNEL_HASH  mihomo.gz' | sha256sum -c -
gzip -dc mihomo.gz > mihomo
chmod 700 mihomo
./mihomo -t -d "$stage" >/dev/null 2>&1 || { echo 'Mihomo 配置检查失败。' >&2; exit 1; }
if [ ! -f "$cfg/.hifuu-managed" ]; then
    python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",7890))' ||
        { echo '本机 7890 端口已被占用，请先检查现有代理。' >&2; exit 1; }
fi
mkdir -p "$HOME/.local/bin" "$cfg" "$HOME/.config/systemd/user"
chmod 700 "$cfg"
touch "$cfg/.hifuu-managed"
install -m 700 mihomo "$bin"
install -m 600 config.yaml nodes.yaml "$cfg/"
install -m 600 hifuu-proxy.service "$unit"
systemctl --user daemon-reload
systemctl --user enable hifuu-proxy.service
systemctl --user restart hifuu-proxy.service
systemctl --user is-active --quiet hifuu-proxy.service
echo '已安装。正在通过本地 7890 端口验证 HTTPS…'
if curl --noproxy '' --proxy http://127.0.0.1:7890 --retry 2 --retry-connrefused --retry-delay 2 --max-time 15 -fsS -o /dev/null https://example.com/; then
    echo '代理测试通过。在 hifuu --config 中将 HTTP 代理端口设为 7890。'
else
    echo '代理已安装但 HTTPS 未通过。请检查节点、DNS 和服务器出站网络。也可将服务器的 17890 端口转发到 Windows 的代理。' >&2
    exit 2
fi
""".replace("KERNEL_HASH", SHA256)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("remote", help="用户名@服务器的 ZeroTier IPv4")
    parser.add_argument("--tui", action="store_true", help="仅更新终端版订阅，不安装、启用或重启常驻服务")
    parser.add_argument("--file", type=Path, help="使用已有的本地订阅文件，跳过链接输入")
    args = parser.parse_args()
    match = re.fullmatch(r"[a-z_][a-z0-9_-]*@([0-9.]+)", args.remote)
    if not match:
        parser.error("请指定 用户名@IPv4")
    try:
        ipaddress.IPv4Address(match[1])
    except ValueError:
        parser.error("IPv4 地址无效。")
    if args.file:
        with args.file.open("rb") as handle:
            data = handle.read(MAX_SIZE + 1)
    else:
        if not sys.stdin.isatty():
            parser.error("请在交互式终端中运行，或指定 --file。")
        data = download(getpass.getpass("粘贴 HTTPS 订阅链接，按回车（不回显）：").strip(), MAX_SIZE)
    if args.tui:
        buf, script = tui_package(data), TUI_IMPORT
        print("订阅格式已识别，正在通过 SSH 导入终端版并验证节点。", flush=True)
    else:
        buf, script = package(data), INSTALL
        print("将通过 SSH 发送内核、服务配置与私密节点文件至", args.remote, flush=True)
    result = subprocess.run(["ssh", "-T", "-o", "ConnectTimeout=25", args.remote, script], input=buf)
    if result.returncode == 255:
        print("SSH 连接中断，无法确认订阅是否已保存。请检查登录和网络。", file=sys.stderr)
    return result.returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ProxyError as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        sys.exit("操作已取消。")
    except OSError:
        sys.exit("请检查本地文件读取权限和 Windows 的 ssh 命令。")

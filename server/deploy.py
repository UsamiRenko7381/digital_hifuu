"""从 Windows 打包选定文件，用系统 OpenSSH 部署到自己的 Ubuntu 用户目录。"""
import argparse
import io
import ipaddress
import re
import subprocess
import sys
import tarfile

import hifuu
import setup_proxy


SSH = ["ssh", "-o", "ConnectTimeout=25", "-o", "ServerAliveInterval=15",
       "-o", "ServerAliveCountMax=4"]
LOGIN_CHECK = r"""
set -eu
printf '[SSH] Login OK: '
id -un
uname -m
/usr/bin/python3 -B -c 'import curses, sqlite3, sys; print("Python", sys.version.split()[0])'
"""


INSTALL = r"""
set -eu
printf '%s\n' '[SSH] Login OK. Preparing upload...'
umask 077
base="$HOME/.local/share/hifuu"
cfg="$HOME/.config/hifuu"
units="$HOME/.config/systemd/user"
cmd="$HOME/.local/bin/hifuu"
mkdir -p "$base" "$cfg" "$HOME/.local/bin"
if [ -e "$cmd" ] || [ -L "$cmd" ]; then
    if [ -L "$cmd" ] || ! grep -qF '# Hifuu SSH launcher' "$cmd"; then
        echo "Refusing to replace an unrelated ~/.local/bin/hifuu" >&2
        exit 1
    fi
fi
stage=$(mktemp -d "$base/upload.XXXXXXXX")
trap 'rm -r -- "$stage"' EXIT
printf '%s\n' '[SSH] Receiving files...'
tar -xf - -C "$stage"
printf '%s\n' '[SSH] Files received. Checking installation...'
/usr/bin/python3 -B "$stage/server/hifuu.py" --check
/usr/bin/python3 -B -c 'import curses'
/usr/bin/python3 -B "$stage/server/tui.py" --help >/dev/null
mkdir -p "$base/app"
cp -R "$stage/." "$base/app/"
if [ ! -e "$cfg/config.ini" ]; then
    install -m 600 "$stage/server/config.example.ini" "$cfg/config.ini"
fi
cat > "$stage/launcher" <<'HIFUU'
#!/bin/sh
# Hifuu SSH launcher
exec /usr/bin/python3 -B -X utf8 "$HOME/.local/share/hifuu/app/server/tui.py" "$@"
HIFUU
install -m 700 "$stage/launcher" "$cmd"
"$cmd" --help >/dev/null
"""

WEB_INSTALL = """
mkdir -p "$units"
install -m 600 "$stage/server/hifuu.service" "$units/hifuu.service"
systemctl --user daemon-reload
systemctl --user enable hifuu.service
systemctl --user restart hifuu.service
curl --noproxy '*' --retry 5 --retry-connrefused --retry-delay 1 --max-time 4 -fsS -o /dev/null http://127.0.0.1:8765/
systemctl --user is-active hifuu.service
"""


def bundle():
    files = {}
    for name in ("hifuu.py", "tui.py", "terminal_link.py", "clash.py", "setup_proxy.py", "index.html",
                 "hifuu.service", "hifuu-proxy.service"):
        files["server/" + name] = (hifuu.HERE / name).read_bytes()
    if (hifuu.HERE / setup_proxy.NAME).is_file():
        files["server/" + setup_proxy.NAME] = setup_proxy.kernel(local_only=True)
    else:
        print("未找到本地 Linux 内核，部署包不含内核。内置 Clash 需要该文件。")
    template = (hifuu.HERE / "config.example.ini").read_bytes()
    if re.search(rb"(?mi)^[ \t]*api_key[ \t]*[=:][ \t]*\S", template):
        raise SystemExit("请勿在配置模板中存放密钥。")
    files["server/config.example.ini"] = template
    for which, prefix in hifuu.FILES.items():
        hifuu.card(which)
        path = next(hifuu.CARDS.glob(prefix + "_*.md"))
        # 服务器上统一文件名，避免本地重命名后同一前缀出现两个文件。
        files[f"{hifuu.CARDS.name}/{prefix}_{which}.md"] = path.read_bytes()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", encoding="utf-8") as tar:
        for name, content in files.items():
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(content), 0o600
            tar.addfile(entry, io.BytesIO(content))
    return buf.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("remote", help="Ubuntu 用户名@服务器的 ZeroTier IPv4")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-ssh", action="store_true", help="仅验证 SSH 登录及远端运行环境，不打包或安装")
    mode.add_argument("--connect", action="store_true", help="仅建立 SSH 隧道，不上传文件")
    mode.add_argument("--terminal-only", action="store_true", help="部署终端命令，不启动或重启网页服务")
    args = parser.parse_args()
    match = re.fullmatch(r"[a-z_][a-z0-9_-]*@([0-9.]+)", args.remote)
    if not match:
        parser.error("请填写 用户名@服务器的ZeroTier地址，例如 hifuu@10.1.2.3")
    try:
        ipaddress.IPv4Address(match[1])
    except ValueError:
        parser.error("服务器 IPv4 地址无效。")
    if args.check_ssh:
        print("正在验证 SSH 登录，不上传文件。若提示密码，请输入 Ubuntu 登录密码。", flush=True)
        code = subprocess.call([*SSH, "-T", args.remote, LOGIN_CHECK])
        if code == 0:
            print("SSH 登录和 Python 环境检查通过，可以部署。")
        elif code == 255:
            print("SSH 未正常完成。请在 PowerShell 运行 ssh -v", args.remote,
                  "查看断开阶段。不要分享密码或私钥。", file=sys.stderr)
        else:
            print("远端检查失败，请查看上面的环境错误。", file=sys.stderr)
        return code
    if args.connect:
        print("SSH 登录后访问 http://127.0.0.1:18765/ ，保留此窗口，按 Ctrl+C 断开。", flush=True)
        return subprocess.call(["ssh", "-NT", "-o", "ExitOnForwardFailure=yes",
                                "-o", "ServerAliveInterval=30", "-L",
                                "127.0.0.1:18765:127.0.0.1:8765", args.remote])
    try:
        archive = bundle()
    except (hifuu.Problem, setup_proxy.ProxyError) as error:
        raise SystemExit(str(error)) from None
    print(f"本地打包完成（{len(archive)/1048576:.1f} MiB）。正在连接 {args.remote}，等待 SSH 登录…", flush=True)
    script = INSTALL if args.terminal_only else INSTALL + WEB_INSTALL
    result = subprocess.run([*SSH, "-T", args.remote, script], input=archive)
    if result.returncode == 0:
        print("终端已就绪。运行 ssh", args.remote, "登录后输入 hifuu -renko 或 hifuu -merry。")
        if not args.terminal_only:
            print("网页服务已启动。运行 python server/deploy.py", args.remote, "--connect 打开隧道。")
    elif result.returncode == 255:
        print("SSH 连接中断，未确认部署完成。若未看到 Login OK，请用下方命令验证登录。\n"
              f"python server/deploy.py {args.remote} --check-ssh", file=sys.stderr)
    return result.returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass

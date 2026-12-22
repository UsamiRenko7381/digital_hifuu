# Hifuu · Windows 与 Ubuntu 远程部署

在 Windows 上用 Python 和 OpenSSH 部署到一台可信的 Ubuntu 主机。角色卡、会话和模型凭据保存在主机上。只用一台电脑或从 Linux 部署时，请从[设备要求](../README.md#设备要求)和[Linux 本机部署](../README.md#linux-本机部署)开始。

```text
Windows 终端 → ZeroTier → SSH 登录 → hifuu -renko 或 hifuu -merry
Windows Terminal → 本机 Python 编辑和绘制 → ssh.exe 整条发送 → Ubuntu 会话进程
Windows 浏览器 → 127.0.0.1:18765
                 ↓ SSH 隧道，经过 ZeroTier 虚拟地址的 TCP 22
Ubuntu         → 127.0.0.1:8765  秘封俱乐部
                 ├─ 读取 03 共同经历 + 01 梅莉或 02 莲子 + 该角色可见的历史
                 ├─ 保存到本机 SQLite
                 └─ HTTPS → 可选的本机 Mihomo HTTP 代理 → Gemini Developer API
```

正式对话前请核对 [Gemini API 支持地区](https://ai.google.dev/gemini-api/docs/available-regions)和[服务条款](https://ai.google.dev/gemini-api/terms)。离线演示可用来验证终端、网页和会话，无需任何密钥。

## 1. 先在 Windows 上试用页面

在 PowerShell 运行，当前目录为项目根目录。

第一次运行时，下面的命令会在本地创建三份简短的示例角色资料。已有目录时会跳过创建，请确保 01、02、03 每个前缀只有一份非空 Markdown 文件。完整部署会覆盖服务器上的同名角色资料。

```powershell
$cards = Join-Path $PWD '秘封俱乐部角色卡'
if (-not (Test-Path -LiteralPath $cards)) {
    New-Item -ItemType Directory -Path $cards -ErrorAction Stop | Out-Null
    Set-Content -Encoding UTF8 -LiteralPath "$cards\01_merry.md" -Value '你是梅莉。你总能看出风景里微妙的异样，喜欢一本正经地逗莲子。'
    Set-Content -Encoding UTF8 -LiteralPath "$cards\02_renko.md" -Value '你是莲子。听到有趣的传闻，你总想拉上梅莉去实地验证。'
    Set-Content -Encoding UTF8 -LiteralPath "$cards\03_world.md" -Value '莲子和梅莉在京都读大学，两人组成了秘封俱乐部。用简体中文自然交谈，只说自己的台词。'
}
python -X utf8 server/hifuu.py --check
python -X utf8 server/hifuu.py --demo
```

浏览器打开 [本机预览](http://127.0.0.1:8765/)。按 Ctrl+C 停止。强制离线模式不会读取 Key，也不访问外网，只返回选中的角色和可见历史条数。后面连接服务器用的是 **18765**。

试着私下对莲子说一句话，换成梅莉发一句，她看到的历史应是 0。勾选“两人都知道本轮”，告诉梅莉“明早在车站集合”。切回莲子再问，她可以看到 2 轮。新建会话重新从 0 开始。可运行 `python -B -X utf8 server/test_hifuu.py -v` 复查。

## 2. 让 Ubuntu 和 Windows 加入同一 ZeroTier 私网

以下命令以 Ubuntu Server 为例。使用普通用户登录，仅在安装系统软件、管理系统服务时使用 sudo。主机需在远程连接期间保持唤醒。

```bash
sudo apt update
sudo apt install -y python3 openssh-server curl ca-certificates tar nano
sudo systemctl enable --now ssh
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

本节示例中的 `192.0.2.10`、`192.0.2.11` 分别代表服务端和客户端，请换成自己的地址。不要将真实地址写回公开文档。

如果还没装 ZeroTier，可按[官方下载页](https://www.zerotier.com/download/)安装。以下命令先下载脚本，检查后再运行。

```bash
curl -fsSL https://install.zerotier.com/ -o "$HOME/install-zerotier.sh"
less "$HOME/install-zerotier.sh"
sudo bash "$HOME/install-zerotier.sh"
sudo systemctl enable --now zerotier-one
sudo zerotier-cli info
read -rp 'ZeroTier Network ID: ' NET_ID
sudo zerotier-cli join "$NET_ID"
sudo zerotier-cli listnetworks
```

在 [ZeroTier Central](https://central.zerotier.com/) 打开 Windows 已加入的私有网络，按 Ubuntu 上 `info` 的节点 ID 授权这台主机。再次执行 `sudo zerotier-cli listnetworks`，等到状态为 `OK`，记下 Ubuntu 的 Managed IPv4，去掉末尾的 `/24` 等掩码。建议在 Central 固定两台设备的地址。参考[加入与授权流程](https://docs.zerotier.com/start/)。

- 不需要路由器公网端口映射、默认路由转发或网桥。允许两台设备之间的 SSH 连接，参见 [ZeroTier 路由器说明](https://docs.zerotier.com/routertips/)。
- 已启用 UFW 且 SSH 受阻时，在 Ubuntu 本机执行 `sudo ufw status verbose`。按需添加窄范围规则，例如 `sudo ufw allow in on ztEXAMPLE from 192.0.2.11 to any port 22 proto tcp`。替换为实际 ZeroTier 接口名和 **Windows** 的虚拟 IP。不要盲目开启防火墙或删除现有规则。
- 记下服务器普通用户名，使用 `whoami` 查看。如需网页或代理服务在未登录时也运行，执行一次以下命令。仅运行交互终端可跳过。

```bash
sudo loginctl enable-linger "$USER"
loginctl show-user "$USER" -p Linger
```

## 3. 从 Windows 部署并连接

### 已有安装，只更新终端

在 PowerShell 中进入项目根目录，先退出原来的聊天窗口。下面的命令用于已安装终端和内置代理支持的主机，只更新三个程序文件。请把用户名和示例地址换成登录这台主机所用的值。

```powershell
# 在能看到 server 目录的项目根目录运行
$Remote = 'hifuu@192.0.2.10'
scp .\server\hifuu.py .\server\terminal_link.py .\server\tui.py "${Remote}:.local/share/hifuu/app/server/"
```

这次仅替换程序，保留服务器角色卡、密钥、订阅及会话。`win_terminal.py` 仅在 Windows 本机使用。重开终端程序即可。如果同时运行旧版网页服务，请在 Ubuntu 执行 `systemctl --user restart hifuu`，让它也能识别并隐藏长谈记录。首次安装从下方「只用 SSH 聊天」一节开始。

### 本机输入，按 Enter 整条发送

在 Windows Terminal 里打开 PowerShell。需要本机 Python 和 OpenSSH 客户端，无需 WSL、额外 Python 包或本机 SSH 服务。请在 Windows 上直接运行，看到状态栏显示「本地输入」即为这种模式。

```powershell
python -X utf8 server/tui.py --ssh $Remote -renko
python -X utf8 server/tui.py --ssh $Remote -merry
```

加 `--demo` 可以经过同一条 SSH 连接验证输入和会话，不调用 Gemini。只想预览本机界面可以运行 `python -X utf8 server/tui.py -merry --demo`，此时不连接服务器，试聊记录存放在本机演示库。

前端使用一条 SSH 连接，Ubuntu 继续处理 Gemini、Clash、角色卡和会话库。中文输入、删除、换行显示、切换角色及滚动都在本机完成。聊天草稿仅保留在内存，按 Enter 后发出整条消息。打开历史会话、管理配置等操作各自会访问服务器。退出、断线或新建会话都会丢弃未发送的草稿。连接中断后不会自动重发，重连后请先查看会话。等待模型回复期间仍需等待网络和生成完成。

### 只用 SSH 聊天

先完成第 2 节的 SSH 与 ZeroTier 连接。下面示例里的 `hifuu@192.0.2.10` 代表 **Ubuntu 普通用户名和服务器的 ZeroTier IPv4**。在 Windows PowerShell 执行，首次登录时先核对主机密钥指纹。

```powershell
# 在能看到 server 目录的项目根目录运行
$Remote = 'hifuu@192.0.2.10'
python -X utf8 server/deploy.py $Remote --check-ssh
python -X utf8 server/deploy.py $Remote --terminal-only
ssh $Remote
```

`--check-ssh` 只检查登录用户、架构和 Python 依赖，不打包或安装。检查通过后再执行部署。部署时，`Login OK` 表示服务器已接受登录并开始执行命令，`Receiving files` 表示开始收包，`Files received` 表示已解包。若显示 `Connection closed` 且没有 `Login OK`，在 PowerShell 运行 `ssh -v $Remote` 查看连接阶段。若普通 SSH 也在密码提示前断开，到 Ubuntu 本机检查 `sudo journalctl -u ssh --since "10 minutes ago" --no-pager` 中对应时间的日志。

登录 Linux 后运行以下任一命令。也可以在 Windows 直接运行 `ssh -t $Remote '~/.local/bin/hifuu -renko'`，一次进入聊天。

```bash
hifuu -renko        # 以莲子开始新会话
hifuu -merry        # 以梅莉开始新会话
hifuu --config      # 先打开 Gemini 设置
hifuu -renko --demo # 强制离线联调，完全忽略 API Key
```

如果提示 `command not found`，使用 `~/.local/bin/hifuu -renko` 或在当前终端运行 `export PATH="$HOME/.local/bin:$PATH"`。正常使用无需 sudo。终端需支持 UTF-8、方向键及至少 54 列 × 14 行。先登录 SSH 再运行 `hifuu` 时，输入仍经网络逐键传输。需要在本机编辑时使用上面的 `--ssh` 模式。

### 聊天界面与快捷键

顶部白底黑字，选中的菜单和命令反色显示。中间是带滚动条的记录，底部输入区随长句自动折行。梅莉模式使用紫色聊天区和输入区，切回莲子恢复终端默认背景。具体颜色取决于终端调色板。

| 按键 | 功能 |
|---|---|
| Tab 或 F10 | 展开顶部菜单，也可以直接点击菜单标题 |
| ← / →、Tab / Shift+Tab | 切换菜单 |
| ↑ / ↓、Enter、Esc | 在菜单中选择、执行或返回输入框 |
| Ctrl+G | 编辑 Gemini API Key、模型 ID 和本机 HTTP 代理端口 |
| Ctrl+P | 导入、更新或清除终端内置的 Clash 订阅，选择节点 |
| Ctrl+N | 新建会话，未发送的草稿会清空 |
| ↑ / ↓、鼠标滚轮 | 在聊天区逐行或滚动数行查看记录，保留输入草稿 |
| PgUp / PgDn、Ctrl+T | 翻页、回到最新消息，可从「会话」跳到最早的记录 |
| Ctrl+L | 强制重画聊天界面，保留当前会话、草稿和滚动位置 |
| Ctrl+U | 清空正在编辑的文字 |
| Enter、Ctrl+C | 在输入框中发送消息、退出程序 |

顶部的「会话」可重新打开网页或终端保存的会话。「角色」可在同一会话内切换人物。「可见范围」中选择「本轮两人可见」后，仅下一轮共享，发送后恢复私聊。新打开的终端默认从空白会话开始。会话按 Linux 用户家目录和离线／正式模式分库存放。同一账户下两个界面共用记录，重新打开会话可读取另一端的新消息。

**配置 Gemini**  正常运行 `hifuu -renko` 后按 Ctrl+G，用 ↑ ↓ 选择项目并按 Enter 编辑。API Key 在输入时遮蔽，留空保留原密钥，需删除时选「清除文件中的密钥」。模型填写 ID，代理端口为 0 时直连，已有本机 Mihomo 时填实际 mixed 端口。配置页可选择「测试连接」，再次确认才会发出一次可能计费的真实测试请求。最后选「保存并返回」，Esc 可放弃未保存的更改。

配置以明文写在 `~/.config/hifuu/config.ini`，文件权限为 600，终端立即生效。由离线切换至正式或反向切换都会开始新会话。若已设置环境变量 `GEMINI_API_KEY`，其优先级更高。想使用文件密钥时，先退出并执行 `unset GEMINI_API_KEY`，再启动终端。在已运行的网页服务中使用新设置，需要执行 `systemctl --user restart hifuu` 后刷新网页。

`--terminal-only` 仅更新程序、角色卡和终端入口，不启动或停止网页服务。全新安装时只用 SSH 即可，不需要端口转发或浏览器。若已装过网页服务且打算停用，可在 Linux 执行 `systemctl --user disable --now hifuu`。使用第 4 节的可选代理时，安装代理服务前先执行 `mkdir -p ~/.config/systemd/user`。

### 彻夜长谈

按 Tab 进入「角色 → 彻夜长谈」，在底部输入话题并按 Enter。可以用「如果末班车在一座地图上没有的车站停了十秒」试聊。莲子先开口，梅莉接话。**默认持续长谈，没有发言条数上限。** 开始时会弹出「请注意额度消耗」，无需确认。正式模式会留出 3 秒供你按 Esc 取消，之后自动开始。每条发言会请求模型，持续运行可能耗尽免费额度或产生费用。

| 操作 | 效果 |
|---|---|
| 发言条数 | 默认为「持续长谈」。短测试可选 2、6、12 或 30 条，达到指定条数后暂停 |
| 空格 | 暂停或继续剩下的发言。正在生成的这一条会先完成 |
| Esc | 在长谈界面停止，等当前请求结束后导出全文。菜单中 Esc 只关闭菜单 |
| Enter | 输入话题后开始。暂停或导出后继续当前话题，重新打开历史长谈时也按此键开始 |
| ↑ ↓、滚轮、PgUp / PgDn | 等待回复时也可以查看旧消息。Ctrl+T 回到最新一条 |
| Ctrl+N | 在暂停或结束后另起话题 |
| Ctrl+C | 退出，导出已经显示的发言，不等尚未返回的回复 |

导出为 UTF-8 纯文本，底部显示「对话保存至」及绝对路径。Windows 本地输入模式保存在 `%USERPROFILE%\.local\share\hifuu\exports\`，直接 SSH 登录后运行则保存在 Ubuntu 的 `~/.local/share/hifuu/exports/`。导出文件只含话题和两人的发言。继续后再次导出会创建新文件。

每条发言单独保存到 Ubuntu 会话库。「会话 → 打开会话」中带「〔长谈〕」标记的记录可以回看或接着聊，打开时默认暂停。长谈与普通私聊、共享消息、其他长谈互相隔离。每次只发送共同资料、当前发言人的角色卡、原始话题和本场最近 12 条发言。

正式模式在上一条成功返回后至少等 5 秒再自动请求下一条。退出程序不会留下持续发起请求的后台任务。`--demo` 用占位台词验证轮流发言、控制和导出，不消耗配额。参见[长谈冒烟测试](../eval/dialogues.md#彻夜长谈冒烟测试)。

### 终端遇到 HTTP 503

私聊和长谈收到 Gemini HTTP 503 时会自动重试同一条消息，最多重试 4 次。等待时间以 5、10、20、40 秒为基础，附加少量随机延迟。若服务端通过 `Retry-After` 要求等待更久，则采用更长的时间。状态栏显示等待秒数和重试次数。恢复后继续当前发言人的台词，下一条重新计数。等待重试时按 Esc 可停止长谈并导出，私聊则保留草稿。

重试仍未成功时，长谈暂停，私聊保留原文。遇到 429 配额或速率限制、鉴权错误、断线等情况不会自动重发。此时先处理提示中的问题，再按 Enter 继续。参见 [Gemini API 重试建议](https://ai.google.dev/gemini-api/docs/troubleshooting#retry-strategy)。

### 在终端内管理 Clash 订阅

如果只想在运行 `hifuu -renko` 或 `hifuu -merry` 时使用代理，直接使用本节。**不需要安装第 4 节的常驻服务。** 仅在获准的网络中使用。下载订阅、发送聊天和测试 Gemini 都会产生外网流量，内置模式不会改变网络运营方或服务商的使用规则。

1. 在 Windows 从项目根目录重新运行 `python -X utf8 server/deploy.py $Remote --terminal-only`。部署时会一并传输项目目录中已下载并核对过的 Linux amd64 Mihomo 压缩包。若提示缺少内核，请将 [官方 v1.19.35](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.35) 的 `mihomo-linux-amd64-compatible-v1.19.35.gz` 放到 `server` 文件夹，然后重新部署。内核未加入 Git。
2. 登录 Ubuntu 后输入 `hifuu -renko` 或 `hifuu -merry`。第一次启动时，选择「输入 HTTPS 订阅链接」，粘贴链接并按 Enter。输入用星号遮蔽。确认「保存并启动 Clash」后，服务器才会尝试下载订阅。若要跳过，请按 Esc。
3. 若服务器访问不了订阅地址，选择「导入服务器上的节点文件」，输入已传到 Ubuntu 的 YAML、节点 URI 或 Base64 文件路径。若安装过第 4 节的独立版本，可选择「导入原独立服务的本地节点副本」。服务器仍需能访问选中的节点。
4. 看到「Clash 已开」后，按 Ctrl+P 可切换节点、更换订阅、重新启动或清除配置。默认用第一个可选节点，不自动测速。按 Ctrl+G 配置 Gemini，内置代理会自动选择临时端口，无需把临时端口写入 Gemini 设置。
5. 配置成功后，两个角色共用 `~/.config/hifuu/tui-clash.json` 中的节点和选择记录。此文件权限为 600，内容是明文，包含订阅返回的凭据。程序不另存你粘贴的链接，也不会定时刷新订阅。更新时再次输入链接。导入失败会保留旧配置。

每个终端独立启动一个子进程，只监听回环地址，允许转发到 Gemini API 域名。它不设置系统代理，不打开 TUN，没有 TCP 管理面板。进程通过[本地 Unix 套接字](https://wiki.metacubex.one/config/general/)读取和选择节点。退出菜单、Ctrl+C 和 SSH 会话收到挂断信号时会清理该实例。Linux 还设置了[父进程退出信号](https://man7.org/linux/man-pages/man2/PR_SET_PDEATHSIG.2const.html)。如果使用 tmux 保留终端，断开 SSH 后程序仍在运行，要进入该窗口退出 Hifuu 才会停止。强制离线模式 `--demo` 会跳过订阅及内核启动。

若内置代理启动失败，Gemini 请求会暂停，不会自动直连。清除内置订阅后恢复 Gemini 配置中的手动端口，端口为 0 时恢复直连。网页服务不使用终端的临时端口。旧版 `hifuu-proxy.service` 属于独立服务，不会由聊天窗口接管或关闭。如果以前启用过且现在只需随终端启停，执行 `systemctl --user disable --now hifuu-proxy.service`，再按需求导入原节点。

### 在 Windows 下载，交给终端版导入

若服务器输入链接后显示「下载失败」，说明 Ubuntu 读取订阅响应时就遇到了问题。可以在有权访问订阅的 Windows 电脑上运行以下命令。服务器只需已部署含 `clash.py` 和内核的终端版，无需重新安装或开启独立代理服务。

```powershell
# 在能看到 server 目录的项目根目录运行
python -X utf8 server/setup_proxy.py hifuu@192.0.2.10 --tui
```

在隐藏提示中粘贴 HTTPS 订阅链接，按回车。若已有导出的本地节点文件，改用以下命令，可跳过订阅下载。

```powershell
python -X utf8 server/setup_proxy.py hifuu@192.0.2.10 --tui --file "$HOME\private\nodes.yaml"
```

- 命令中的用户名和 IP 请使用实际 SSH 登录地址。请保留 `--tui`，省略它会进入第 4 节的独立服务安装流程。不要在命令参数、提交记录或聊天中写入订阅 URL、密码和节点凭据。
- Windows 将订阅内容通过 SSH 标准输入传输。服务器检查完整性，启动临时内核加载配置并识别节点，成功后替换终端订阅并关闭临时内核。已选节点仍在列表中时保留选择。旧终端窗口不会主动切换配置，请关闭后重新运行 `hifuu -renko` 或 `hifuu -merry`。
- 导入成功只说明内核能读取节点。如果服务器无法访问任何节点，仍然无法完成实际的 Gemini 请求。请在获准的网络环境中使用。

| 提示 | 检查方向 |
|---|---|
| DNS 解析失败、连接超时 | 确认发起下载的那台机器能访问订阅服务，或使用已导出的文件 |
| TLS 证书验证失败 | 检查系统时间和 CA 证书，保留 TLS 校验 |
| HTTP 401、403、404、410 | 检查订阅有效期、授权和链接完整性 |
| HTTP 429 | 等待订阅服务的请求频率限制恢复 |
| 返回网页、仅有远程节点引用 | 获取实际的 Clash 节点订阅或导出含 `proxies` 的 YAML |
| SSH 连接中断 | 用 `server/deploy.py` 的 `--check-ssh` 模式先验证登录 |

### 同时部署浏览器和 SSH 终端

用实际用户名和 **Ubuntu 的 ZeroTier 地址** 替换下面两个示例值。第一次 SSH 登录请核对 Ubuntu 终端显示的主机密钥指纹。建议日常使用 [SSH 密钥登录](https://documentation.ubuntu.com/server/how-to/security/openssh-server/)。

```powershell
# 在能看到 server 目录的项目根目录运行
$ServerIP = '192.0.2.10'
$Remote = "hifuu@$ServerIP"
Test-NetConnection $ServerIP -Port 22
ssh $Remote 'whoami'
python -X utf8 server/deploy.py $Remote
python -X utf8 server/deploy.py $Remote --connect
```

`TcpTestSucceeded` 应为 `True`。上传后会检查资料、安装用户级 systemd 服务并验证首页。首次部署默认无 Key。最后一条命令保持前台运行，此时打开 [服务器聊天页](http://127.0.0.1:18765/)。没有输出是正常现象。按 Ctrl+C 仅关闭隧道，服务器继续运行。

日常使用只需恢复 ZeroTier 连接并运行最后一条命令。在新的 PowerShell 窗口可以直接指定用户名和 IP。等效的原生 SSH 命令如下，二选一即可。

```powershell
ssh -NT -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 127.0.0.1:18765:127.0.0.1:8765 hifuu@192.0.2.10
```

浏览器必须填写 `127.0.0.1`，不要改成服务器 IP。端口 18765 已被占用时，可以将原生命令中的 18765 和浏览器地址一起修改。参考 [OpenSSH 的 -L 参数](https://man.openbsd.org/ssh.1)。

**访问边界**  这是单人版。SSH 负责远程身份验证，页面没有账号系统，同一主机有权访问本机端口的用户或进程都能看到所有会话并使用配额。仅在两端操作系统均可信时使用，不要把 8765、18765、代理或控制面板对整个虚拟网络、家庭网络或公网开放。

## 4. 可选，在 Ubuntu 上无界面运行 Mihomo

### 无法访问外网时，先区分两种情况

| 服务器的网络条件 | 建议使用的方案 | 在 `hifuu --config` 填写的端口 |
|---|---|---|
| 只能连到客户端，无法直接到达订阅节点 | 通过 SSH 借用 Windows 代理 | 17890 |
| 打不开 GitHub 或订阅网站，但能连接至少一个节点 | 由 Windows 下载并安装无头 Mihomo | 7890 |

下文的 `hifuu@192.0.2.10` 是示例，请换为实际 SSH 账号和地址。两种方法都保留现有路由，不开放局域网代理或控制面板。请遵守所用网络及服务的使用要求。

#### A. 借用 Windows 上的 FlClash

在 Windows 上启动 FlClash，确认已选择可用的节点，假设其 HTTP 或 mixed 端口是 7890。在 PowerShell 运行以下命令。

```powershell
ssh -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -R 127.0.0.1:17890:127.0.0.1:7890 hifuu@192.0.2.10
```

在刚登录的 Ubuntu 终端执行以下检查。正常情况下 17890 只绑定 `127.0.0.1`，HTTPS 测试返回 200。若 `ss` 显示 `0.0.0.0`、`[::]` 或 `*`，断开该 SSH 连接，先检查 sshd 的 GatewayPorts 设置。

```bash
ss -lnt | grep ':17890'
curl --noproxy '' --proxy http://127.0.0.1:17890 --max-time 15 -sS -o /dev/null -w 'HTTP %{http_code}\n' https://example.com/
hifuu --config
```

将 HTTP 代理端口设为 **17890**，保存并返回。SSH 和 Windows 代理都需要保持运行。下一次登录仍使用带 `-R` 的命令，关闭该连接会撤销转发。若提示 remote port forwarding failed，请检查服务器 17890 是否已被占用和服务器是否允许远程 TCP 转发。参考 [OpenSSH 远程端口转发](https://man.openbsd.org/ssh.1)。

#### B. Windows 下载订阅，Ubuntu 独立运行

此方法需要服务器能连到节点。Windows 端准备好 HTTPS 订阅链接，**请勿在命令行参数中写入链接**。在 PowerShell 运行以下命令，等到隐藏输入提示后再粘贴链接。SSH 密码提示出现后再输入登录密码。

```powershell
# 在能看到 server 目录的项目根目录运行
python -X utf8 server/setup_proxy.py hifuu@192.0.2.10
```

- 程序从 Windows 获取订阅并在内存中打包，使用 SSH 将内核与节点文件传到 Ubuntu。支持带有 `proxies` 列表的 Clash YAML、常见节点 URI 和对应 Base64 订阅。只有远程 provider 引用的配置需要先导出实际节点。也可直接使用 `python -X utf8 server/setup_proxy.py hifuu@192.0.2.10 --file "$HOME\private\nodes.yaml"`。不要把含凭据的文件放进 Git。
- 内核固定为[官方 v1.19.35](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.35) 的 Linux amd64 兼容版，Windows 和 Ubuntu 各校验一次 SHA-256。Windows 如果缺少压缩包会尝试下载。Ubuntu 无需访问 GitHub，需已有 python3、tar、gzip、curl 和可用的用户级 systemd。
- [本地配置](mihomo-local.yaml)将订阅作为[文件型节点集合](https://wiki.metacubex.one/config/proxy-providers/content/)读取，按可用性及延迟自动选节点。订阅自带的监听器、面板、DNS、路由规则不会生效。只使用自己信任的订阅。节点文件以明文保存在 `~/.config/hifuu/mihomo/nodes.yaml`，权限为 600。更新订阅时在 Windows 重跑安装命令。现有手动安装不会被脚本覆盖。
- 首次安装会启用并启动 `hifuu-proxy.service`。安装后脚本尝试通过代理访问 `https://example.com/`。若成功，在 Ubuntu 运行 `hifuu --config`，将端口设为 **7890**。若需退出登录后持续运行，按第 2 节启用 linger。若页面服务正在运行，保存配置后执行 `systemctl --user restart hifuu`。
- 如需检查运行状态，执行 `systemctl --user status hifuu-proxy --no-pager`。若要停用，执行 `systemctl --user disable --now hifuu-proxy`。独立模式不依赖 Windows 开机，但服务器需要持续有到节点的网络路径。普通 HTTPS 测试通过也不代表 Gemini Key 和项目权限有效。

### 手动安装已有完整配置

如果已用 A 或 B 方案且测试通过，可以跳过以下手动安装内容。

已有合适的本机 HTTP 或 mixed 代理时，直接使用它的本地端口，跳过安装。若直连可用，保留 `proxy_port = 0`，直接前往第 5 步。

使用独立的普通用户服务即可，不需要 TUN、透明代理、系统环境变量、IP 转发或者 Web 面板。以下示例假设你已有可信、获准使用、可以直接交给 Mihomo 内核运行的完整配置。只有订阅 URL 或缺少节点和规则的片段无法直接使用。保护好其中的凭据。

1. 从 [Mihomo 官方发布页](https://github.com/MetaCubeX/mihomo/releases/latest) 下载 Linux amd64 兼容版本的内核压缩包（在服务器上用 `uname -m` 核对，`x86_64` 对应 amd64），核对发布页的校验值。将解压后的可执行文件命名为 `mihomo`，将完整配置命名为 `config.yaml`，放在项目目录之外。
2. 在 Windows 的另一个 PowerShell 窗口设置同一个 `$Remote`，从存放这两个文件的目录上传。已有配置时先备份，避免覆盖。

```powershell
ssh $Remote 'umask 077 && mkdir -p ~/.local/bin ~/.config/hifuu/mihomo'
scp .\mihomo "${Remote}:.local/bin/mihomo"
scp .\config.yaml "${Remote}:.config/hifuu/mihomo/config.yaml"
ssh $Remote
```

3. 在 Ubuntu 的 SSH 会话中运行以下命令。若配置还有文件型 providers 或规则文件，将其按相对路径一起放进该目录。

```bash
chmod 700 ~/.local/bin/mihomo ~/.config/hifuu/mihomo
chmod 600 ~/.config/hifuu/mihomo/config.yaml
nano ~/.config/hifuu/mihomo/config.yaml
```

检查已有的对应字段，避免重复键。这只是入站设置片段。禁用不需要的管理接口、额外监听端口及 DNS 监听，保留自己的出站配置。

```yaml
mixed-port: 7890
allow-lan: false
bind-address: 127.0.0.1
tun:
  enable: false
```

4. 用 `-t` 检查配置，通过后安装已随部署包上传的可选用户服务。

```bash
~/.local/bin/mihomo -t -d "$HOME/.config/hifuu/mihomo"
install -m 600 ~/.local/share/hifuu/app/server/hifuu-proxy.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now hifuu-proxy.service
systemctl --user status hifuu-proxy.service --no-pager
ss -lntp | grep -E ':(7890|8765)\b'
```

确认只有回环地址监听。若出现 `0.0.0.0`、`[::]` 或 `*`，先停下对应服务再修改。代理日志可能含访问域名或订阅信息，勿公开粘贴。更改 YAML 后需要 `systemctl --user restart hifuu-proxy`。

可用下面的无密钥请求检查代理端口和 HTTPS 握手。HTTP 400、401 或 403 说明收到 HTTP 层响应，尚未验证访问资格、Key、模型权限或额度。连接拒绝或超时先检查代理运行状态和实际端口。不要关闭 TLS 校验。

```bash
curl --noproxy '' --proxy http://127.0.0.1:7890 --max-time 15 -sS -o /dev/null -w 'HTTP %{http_code}\n' https://generativelanguage.googleapis.com/v1beta/models
```

可参照 Mihomo 的[代理端口](https://wiki.metacubex.one/config/inbound/port/)、[全局配置](https://wiki.metacubex.one/config/general/)和[创建运行服务](https://wiki.metacubex.one/startup/service/)。这里使用用户级 systemd，仅把应用发往 Gemini 的 HTTPS 连接交给该端口，保留 ZeroTier 和 SSH 的现有路由。代理如何处理请求取决于你的配置。

## 5. 接入 Gemini 并验证

确认满足 Google 的地区、账号和用途条件后，在 [Google AI Studio](https://aistudio.google.com/apikey) 选择或创建项目，生成新的 API Key，检查该项目的模型权限、计费和配额。建议使用专属项目。请勿将密钥发给别人、放进网页、命令行参数、角色卡、Git 或配置模板。[官方密钥指南](https://ai.google.dev/gemini-api/docs/api-key)

连接到 Ubuntu，在部署时生成的私有配置里填写信息。输入 `nano` 后，将值写在等号右侧，不要加引号。按 Ctrl+O、回车、Ctrl+X 保存退出。

```bash
chmod 600 ~/.config/hifuu/config.ini
nano ~/.config/hifuu/config.ini
```

```ini
[gemini]
api_key =
model = gemini-3.1-flash-lite
proxy_port = 0
```

把 Key 填到 `api_key` 右侧。只支持本机 HTTP 或 mixed 代理，端口按实际情况调整。纯 SOCKS 端口不适用。填 0 时程序直接连接 Google，未设置自动回退。如果进程已有 `GEMINI_API_KEY` 环境变量，它会优先于文件。用户级 systemd 不一定继承 SSH 终端中的变量，建议使用上述私有文件。

```bash
cd ~/.local/share/hifuu/app
python3 server/hifuu.py --check
python3 server/hifuu.py --probe
```

第一条 Python 命令只检查本地文件，不输出密钥。第二条会进行一次真实的短请求，可能计费，不发送角色卡和聊天记录。看到 `Gemini 返回： OK` 或其他有效文字回复之后，再重启服务。

```bash
systemctl --user restart hifuu
systemctl --user status hifuu --no-pager
```

**重新加载浏览器页面**，确认左侧显示实际模型名。切到正式库后离线会话不会显示。可以先问莲子“如果今晚看不见星星，还能知道几点吗？”，再另开一条会话问梅莉同一句，观察两张角色卡的表现。

### API 实际如何调用

`server/hifuu.py` 中的 `card()` 读取 Markdown 并跳过文件开头的使用建议。`make_payload()` 将共同资料和当前角色正文放入 `system_instruction`，可见历史及当前提问放入 `contents`。`generate()` 通过 [Gemini 的 generateContent 接口](https://aistudio.google.com/docs/text-generation?generate-content=true) 发起 HTTPS 请求。默认选用 [Gemini 3.1 Flash-Lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite)，也可改为项目可用且支持文本生成和该接口的其他模型 ID。

```http
POST /v1beta/models/gemini-3.1-flash-lite:generateContent HTTP/1.1
Host: generativelanguage.googleapis.com
Content-Type: application/json
x-goog-api-key: <由服务器添加>

{
  "system_instruction": {"parts":[{"text":"共同经历 + 当前角色卡 + 单人回复约束"}]},
  "contents": [{"role":"user","parts":[{"text":"今晚去哪？"}]}],
  "generationConfig": {"maxOutputTokens":2048}
}
```

回复取自首个候选的文字部分，跳过思考内容。不会上传整本 CD、RAR 或另一张角色卡。**正式聊天会将当前角色卡、共同经历、当前问题及最近最多 12 轮符合条件的历史发给 Google**，涉及输入和输出用量。不要发送敏感资料。普通长对话在网页可回看，超出窗口的部分不会送给模型。本版未做自动摘要、后台对话或流式输出。

- 私聊可读取当前角色的私聊和共同记录。共享轮次只读取共同记录，防止角色复述私聊。勾选项发送完自动取消。另一位角色的共同记录按说话人标注，不会当作自己说的话。
- 会话记录以明文 SQLite 存在服务器。离线库为 `~/.local/share/hifuu/demo.sqlite3`，正式库为 `~/.local/share/hifuu/chats.sqlite3`。如需备份，先停服务，再备份整个数据目录（含可能存在的 WAL 文件），之后重新启动。密钥和代理配置单独保管。
- 任一时间仅处理一个生成请求。上游出错时不会保存半轮记录。自动重试仅适用于终端聊天收到明确的 HTTP 503。若仅浏览器断线，先重连查看记录，再决定是否重发，避免重复扣费。

## 6. 日常修改和排错

### 莲子和梅莉共用对话节奏

用文本编辑器打开 `~/.local/share/hifuu/app/秘封俱乐部角色卡/03_world.md`。两位角色每轮都会读取这份文件。下面的可选片段适合放在正文末尾。已有 `<conversation_style>` 时直接编辑原段，不要重复追加。

```text
<conversation_style>
像在和面前的人聊天一样，用角色自己的语气接话。只说出口语台词，使用纯文本，不用 Markdown 排版。
平常一到五句话就好。根据话题和心情调整长短，聊到自己着迷的事可以多说一会儿。
先接住对方的话，想到别的事时可以自然岔开。可以停顿、改口或吐槽，顺其自然。
一次聊一个有意思的细节，给对方留点接话的空隙。无需讲完背景、总结或每次都反问。
保留各自的思考方式和说话习惯。
</conversation_style>
```

共同规则控制回答节奏。具体到谁在说话，莲子怎么追问线索、梅莉怎么描述眼前的异样，分别在 `02_renko.md` 和 `01_merry.md` 里调整。保存后下一条消息生效。新建会话可以避开旧回答对风格的影响。

### 更新角色资料

本地在 `秘封俱乐部角色卡` 中保留各一份 `01_*.md`、`02_*.md`、`03_*.md`。修改后从 Windows 重新运行 `python -X utf8 server/deploy.py $Remote`（仅终端部署时加 `--terminal-only`），不要在正在生成时重启。脚本只打包程序、模板、角色卡及已校验的内核，在专用目录 `~/.local/share/hifuu/app` 覆盖同名程序和角色资料。服务器上的角色文件名统一为 `01_merry.md`、`02_renko.md`、`03_world.md`。现有私有配置和聊天库在目录之外。单独修改服务器角色文件时下轮即生效，但再部署会被本地版本覆盖。修改人物设定后可新建会话排除旧回答的影响。

| 现象 | 优先检查 |
|---|---|
| Windows 的 22 端口测试失败 | 两端是否加入同一私网、Central 是否授权、地址是否填成了 Windows 本机、Ubuntu 是否休眠、SSH 服务和防火墙 |
| SSH 能登录，网页打不开 | 保持 `--connect` 窗口运行，确认使用 `http://127.0.0.1:18765/`。在服务器执行 `curl --noproxy '*' -fsS -o /dev/null -w '%{http_code}' http://127.0.0.1:8765/` 检查首页 |
| 提示 `Failed to connect to bus` | 用普通用户直接 SSH 登录，检查 `loginctl show-user "$USER" -p Linger`，避免用 sudo 运行 `systemctl --user` |
| 一直显示离线联调 | 检查 config.ini 是否在运行用户的家目录，Key 是否留空。重启后刷新页面，确认没有连到本机预览 |
| 连接或 TLS 失败 | 检查主机时间、证书、代理运行状态和端口类型。不要使用跳过证书验证的选项 |
| Gemini 400、401、403 | 检查支持地区、项目计费、Key 及其限制、模型请求参数。仅凭状态码无法确定是哪一种 |
| Gemini 404、429 | 分别检查模型 ID 和接口可用性、账户额度与速率限制 |
| 需要查看服务日志 | `journalctl --user -u hifuu -n 40 --no-pager`，代理服务名为 `hifuu-proxy`。分享前务必删去隐私信息 |
| 停用服务 | `systemctl --user disable --now hifuu`，如果安装了独立代理，再执行 `systemctl --user disable --now hifuu-proxy` |

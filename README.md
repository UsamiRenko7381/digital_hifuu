# 秘封俱乐部——数字生命计划

**Hifuu** 是一个在终端和浏览器里运行的《东方 Project》同人对话项目。你可以单独和宇佐见莲子、玛艾露贝莉·赫恩（梅莉）聊天，也可以只给她们一个话题，坐在一旁听她们聊下去。

[离线试聊](#离线试聊) · [接入 Gemini](#接入-gemini) · [彻夜长谈](#彻夜长谈) · [编写角色卡](#编写角色卡) · [Linux 部署](#linux-本机部署) · [Windows 与 SSH](server/README.md)

> **梅莉**　莲子，这趟车刚才是不是已经停过这一站了？  
> **莲子**　第三次了。  
> **梅莉**　……那你怎么不早说？  
> **莲子**　第二次的时候，你睡得正香嘛。

*一段手写的「彻夜长谈」示例。试着把「末班车第三次停靠同一座车站」交给她们，看看接下来谁会先提议下车。*

## 谁知道哪件事

莲子和梅莉共用一份过去的经历。至于今天发生了什么，就看你把话说给了谁。

| 你做的事 | 下一次聊天时 |
| --- | --- |
| 私下告诉莲子「我给梅莉订了生日蛋糕」 | 切换到梅莉，她的对话里没有这条消息 |
| 选择「本轮两人可见」，约她们明天下午三点去咖啡馆 | 只有选中的人回答，双方都能看到这轮约定。发送后自动恢复私聊 |
| 按 Ctrl+N 新建会话 | 两人仍有角色卡里的共同经历，上一场的蛋糕和约定留在旧会话里 |
| 把「咖啡馆只剩最后一块草莓蛋糕」交给两人长谈 | 莲子先开口，梅莉接话。这场长谈有独立记录，两人都读不到你的私聊 |

每次请求只带上发言人的角色卡、共同背景和当前可见的最近 **12 轮**记录。共享发言只参考共享历史。更早的内容仍可翻阅，模型不会自动读到整本聊天记录。

## 离线试聊

无需 API Key。离线模式用占位回复显示角色和可见历史条数，可以先验证记忆边界、会话切换和长谈导出。要生成自然语言对话，请[接入 Gemini](#接入-gemini)。

### Linux 本机部署

以下命令在 Bash 中执行。Ubuntu 缺少依赖时，先运行 `sudo apt update` 和 `sudo apt install -y git python3 ca-certificates tar`。已下载源码的读者直接进入含有 `characters/`、`eval/`、`server/` 的目录。

```bash
git clone https://github.com/UsamiRenko7381/digital_hifuu.git
cd digital_hifuu
```

第一次运行需要三份角色资料。下面的命令仅在目录不存在时写入简短示例，保留已有角色卡。

```bash
cards='秘封俱乐部角色卡'
if [ ! -e "$cards" ] && mkdir "$cards"; then
    printf '%s\n' '你是梅莉。你总能看出风景里微妙的异样，喜欢一本正经地逗莲子。' > "$cards/01_merry.md"
    printf '%s\n' '你是莲子。听到有趣的传闻，你总想拉上梅莉去实地验证。' > "$cards/02_renko.md"
    printf '%s\n' '莲子和梅莉在京都读大学，两人组成了秘封俱乐部。用简体中文自然交谈，只说自己的台词。' > "$cards/03_world.md"
fi
python3 -B -X utf8 server/hifuu.py --check
```

看到三份正文的字数后，启动终端。把 `-renko` 换成 `-merry` 就能从梅莉开始。

```bash
python3 -B -X utf8 server/tui.py -renko --demo
```

**试试记忆隔离。** 在新会话里私聊莲子一句，再按 Tab 切到梅莉，私聊她一句。两次都应显示「本轮可见 0 轮历史」。接着向梅莉发送一条两人可见的约定，再私聊莲子。这次莲子应该看到 **2 轮**历史。

<details>
<summary><strong>Windows 本机预览</strong> · 展开 PowerShell 步骤</summary>

在 PowerShell 中克隆仓库。如果已下载 ZIP，请解压后直接进入项目根目录。

```powershell
git clone https://github.com/UsamiRenko7381/digital_hifuu.git
Set-Location digital_hifuu
```

按 [Windows 指南第 1 节](server/README.md) 的 PowerShell 命令创建三份示例卡并打开网页预览。若想体验终端，完成角色卡准备后执行以下命令。

```powershell
python -B -X utf8 server/tui.py -merry --demo
```

Windows 可以直接运行离线终端和本机网页。正式终端聊天通过 `--ssh` 连接 Linux 主机，输入、编辑和滚动在本机完成，无需 WSL。

</details>

<details>
<summary><strong>浏览器预览</strong> · 只在本机监听</summary>

```bash
python3 -B -X utf8 server/hifuu.py --demo
```

打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。按 Ctrl+C 停止。Windows 将 `python3` 换成 `python`。配置密钥后去掉 `--demo` 可启用正式聊天。网页支持角色切换、私聊、共享和历史会话，彻夜长谈在终端内使用。

</details>

## 接入 Gemini

1. 确认账号、地区和用途符合 [Gemini API 的使用条件](https://ai.google.dev/gemini-api/terms)，在 [Google AI Studio](https://aistudio.google.com/apikey) 准备密钥。
2. 在 Linux 项目根目录运行 `python3 -B -X utf8 server/tui.py --config`，填写 API Key 和可用的模型 ID。直连时将代理端口保留为 `0`，选「保存并返回」。
3. 下次运行 `python3 -B -X utf8 server/tui.py -renko` 即可。没有内置订阅时可按 Esc 跳过代理菜单。按 Ctrl+G 可以随时修改设置。

程序优先读取环境变量 `GEMINI_API_KEY`。也可以在运行端的 `~/.config/hifuu/config.ini` 保存密钥。网页进程需要重启才能加载新设置。演示与正式会话分库存储，切换后旧记录仍在。

## 彻夜长谈

按 **Tab → 角色 → 彻夜长谈**，输入一个话题并按 Enter。你只负责出题，之后两人轮流发言。可以从[这些测试话题](eval/dialogues.md#彻夜长谈冒烟测试)里挑一个。

> [!IMPORTANT]
> 正式模式显示额度提醒，约 3 秒后自动开始，默认没有条数上限。每条发言都会请求模型。第一次试用建议先在「发言条数」选择 **2 条**，让两人各说一句。

| 操作 | 效果 |
| --- | --- |
| 空格 | 暂停或继续。已经发出的请求会先完成 |
| Esc | 关闭菜单，或在长谈界面停止并导出全文，底部显示文件绝对路径 |
| ↑ ↓、PgUp、PgDn | 查看之前的消息。Ctrl+T 回到最新一条 |
| Tab → 会话 → 打开会话 | 找回标有「〔长谈〕」的记录。打开后先暂停，按 Enter 继续 |
| Ctrl+C | 退出程序，导出已经显示的长谈内容 |

遇到 HTTP 503 时，终端会对当前发言最多重试 4 次。遇到 429 时长谈暂停，待额度或速率限制恢复后再继续。

## 编写角色卡

仓库提供[角色卡模板](characters/template.md)和[对话测试题](eval/dialogues.md)。改写示例卡时，可以先让两个人遇到同一件小事。比如，明明还没到发车时间，站台上的人却全走了。莲子会先看表，梅莉会先看哪里？把各自的第一反应写进卡里，再用同一个话题试聊。

| 本地文件 | 写什么 |
| --- | --- |
| `秘封俱乐部角色卡/01_merry.md` | 梅莉会先留意什么、怎样调侃莲子、哪些事只有她知道 |
| `秘封俱乐部角色卡/02_renko.md` | 莲子如何验证猜想、什么时候会改口、她习惯怎样提出邀请 |
| `秘封俱乐部角色卡/03_world.md` | 两人共同的经历、生活环境和交流习惯 |

文件使用 UTF-8 编码。每个前缀 `01_`、`02_`、`03_` 各保留一份非空的 `.md` 文件即可。程序每轮重新读取角色卡，修改后可新建会话比较效果。安装版读取 `~/.local/share/hifuu/app/秘封俱乐部角色卡/` 中的副本。

## 设备要求

Hifuu 在本机管理会话和界面，模型推理由 Gemini 完成。以下是单人使用时的整机建议，未经最低配置压测。

| 项目 | 建议 |
| --- | --- |
| 处理器与内存 | 64 位双核，纯终端主机 4 GB，兼用桌面和浏览器时 8 GB。无需独显或 CUDA |
| 磁盘 | 全新安装 Ubuntu Server 建议给系统盘留 25 GB。已有系统只需留出程序、会话和备份空间 |
| 运行环境 | 推荐 Python 3.12 及以上，使用标准库。Linux 终端需要 `curses`，存档需要 `sqlite3` |
| 终端 | UTF-8、中文字体，至少 54 列 × 14 行，建议 80 列 × 24 行以上 |
| 网络 | 离线演示无需模型服务。在线对话需要运行端能访问 Gemini。远程访问可通过局域网或 ZeroTier 使用 SSH，无需公网 IP |

## 安装与远程访问

<details>
<summary><strong>在 Linux 安装 hifuu 命令</strong> · 可选</summary>

先按上文准备角色卡。在项目根目录用普通用户运行以下命令。它复用部署程序，在本机安装启动器和一份独立的程序副本。已有安装时会停下，避免覆盖修改过的角色卡。

```bash
python3 -B -X utf8 - <<'PY'
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, "server")
import deploy

app = Path.home() / ".local/share/hifuu/app"
if app.exists() or app.is_symlink():
    raise SystemExit("已存在安装目录，请先检查和备份角色卡。")
subprocess.run(["/bin/sh", "-c", deploy.INSTALL], input=deploy.bundle(), check=True)
PY
```

安装日志会出现 `[SSH]`，这一步在本机完成。缺少可选代理内核不影响直连和演示。

```bash
export PATH="$HOME/.local/bin:$PATH"
hifuu -renko --demo
```

以后可以直接使用 `hifuu --config`、`hifuu -renko` 或 `hifuu -merry`。如果新终端找不到命令，使用完整路径 `~/.local/bin/hifuu`。

</details>

<details>
<summary><strong>从另一台电脑连接 Ubuntu</strong> · SSH、ZeroTier 与网页隧道</summary>

主机需要安装 OpenSSH 服务。两台电脑在同一局域网或已授权的 ZeroTier 网络中时，可按 [Windows 与 Ubuntu 部署指南](server/README.md) 检查连接。以下 Bash 命令也可从 Linux 客户端使用，请先替换示例用户名和地址。

```bash
remote='hifuu@192.0.2.10'
python3 -B -X utf8 server/deploy.py "$remote" --check-ssh
```

首次从另一台电脑部署时，先在客户端准备好角色卡，再执行 `python3 -B -X utf8 server/deploy.py "$remote" --terminal-only`。完整部署会覆盖远端同名角色卡，已有安装请先备份或只更新程序。

| 使用方式 | 在客户端运行 |
| --- | --- |
| 登录后直接聊天 | `ssh -t "$remote" '~/.local/bin/hifuu -renko'` |
| 本地输入，按 Enter 后整条发送 | `python3 -B -X utf8 server/tui.py --ssh "$remote" -merry` |
| 访问已启动的远端网页 | `python3 -B -X utf8 server/deploy.py "$remote" --connect`，保持连接并打开 [本机隧道入口](http://127.0.0.1:18765/) |

</details>

## 数据与隐私

这是个人使用的程序。角色可见范围只决定发给模型的上下文，同一系统账号下的使用者可以打开该账号保存的会话。网页没有独立登录，建议保持回环监听，通过 SSH 隧道访问。

- **正式聊天**会将当前角色卡、共同背景、当前输入及近期可见历史发送给 Gemini。请勿把凭据写进角色卡。
- **本机存档**使用明文 SQLite，位于 `~/.local/share/hifuu/`。正式库为 `chats.sqlite3`，演示库为 `demo.sqlite3`。
- **长谈导出**位于运行界面的设备上。Windows 本地输入模式保存在 `%USERPROFILE%\.local\share\hifuu\exports\`，直接登录 Linux 运行时保存在 `~/.local/share/hifuu/exports/`。
- **密钥和可选代理配置**保存在 `~/.config/hifuu/`。不要把该目录、私人角色卡、聊天库或导出记录提交到仓库。

---

本项目是《东方 Project》的非官方二次创作。原作相关权利归上海爱丽丝幻乐团及相应权利人所有。仓库不附带官方 CD 文本、完整译文或私人角色卡。

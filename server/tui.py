"""秘封俱乐部 SSH 终端。直接使用 hifuu 的配置、角色卡和会话库。"""
import argparse
from concurrent.futures import Future
from contextlib import suppress
import locale
import os
import random
import signal
import sqlite3
import sys
import tempfile
import threading
import time
import unicodedata
import uuid

import clash
import hifuu
import terminal_link

if os.name == "nt":
    import win_terminal as curses
else:
    import curses


def clean(text):
    """不允许来自聊天记录的终端控制序列参与绘制。"""
    return "".join(c if c.isprintable() else " " for c in text)


def width(c):
    if unicodedata.combining(c):
        return 0
    return 2 if unicodedata.east_asian_width(c) in "WF" else 1


def fit(text, limit):
    n = 0
    for i, char in enumerate(text):
        n += width(char)
        if n > limit:
            return text[:i]
    return text


def wrap(text, limit):
    for line in text.split("\n"):
        chars, n = [], 0
        for char in clean(line):
            size = width(char)
            if n + size > limit:
                yield "".join(chars)
                chars, n = [], 0
            chars.append(char)
            n += size
        yield "".join(chars)


class Editor:
    def __init__(self, value=""):
        self.value = value
        self.pos = len(value)

    def handle(self, key, limit=2000):
        value, i = self.value, self.pos
        if key in (curses.KEY_HOME, "\x01"):
            self.pos = 0
        elif key in (curses.KEY_END, "\x05"):
            self.pos = len(value)
        elif key == curses.KEY_LEFT:
            self.pos = max(i - 1, 0)
        elif key == curses.KEY_RIGHT:
            self.pos = min(i + 1, len(value))
        elif key in (curses.KEY_BACKSPACE, "\x7f", "\b") and i:
            self.value, self.pos = value[:i-1] + value[i:], i - 1
        elif key == curses.KEY_DC:
            self.value = value[:i] + value[i+1:]
        elif key == "\x15":
            self.value, self.pos = "", 0
        elif isinstance(key, str) and key.isprintable() and len(value) < limit:
            self.value, self.pos = value[:i] + key + value[i:], i + 1

    def visible(self, limit, secret=False):
        text = "*" * len(self.value) if secret else self.value
        left = fit(text[:self.pos][::-1], limit - 1)[::-1]
        return fit(left + text[self.pos:], limit), sum(map(width, left))


# 每组条目用动作名绑定，键盘和鼠标共用同一份菜单。
MENUS = (
    ("角色", (("renko", "莲子"), ("merry", "梅莉"), ("night", "彻夜长谈"))),
    ("会话", (("new", "新建会话    ^N"), ("open", "打开会话"),
              ("top", "最早的记录"), ("bottom", "回到最新    ^T"))),
    ("可见范围", (("private", "私聊"), ("shared", "本轮两人可见"))),
    ("设置", (("gemini", "Gemini 设置    ^G"), ("proxy", "Clash 订阅与节点 ^P"))),
    ("退出", (("back", "返回聊天"), ("quit", "退出终端    ^C"))),
)
NIGHT_LIMITS = (0, 2, 6, 12, 30)  # 0 表示持续长谈
NIGHT_MENUS = (
    MENUS[0], MENUS[1],
    ("发言条数", tuple((f"batch{n}", f"{n} 条  ·  各 {n//2} 条" if n else "持续长谈") for n in NIGHT_LIMITS)),
    *MENUS[3:],
)
MAX_RETRIES = 4


def retry_plan(failure, retry):
    """503 退避与随机错峰。按服务器建议等待更长时间，不占用会话锁。"""
    base = 5 * 2 ** (retry - 1)
    seconds = max(failure.retry_after, base + random.randint(0, base // 4))
    return seconds, f"HTTP 503 · 等待 {seconds} 秒后重试 {retry}/{MAX_RETRIES}"


def editor_lines(editor, limit, height):
    """按显示列换行，光标在满行末尾时另起一行。"""
    rows = [""]
    col = 0
    for index, char in enumerate(editor.value + " "):
        size = width(char)
        if col + size > limit:
            rows.append("")
            col = 0
        if index == editor.pos:
            y, x = len(rows)-1, col
        if index < len(editor.value):
            rows[-1] += char
        col += size
    start = max(0, y - height + 1)
    return rows[start:start+height], y-start, x


def export_night(rows):
    """在运行界面的电脑写一份独立的 UTF-8 快照，不输出聊天库中的其他会话。"""
    folder = (hifuu.DATA / "exports").absolute()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder,
                                     prefix=time.strftime("%Y%m%d-"),
                                     suffix=".txt", delete=False) as file:
        file.write(f"彻夜长谈\n话题：{rows[0]['question']}\n")
        for row in rows:
            file.write(f"\n{hifuu.NAMES[row['target']]}：{row['reply']}\n")
        return file.name


class Terminal:
    def __init__(self, screen, args, backend, status):
        self.win = screen
        self.demo = args.demo
        self.local = bool(args.ssh)
        self.target = args.target
        self.backend, self.status = backend, status
        self.menu = None
        self.drawn_menu = None
        self.item = 0
        self.batch = 0
        self.popup_drawn = False
        self.night = False
        self.pending = None
        self.private_session = None
        self.open_session()
        self.accent = self.renko_accent = self.merry_accent = curses.A_BOLD
        self.merry_line = curses.A_BOLD
        self.merry_bg = self.chrome = 0
        self.paper, self.ink = curses.A_REVERSE, curses.A_BOLD
        if curses.has_colors():
            with suppress(curses.error):
                if os.name != "nt":
                    curses.start_color()
                white = 15 if curses.COLORS >= 16 else curses.COLOR_WHITE
                curses.init_pair(2, curses.COLOR_BLACK, white)
                curses.init_pair(3, white, curses.COLOR_BLACK)
                self.chrome = curses.color_pair(3)
                self.paper, self.ink = curses.color_pair(2), self.chrome | curses.A_BOLD
                # 256 色终端使用深紫色与浅紫白，基础 8 色终端沿用系统调色板。
                purple = 54 if curses.COLORS >= 256 else curses.COLOR_MAGENTA
                lavender = 225 if curses.COLORS >= 256 else curses.COLOR_WHITE
                curses.init_pair(4, white, purple)
                curses.init_pair(5, lavender, purple)
                self.merry_bg = curses.color_pair(4)
                self.merry_accent |= curses.color_pair(5)
                if os.name != "nt":
                    curses.use_default_colors()
                curses.init_pair(1, curses.COLOR_CYAN, -1)
                self.renko_accent |= curses.color_pair(1)
                curses.init_pair(6, 183 if curses.COLORS >= 256 else curses.COLOR_MAGENTA, -1)
                self.merry_line |= curses.color_pair(6)
        if os.name != "nt":
            with suppress(curses.error, AttributeError):
                curses.mouseinterval(0)
                curses.mousemask(curses.BUTTON1_PRESSED | curses.BUTTON4_PRESSED |
                                 getattr(curses, "BUTTON5_PRESSED", 0))

    def open_session(self, session=None, *, night=False):
        # 新会话和未发送的草稿只在界面进程中存在。
        rows = self.backend.call("history", session=session) if session else []
        if session:
            night = session.startswith(hifuu.NIGHT_PREFIX)
        if night and not self.night:
            self.private_session = self.session, self.rows, self.input, self.scroll
        elif not night:
            self.private_session = None
        self.night = night
        self.menus = NIGHT_MENUS if night else MENUS
        self.rows = rows
        self.session = session or (hifuu.NIGHT_PREFIX if night else "") + uuid.uuid4().hex
        self.playing = False
        self.warn_on_start = True
        self.retries = 0
        self.left = 0
        self.next_line = 0
        self.stopping = False
        self.saved_path = None
        self.input = Editor()
        self.shared = False
        self.scroll = 0
        self.notice = ""
        self.line_width = None
        self.fresh_session = True

    def put(self, y, x, text, style=0):
        if 0 <= y < self.h and 0 <= x < self.w:
            limit = self.w - x - int(y == self.h-1)
            self.win.addstr(y, x, fit(clean(text), limit), style)

    def begin(self, chat=False):
        purple = chat and not self.night and self.target == "merry"
        self.win.bkgdset(" ", self.merry_bg if purple else 0)
        self.accent = self.merry_accent if purple else self.renko_accent
        while True:
            self.h, self.w = self.win.getmaxyx()
            self.win.erase()
            with suppress(curses.error):
                curses.curs_set(0)
            if self.h >= 14 and self.w >= 54:
                return
            self.put(0, 0, "请将窗口放大到 54 列 × 14 行，Ctrl+C 退出")
            self.win.refresh()
            self.win.get_wch()

    def field(self, y, x, editor, secret=False):
        line, cursor = editor.visible(self.w - x - 1, secret)
        self.put(y, x, line)
        self.win.move(y, x + cursor)
        with suppress(curses.error):
            curses.curs_set(1)

    def read(self):
        self.win.refresh()
        if self.playing or self.pending is not None:
            # 等待单条回复时不阻塞滚动或暂停，也不做定时整屏刷新。
            self.win.timeout(100)
            try:
                while True:
                    try:
                        key = self.win.get_wch()
                        break
                    except curses.error:
                        ready = self.pending.done() if self.pending is not None else time.monotonic() >= self.next_line
                        if ready:
                            return None
            finally:
                self.win.timeout(-1)
        else:
            key = self.win.get_wch()
        return "\n" if key in ("\r", curses.KEY_ENTER) else key

    def checked(self):
        if self.night:
            return "night", f"batch{self.batch}"
        return self.target, "shared" if self.shared else "private"

    def draw_bar(self):
        self.put(0, 0, " " * self.w, self.paper)
        x = 1
        self.tabs = []
        for n, (title, _) in enumerate(self.menus):
            pad = "  " if self.w >= 70 else " "
            name = pad + title + pad
            end = x + sum(map(width, name))
            self.tabs.append((x, end))
            self.put(0, x, name, self.ink if self.menu == n else self.paper)
            x = end + 1
        self.put(0, self.w - 12, "秘封俱乐部", self.paper | curses.A_BOLD)
        mode = "本轮两人可见" if self.shared else "私聊"
        model = self.status["model"] if self.status["online"] else "离线联调"
        if self.night:
            limit = f"每次 {self.batch} 条" if self.batch else "持续长谈"
            info = ["彻夜长谈", f"已说 {len(self.rows)} 条" if self.rows else limit]
        else:
            info = [hifuu.NAMES[self.target], mode]
        if self.local:
            info.append("本地输入")
        if self.status["required"]:
            info.append("Clash 已开" if self.status["running"] else "Clash 已停")
        self.put(1, 0, " " * self.w, self.chrome)
        self.put(1, 2, "  /  ".join(info + [model]), self.chrome)
        self.put(2, 0, " " + "─" * (self.w - 2) + " ", self.chrome | curses.A_DIM)

    def draw_menu(self):
        entries = self.menus[self.menu][1]
        span = max(sum(map(width, label)) for _, label in entries) + 6
        x = min(self.tabs[self.menu][0], self.w - span)
        self.popup = (x, x+span)
        self.put(1, x, "┌" + "─"*(span-2) + "┐", self.paper)
        checked = self.checked()
        for i, (action, label) in enumerate(entries):
            tag = " * " if action in checked else "   "
            rest = " " * (span - 5 - sum(map(width, label)))
            self.put(i+2, x, "│", self.paper)
            self.put(i+2, x+1, tag+label+rest, self.ink if self.item == i else self.paper)
            self.put(i+2, x+span-1, "│", self.paper)
        self.put(2+len(entries), x, "└" + "─"*(span-2) + "┘", self.paper)

    def draw_quota_popup(self):
        span = 48
        x, y = (self.w-span)//2, (self.h-6)//2
        mode = f"本次最多 {self.batch} 条" if self.batch else "持续长谈，无条数上限"
        cost = ("每条发言都会请求模型，可能产生费用。" if self.status["online"]
                else "当前为离线演示，不消耗 API 额度。")
        self.put(y, x, "┌" + "─"*(span-2) + "┐", self.paper)
        for i, line in enumerate(("请注意额度消耗", mode, cost, "即将自动开始   Esc 取消"), 1):
            pad = span - 2 - sum(map(width, line))
            self.put(y+i, x, "│" + " "*(pad//2) + line + " "*(pad-pad//2) + "│",
                     self.ink if i == 1 else self.paper)
        self.put(y+5, x, "└" + "─"*(span-2) + "┘", self.paper)

    def draw_history(self):
        # 缓存换行后的文本。打字和翻页都不重复排版整段历史。
        if self.line_width != self.w:
            self.lines = []
            for row in self.rows:
                self.append_lines(row)
            self.line_width = self.w
        self.max_scroll = max(0, len(self.lines) - self.room)
        self.scroll = min(self.max_scroll, max(0, self.scroll))
        if not self.lines:
            if self.night:
                self.put(4, 2, "彻夜长谈   莲子与梅莉", self.accent)
                self.put(6, 2, "写下一个话题，两人会轮流聊下去。")
                limit = f"各说 {self.batch//2} 条" if self.batch else "持续生成"
                self.put(7, 2, f"{limit}。空格暂停，Esc 停止并保存。")
                return
            self.put(4, 2, f"新会话   今晚，想和{hifuu.NAMES[self.target]}聊点什么？", self.accent)
            self.put(6, 2, "按 Tab 打开菜单，切换角色或继续旧会话。")
            if self.demo:
                self.put(7, 2, "离线演示，不会发送请求给 Gemini。")
            elif not self.status["online"]:
                self.put(7, 2, "按 Ctrl+G 配置 Gemini，Ctrl+P 管理 Clash。")
            return
        start = self.max_scroll - self.scroll
        for y, (text, speaker) in enumerate(self.lines[start:start+self.room], 3):
            style = self.accent if speaker else 0
            if self.night and speaker == "merry":
                style = self.merry_line
            self.put(y, 2, text, style)
        if self.max_scroll:
            thumb = max(1, self.room * self.room // len(self.lines))
            pos = round((self.room-thumb) * start / self.max_scroll)
            for i in range(self.room):
                active = pos <= i < pos+thumb
                self.put(i+3, self.w-2, "█" if active else "│", self.accent if active else curses.A_DIM)

    def append_lines(self, row):
        if self.lines:
            self.lines.append(("", None))
        if row["question"]:
            scope = "共同记录" if row["shared"] else "私聊"
            label = "话题" if self.night else f"你 〔{scope}〕"
            self.lines.extend((s, None) for s in wrap(f"{label}  {row['question']}", self.w-5))
            if self.night:
                self.lines.append(("", None))
        speaker = row["target"]
        self.lines.extend((s, speaker) for s in wrap(f"{hifuu.NAMES[speaker]}  {row['reply']}", self.w-5))

    def draw_editor(self):
        if self.night and (self.rows or self.playing or self.pending is not None):
            if self.saved_path:
                for i, text in enumerate(self.saved_lines):
                    self.put(self.edit_top+i, 2, text, self.accent)
                return
            if not self.rows or self.scroll < self.max_scroll:
                topic = self.rows[0]["question"] if self.rows else self.input.value
                self.put(self.edit_top, 2, "话题  " + topic)
            if self.stopping:
                action = "本条返回后停止并导出。"
            elif self.pending is not None and not self.playing:
                action = "本条返回后暂停，不再发送下一条。"
            elif self.playing:
                action = f"本次剩余 {self.left} 条" if self.batch else "持续长谈中"
            else:
                amount = f" {self.left or self.batch} 条" if self.batch else "长谈"
                action = f"Enter 继续{amount}   Ctrl+N 换话题"
            self.put(self.edit_top + int(not self.rows or self.scroll < self.max_scroll), 2, action, self.accent)
            return
        rows, y, x = editor_lines(self.input, self.w-6, self.edit_height)
        for i in range(self.edit_height):
            self.win.move(self.edit_top+i, 4)
            self.win.clrtoeol()
            if i < len(rows):
                self.put(self.edit_top+i, 4, rows[i])
        if self.menu is None:
            self.win.move(self.edit_top+y, 4+x)
            with suppress(curses.error):
                curses.curs_set(1)

    def draw(self):
        self.begin(chat=True)
        show_popup = self.playing and self.warn_on_start
        if self.popup_drawn and not show_popup:
            self.win.redrawln(0, self.h)
        self.popup_drawn = show_popup
        # 下拉框边缘可能只盖住汉字的一列。ncurses 的差分刷新会把另
        # 一列当成未改变，导致 SSH 客户端看到半个字或空格。整行重画
        # 旧菜单覆盖区，输入和菜单内部移动仍只刷新有变化的内容。
        if self.fresh_session:
            self.win.redrawln(1, 7)
        elif self.drawn_menu is not None and self.drawn_menu != self.menu:
            self.win.redrawln(1, len(self.menus[self.drawn_menu][1]) + 2)
        self.drawn_menu = self.menu
        self.fresh_session = False
        self.edit_height = 2 if self.h < 22 else 3
        if self.saved_path:
            self.saved_lines = list(wrap("对话保存至 " + self.saved_path, self.w-4))
            self.edit_height = min(self.h-6, max(self.edit_height, len(self.saved_lines)))
        self.edit_top = self.h - self.edit_height - 1
        self.room = self.edit_top - 4
        self.draw_bar()
        self.draw_history()
        self.put(self.edit_top-1, 1, "─" * (self.w - 2), curses.A_DIM)
        info = self.notice
        if self.scroll:
            info = f"距底部 {self.scroll} 行  ^T 回到最新" + ("  " + info if info else "")
        if info:
            self.put(self.edit_top-1, 2, " " + info + " ", self.accent)
        if not self.night or (not self.rows and not self.playing and self.pending is None):
            self.put(self.edit_top, 2, ">", self.accent)
        if self.menu is not None:
            self.draw_menu()
            hint = "← → 切换   ↑ ↓ 选择   Enter 确认   Esc 返回"
        elif self.night:
            if self.playing or self.pending is not None:
                hint = "空格 暂停   Esc 停止并保存   ↑↓ 滚动"
            elif self.rows:
                hint = "Tab 菜单   Enter 继续   Esc 保存   ^N 换话题"
            else:
                hint = "Tab 菜单   Enter 开始长谈   ^U 清空   ^C 退出"
        elif self.w >= 74:
            hint = "Tab 菜单   ↑ ↓ 滚动   PgUp/Dn 翻页   ^T 最新   Enter 发送   ^C 退出"
        else:
            hint = "Tab 菜单  ↑↓ 滚动  PgUp/Dn 翻页  Enter 发送  ^C 退出"
        self.put(self.h-1, 1, hint, 0 if self.night or self.target == "merry" else curses.A_DIM)
        self.draw_editor()
        if show_popup:
            self.draw_quota_popup()

    def choose(self, title, entries, selected=0, hint=""):
        while True:
            self.begin()
            self.put(0, 2, title, self.accent)
            count = self.h - 6
            start = max(0, selected - count + 1)
            for i in range(start, min(len(entries), start + count)):
                self.put(2 + i-start, 2, (" > " if i == selected else "   ") + entries[i],
                         curses.A_REVERSE if i == selected else 0)
            for i, line in enumerate(list(wrap(hint, self.w - 4))[:2]):
                self.put(self.h - 3 + i, 2, line)
            self.put(self.h - 1, 2, "↑ ↓ 选择   Enter 确认   Esc 返回")
            key = self.read()
            if key == "\x1b":
                return None
            if key == "\n":
                return selected
            if key in (curses.KEY_UP, curses.KEY_BTAB):
                selected = (selected - 1) % len(entries)
            elif key in (curses.KEY_DOWN, "\t"):
                selected = (selected + 1) % len(entries)
            elif key in (curses.KEY_NPAGE, curses.KEY_PPAGE):
                selected = min(len(entries)-1, max(0, selected + (count if key == curses.KEY_NPAGE else -count)))

    def edit(self, title, value="", secret=False, *, subscription=False):
        editor = Editor(value)
        while True:
            self.begin()
            self.put(0, 2, ("Clash  /  " if subscription else "Gemini  /  ") + title, self.accent)
            if subscription:
                self.put(2, 2, "粘贴 HTTPS 链接，输入以星号显示。" if secret else "请输入 Ubuntu 上的文件路径。")
            else:
                self.put(2, 2, "输入新密钥，留空保留原值。输入以星号显示。" if secret else "Ctrl+U 清空输入")
            self.put(4, 2, "> ")
            self.put(self.h - 1, 2, "Enter 下一步   Ctrl+U 清空   Esc 取消" if subscription else
                     "Enter 暂存   Esc 取消   返回配置页选择保存后生效")
            self.field(4, 4, editor, secret)
            key = self.read()
            if key == "\x1b":
                return None
            if key == "\n":
                return editor.value.strip()
            editor.handle(key, 8192 if subscription else 512)

    def progress(self, text):
        self.begin()
        self.put(2, 2, text)
        self.win.refresh()

    def proxy_menu(self, first=False, hint=""):
        if self.demo:
            self.notice = "--demo 不启动 Clash，也不读取订阅。"
            return
        while True:
            nodes = self.backend.call("nodes")
            title = "Clash  /  尚未配置内置订阅"
            if nodes["port"]:
                title = f"Clash  /  已启动  127.0.0.1:{nodes['port']}"
            elif self.status["required"]:
                title = "Clash  /  内置订阅未能启动"
            actions = {"url": "输入 HTTPS 订阅链接", "file": "导入服务器上的节点文件"}
            if nodes["old"]:
                actions["old"] = "导入原独立服务的本地节点副本"
            if nodes["port"]:
                actions["select"] = "切换节点"
            if self.status["required"]:
                actions["retry"] = "重新启动内置 Clash"
                actions["clear"] = "停止并清除内置订阅"
            actions["skip"] = "跳过，进入聊天" if first else "返回聊天"
            if first and not self.status["required"] and self.status["port"]:
                actions["skip"] = f"跳过，沿用外部代理端口 {self.status['port']}"
            index = self.choose(title, list(actions.values()), hint=hint or "配置后随终端启停。仅在获准的网络中使用。")
            if index is None or list(actions)[index] == "skip":
                if self.status["required"] and not nodes["port"]:
                    self.notice = "内置代理未运行，Gemini 暂停。Ctrl+P 重试。"
                return
            action = list(actions)[index]
            hint = ""
            try:
                if action == "clear":
                    if self.choose("清除后恢复 Gemini 原有端口或直连", ["取消", "停止并清除"]) != 1:
                        continue
                    self.status = self.backend.call("forget")
                    self.notice = "已清除内置订阅，恢复 Gemini 原网络配置。"
                    return
                if action == "select":
                    names = nodes["names"]
                    index = self.choose("Clash  /  选择节点", names, names.index(nodes["selected"]))
                    if index is None:
                        continue
                    self.status = self.backend.call("select", name=names[index])
                    self.notice = "已切换节点。"
                    return
                if action == "retry":
                    self.progress("正在加载已保存的节点…")
                    self.status = self.backend.call("restore")
                else:
                    remote = action == "url"
                    value = ""
                    if action != "old":
                        value = self.edit("订阅链接" if remote else "节点文件", secret=remote, subscription=True)
                        if not value:
                            continue
                    title = "将联网下载订阅并在服务器保存节点" if remote else "将导入文件并在服务器保存节点"
                    if self.choose(title, ["取消", "保存并启动 Clash"],
                                   hint="仅使用可信来源。成功后替换原内置订阅。") != 1:
                        continue
                    self.progress("正在从服务器下载订阅…" if remote else "正在读取节点文件…")
                    self.status = self.backend.call("install", source=action, value=value)
                self.notice = f"Clash 已启动，共 {self.status['count']} 个节点。Ctrl+P 切换。"
                return
            except (hifuu.Problem, clash.ProxyError) as exc:
                hint = str(exc)
                if hint.startswith("下载失败"):
                    hint += " 可用 Windows 端 setup_proxy.py --tui 导入。"
            except (OSError, ValueError, RuntimeError):
                hint = "无法应用订阅，请检查文件、权限及内核。"

    def configure(self):
        if self.demo:
            self.notice = "当前为 --demo，去掉该参数后可配置 Gemini。"
            return
        original = self.backend.call("settings")
        key, model, port = None, original["model"], str(original["port"])
        env = original["env"]
        selected = 0
        default_hint = ("环境变量覆盖文件密钥。请先 unset GEMINI_API_KEY。" if env else
                        "保存前可测试当前草稿。Esc 放弃本次更改。")
        if self.status["required"] and not env:
            default_hint = "内置 Clash 优先。手动端口仅在清除订阅后生效。"
        hint = default_hint
        while True:
            has_key = original["has_key"] if key is None else bool(key)
            state = "已设置" if has_key else "未设置"
            options = [f"API Key       {state}（文件）", "模型 ID       " + model,
                       "HTTP 代理端口 " + (port if port != "0" else "0  直连"),
                       "测试连接（可能计费）", "清除文件中的密钥", "保存并返回"]
            selected = self.choose("秘封俱乐部  /  Gemini 设置", options, selected, hint)
            if selected is None:
                self.notice = "未保存更改。"
                return
            hint = default_hint
            if selected == 0:
                key = self.edit("API Key", secret=True) or key
            elif selected == 1:
                model = self.edit("模型 ID", model) or model
            elif selected == 2:
                port = self.edit("本机 HTTP 或 mixed 端口，0 表示直连", port) or port
            elif selected == 4:
                if self.choose("清除文件密钥？保存后生效。", ["取消", "确认清除"]) == 1:
                    key = ""
            else:
                try:
                    if selected == 3:
                        if env:
                            continue
                        if not has_key:
                            hint = "请先输入 API Key。"
                            continue
                        if self.choose("发送一次测试请求？", ["取消", "测试 Gemini"],
                                       hint="仅发送简短测试语句，可能计费。") == 1:
                            self.progress("正在测试 Gemini 连接…")
                            self.backend.call("probe", key=key, model=model, port=port)
                            hint = "测试成功，Gemini 已返回文字。记得保存。"
                        continue
                    old = self.status["online"]
                    self.status = self.backend.call("save", key=key, model=model, port=port)
                    switched = old != self.status["online"]
                    if switched:
                        self.open_session()
                    self.notice = "配置已保存。" + ("已切换存档库，开始新会话。" if switched else "终端已生效。")
                    if env:
                        self.notice = "已保存，当前仍由 GEMINI_API_KEY 覆盖。"
                    return
                except hifuu.Problem as exc:
                    hint = str(exc)
                except OSError:
                    hint = "配置读写失败，请检查目录权限。"

    def activate(self, action):
        self.menu = None
        if action in hifuu.NAMES:
            if self.night:
                previous = self.private_session
                self.open_session()
                if previous:
                    self.session, self.rows, self.input, self.scroll = previous
            self.target = action
            self.shared = False
            self.notice = "当前为私聊。"
        elif action == "night":
            if not self.night:
                self.open_session(night=True)
        elif action.startswith("batch"):
            self.batch = int(action[5:])
            self.left = 0
            self.warn_on_start = True
            self.notice = f"每次最多 {self.batch} 条发言。" if self.batch else "持续长谈，Esc 停止并保存。"
        elif action == "new":
            self.open_session(night=self.night)
        elif action == "open":
            sessions = self.backend.call("sessions", include_nights=True)
            if not sessions:
                self.notice = "暂无会话，发出第一条消息后自动保存。"
                return
            labels = [("* " if s["session"] == self.session else "  ") +
                      ("〔长谈〕" if s["session"].startswith(hifuu.NIGHT_PREFIX) else "") +
                      s["title"] for s in sessions]
            item = self.choose("谈话记录  /  最新在前", labels)
            if item is not None:
                self.open_session(sessions[item]["session"])
        elif action in ("private", "shared"):
            self.shared = action == "shared"
            self.notice = "仅下一轮共享，只参考共同记录。" if self.shared else "已恢复私聊。"
        elif action in ("top", "bottom"):
            self.scroll = self.max_scroll if action == "top" else 0
        elif action == "gemini":
            self.configure()
        elif action == "proxy":
            self.proxy_menu()
        elif action == "quit":
            raise KeyboardInterrupt

    def start_night(self):
        if not self.rows and not self.input.value.strip():
            self.notice = "请先输入一个话题。"
            return
        self.playing = True
        self.left = self.left or self.batch
        self.saved_path = None
        if self.warn_on_start:
            delay = 3 if self.status["online"] else 1
            self.next_line = max(self.next_line, time.monotonic() + delay)
        self.notice = "即将开始长谈…" if self.warn_on_start else f"下一位 · {self.next_speaker()}"

    def stop_night(self):
        self.playing = False
        self.left = 0
        self.warn_on_start = True
        self.retries = 0
        self.stopping = self.pending is not None
        if self.stopping:
            self.notice = "正在收尾…"
        elif self.rows:
            if not self.saved_path:
                try:
                    self.saved_path = export_night(self.rows)
                except OSError:
                    self.notice = "导出失败，记录仍在会话库。检查本机写入权限后按 Esc 重试。"
                    return
            self.notice = f"已停止，共 {len(self.rows)} 条发言。"
        else:
            self.notice = "已停止，尚无发言可导出。"

    def advance_night(self):
        """调度只存在于前端。一次仅允许一个请求，断线后服务器不会继续发起下一条。"""
        if self.pending is not None:
            if not self.pending.done():
                return
            completed, self.pending = self.pending, None
            try:
                result = completed.result()
            except (hifuu.Problem, clash.ProxyError, OSError, sqlite3.Error) as exc:
                if self.stopping:
                    self.stop_night()
                    return
                if isinstance(exc, hifuu.Unavailable) and self.playing:
                    if self.retries < MAX_RETRIES:
                        self.retries += 1
                        delay, self.notice = retry_plan(exc, self.retries)
                        self.next_line = time.monotonic() + delay
                        return
                    self.notice = f"503 重试 {MAX_RETRIES} 次仍失败，已暂停。Enter 继续。"
                else:
                    self.notice = f"长谈暂停，{exc}" if isinstance(exc, (hifuu.Problem, clash.ProxyError)) else "长谈暂停，读写失败。"
                self.retries = 0
                self.playing = False
                return
            self.retries = 0
            row = dict(result, shared=True, question="" if self.rows else self.input.value.strip())
            old_count = len(self.lines)
            self.append_lines(row)
            self.rows.append(row)
            if self.scroll:
                self.scroll += len(self.lines) - old_count
            self.input = Editor()
            self.left = max(0, self.left-1)
            self.next_line = time.monotonic() + (5 if self.status["online"] else 0.5)
            if self.stopping:
                self.stop_night()
            elif self.batch and not self.left:
                self.playing = False
                self.warn_on_start = True
                self.notice = "本次长谈结束。按 Enter 继续，Esc 导出。"
            elif not self.playing:
                self.notice = "长谈已暂停。"
            else:
                self.notice = f"下一位 · {self.next_speaker()}"
            return
        if not self.playing or time.monotonic() < self.next_line:
            return
        self.warn_on_start = False
        args = dict(session=self.session, index=len(self.rows))
        if not self.rows:
            args["topic"] = self.input.value.strip()
        self.notice = (f"重试 {self.retries}/{MAX_RETRIES} · " if self.retries else "") + f"正在等{self.next_speaker()}开口…"
        future = self.pending = Future()

        def request():
            try:
                future.set_result(self.backend.call("night", **args))
            except Exception as exc:
                future.set_exception(exc)

        threading.Thread(target=request, name="hifuu-night", daemon=True).start()

    def next_speaker(self):
        return hifuu.NAMES[hifuu.NIGHT_SPEAKERS[len(self.rows) % 2]]

    def send(self):
        text = self.input.value.strip()
        if not text:
            return
        self.scroll = 0
        request = dict(session=self.session, target=self.target, shared=self.shared,
                       request_id=uuid.uuid4().hex, text=text)
        for attempt in range(MAX_RETRIES + 1):
            self.notice = "正在等待" + hifuu.NAMES[self.target] + "的回复…"
            self.draw()
            self.win.refresh()
            try:
                result = self.backend.call("chat", **request)
                break
            except hifuu.Unavailable as exc:
                if attempt == MAX_RETRIES:
                    self.notice = f"503 重试 {MAX_RETRIES} 次仍失败，已保留草稿。"
                    return
                delay, hint = retry_plan(exc, attempt+1)
                self.notice = hint + "   Esc 取消"
                self.draw()
                self.win.refresh()
                deadline = time.monotonic() + delay
                self.win.timeout(100)
                try:
                    while time.monotonic() < deadline:
                        with suppress(curses.error):
                            if self.win.get_wch() == "\x1b":
                                self.notice = "已取消重试，已保留草稿。"
                                return
                finally:
                    self.win.timeout(-1)
        row = dict(target=self.target, question=text, shared=self.shared, reply=result["reply"])
        self.append_lines(row)
        self.rows.append(row)
        self.input = Editor()
        self.shared = False
        self.notice = ""

    def open_menu(self, index):
        self.menu = index % len(self.menus)
        self.item = 0
        for i, (action, _) in enumerate(self.menus[self.menu][1]):
            if action in self.checked():
                self.item = i

    def mouse(self):
        try:
            _, x, y, _, buttons = curses.getmouse()
        except curses.error:
            return
        if buttons & curses.BUTTON1_PRESSED:
            if self.pending is not None:
                return
            if y == 0:
                for index, (left, right) in enumerate(self.tabs):
                    if left <= x < right:
                        self.playing = False
                        self.open_menu(index)
                        return
            if self.menu is not None and self.popup[0] <= x < self.popup[1]:
                items = self.menus[self.menu][1]
                if 2 <= y < 2+len(items):
                    self.activate(items[y-2][0])
                    return
            self.menu = None
        elif self.menu is None and 3 <= y < 3+self.room:
            if buttons & curses.BUTTON4_PRESSED:
                self.scroll += 3
            elif buttons & getattr(curses, "BUTTON5_PRESSED", 0):
                self.scroll -= 3

    def handle(self, key):
        """返回 True 表示仅编辑了草稿，可以跳过聊天记录和菜单的重绘。"""
        if key is None:
            return
        if self.night and self.menu is None:
            if key == "\x1b" and (self.playing or self.pending is not None or self.rows):
                self.stop_night()
                return
            if key in (" ", "\n") and (self.playing or self.pending is not None):
                self.playing = False
                if not self.stopping:
                    self.notice = "长谈已暂停。" if self.pending is None else "本条说完后暂停。"
                return
            if self.pending is not None and key not in (
                    curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE, curses.KEY_NPAGE,
                    curses.KEY_RESIZE, curses.KEY_MOUSE, "\x14", "\x0c"):
                return
            if key in ("\t", curses.KEY_F10, curses.KEY_BTAB, "\x0e", "\x07", "\x10"):
                if self.playing:
                    self.playing = False
                    self.notice = "长谈已暂停。"
            if key == "\n" or (key == " " and self.rows and (self.left or not self.batch)):
                self.start_night()
                return
        shortcut = {"\x07": "gemini", "\x10": "proxy", "\x0e": "new", "\x14": "bottom"}
        if key == "\x0c":  # Ctrl+L，强制重画，保留输入和滚动位置
            self.win.redrawln(0, self.h)
        elif key in shortcut:
            self.activate(shortcut[key])
        elif key == curses.KEY_MOUSE:
            self.mouse()
        elif self.menu is not None:
            items = self.menus[self.menu][1]
            if key in (curses.KEY_LEFT, curses.KEY_BTAB):
                self.open_menu(self.menu-1)
            elif key in (curses.KEY_RIGHT, "\t"):
                self.open_menu(self.menu+1)
            elif key in (curses.KEY_UP, curses.KEY_DOWN):
                self.item = (self.item + (1 if key == curses.KEY_DOWN else -1)) % len(items)
            elif key == "\n":
                self.activate(items[self.item][0])
            elif key in ("\x1b", curses.KEY_F10):
                self.menu = None
        elif key in ("\t", curses.KEY_F10, curses.KEY_BTAB):
            self.open_menu(-1 if key == curses.KEY_BTAB else 0)
        elif key in (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE, curses.KEY_NPAGE):
            step = self.room-1 if key in (curses.KEY_PPAGE, curses.KEY_NPAGE) else 1
            self.scroll += step if key in (curses.KEY_UP, curses.KEY_PPAGE) else -step
        elif key == "\n":
            self.send()
        elif key != curses.KEY_RESIZE and not (self.night and (self.rows or self.playing)):
            self.input.handle(key)
            return True

    def run(self, config=False):
        if self.status["required"]:
            self.progress("正在启动本次终端专用的 Clash…")
            try:
                self.status = self.backend.call("restore")
            except (clash.ProxyError, hifuu.Problem) as exc:
                self.proxy_menu(first=True, hint=str(exc))
        elif not self.demo and not config:
            self.proxy_menu(first=True)
        if config:
            self.configure()
        while True:
            try:
                if self.night:
                    self.advance_night()
                self.draw()
                while self.handle(self.read()):
                    self.draw_editor()
            except (hifuu.Problem, clash.ProxyError) as exc:
                self.notice = str(exc)
            except (sqlite3.Error, OSError):
                self.notice = "读写失败，请检查数据库和文件权限。"


def main():
    parser = argparse.ArgumentParser(prog="hifuu", description=__doc__)
    roles = parser.add_mutually_exclusive_group()
    roles.add_argument("-renko", "--renko", dest="target", action="store_const", const="renko",
                       help="与莲子开始新会话（默认）")
    roles.add_argument("-merry", "--merry", dest="target", action="store_const", const="merry",
                       help="与梅莉开始新会话")
    parser.set_defaults(target="renko")
    parser.add_argument("--demo", action="store_true", help="强制离线，不读取密钥")
    parser.add_argument("--config", action="store_true", help="启动时打开 Gemini 设置")
    parser.add_argument("--ssh", metavar="USER@HOST", help="在本机编辑和滚动，通过 SSH 整条发送到服务器")
    args = parser.parse_args()
    if args.demo and args.config:
        parser.error("--demo 不能与 --config 同时使用。")
    if os.name == "nt" and not (args.ssh or args.demo):
        parser.error("请使用 --ssh 用户名@服务器地址 连接 Ubuntu，或使用 --demo 在本机预览。")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.error("需要交互式终端，请先登录 SSH 或使用 ssh -t。")
    if os.name != "nt" and os.environ.get("TERM", "dumb") == "dumb":
        parser.error("当前 TERM 不支持全屏交互，请使用支持 xterm 的终端。")
    locale.setlocale(locale.LC_ALL, "")
    if os.name != "nt":
        curses.set_escdelay(80)

    def start(screen):
        app = Terminal(screen, args, backend, status)
        try:
            app.run(config=args.config)
        except KeyboardInterrupt:
            if app.night and app.rows:
                try:
                    return app.saved_path or export_night(app.rows)
                except OSError:
                    raise hifuu.Problem("导出失败，请从会话中重新打开长谈并按 Esc 保存。") from None
            raise

    def shutdown(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, shutdown)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, shutdown)

    try:
        with terminal_link.connect(args.ssh, args.demo) as backend:
            # 先在普通终端完成 OpenSSH 主机指纹确认和密码输入。
            status = backend.call("status")
            saved = curses.wrapper(start)
            if saved:
                print("对话保存至", saved)
    except KeyboardInterrupt:
        pass
    except (hifuu.Problem, terminal_link.Disconnected) as exc:
        sys.exit(str(exc))
    except curses.error:
        sys.exit("无法绘制终端，请检查 TERM、UTF-8 和终端尺寸。")
    except (OSError, sqlite3.Error):
        sys.exit("无法打开 SSH、配置或会话库，请检查权限和磁盘空间。")


if __name__ == "__main__":
    sys.exit(main())

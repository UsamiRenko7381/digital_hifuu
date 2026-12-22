"""Windows Terminal 输入和绘制。只实现 tui.py 使用的窗口操作，不依赖 WSL。"""
import ctypes as ct
from ctypes import wintypes as wt
import os
import sys


class error(Exception):
    pass


COLORS = 256
COLOR_BLACK, COLOR_CYAN, COLOR_MAGENTA, COLOR_WHITE = 0, 6, 5, 7
A_BOLD, A_REVERSE, A_DIM = 256, 512, 1024
BUTTON1_PRESSED, BUTTON4_PRESSED, BUTTON5_PRESSED = 1, 2, 4
KEY_BACKSPACE, KEY_ENTER, KEY_BTAB, KEY_F10 = 8, 13, 9, 121
KEY_PPAGE, KEY_NPAGE, KEY_END, KEY_HOME = 33, 34, 35, 36
KEY_LEFT, KEY_UP, KEY_RIGHT, KEY_DOWN, KEY_DC = 37, 38, 39, 40, 46
KEY_RESIZE, KEY_MOUSE = 256, 257
_special = {KEY_PPAGE, KEY_NPAGE, KEY_END, KEY_HOME, KEY_LEFT, KEY_UP, KEY_RIGHT,
            KEY_DOWN, KEY_DC, KEY_F10, KEY_BACKSPACE, KEY_ENTER}
_pairs = {0: (-1, -1)}
_mouse = None
_cursor = True


def has_colors():
    return True


def init_pair(index, fg, bg):
    _pairs[index] = (fg, bg)


def color_pair(index):
    return index


def curs_set(visible):
    global _cursor
    _cursor = bool(visible)


def getmouse():
    return _mouse


def _style(attr, background):
    fg, bg = _pairs[attr & 255 or background]
    codes = ["0"]
    if fg >= 0:
        codes.append(f"38;5;{fg}")
    if bg >= 0:
        codes.append(f"48;5;{bg}")
    if attr & A_BOLD:
        codes.append("1")
    if attr & A_DIM:
        codes.append("2")
    if attr & A_REVERSE:
        codes.append("7")
    return "\x1b[" + ";".join(codes) + "m"


class _Key(ct.Structure):
    _fields_ = [("down", wt.BOOL), ("repeat", wt.WORD), ("vk", wt.WORD), ("scan", wt.WORD),
                ("char", wt.WCHAR), ("flags", wt.DWORD)]


class _Mouse(ct.Structure):
    _fields_ = [("x", ct.c_short), ("y", ct.c_short), ("buttons", wt.DWORD),
                ("modifiers", wt.DWORD), ("event", wt.DWORD)]


class _Event(ct.Union):
    _fields_ = [("key", _Key), ("mouse", _Mouse)]


class _Record(ct.Structure):
    _fields_ = [("kind", wt.WORD), ("event", _Event)]


class Window:
    def __init__(self, read_record, wait_input=None):
        self.read_record = read_record
        self.wait_input = wait_input
        self.wait_ms = -1
        self.repeat = 0
        self.high = None
        self.cursor = (0, 0)
        self.bg = 0
        self.pending = {}
        self.previous = {}

    def getmaxyx(self):
        size = os.get_terminal_size(sys.stdout.fileno())
        return size.lines, size.columns

    def bkgdset(self, char, style):
        self.bg = style

    def erase(self):
        height, _ = self.getmaxyx()
        self.pending = {y: [_style(0, self.bg) + "\x1b[2K"] for y in range(height)}

    def redrawln(self, first, count):
        for y in range(first, first + count):
            self.previous.pop(y, None)

    def move(self, y, x):
        self.cursor = y, x

    def timeout(self, milliseconds):
        self.wait_ms = milliseconds

    def addstr(self, y, x, text, attr):
        self.pending.setdefault(y, []).append(f"\x1b[{x+1}G" + _style(attr, self.bg) + text)

    def clrtoeol(self):
        self.addstr(*self.cursor, "\x1b[K", 0)

    def refresh(self):
        # 平时只写入变化的行，整屏重绘时也只调用一次控制台输出。
        out = []
        for y, spans in self.pending.items():
            if spans != self.previous.get(y):
                out.append(f"\x1b[{y+1};1H" + "".join(spans))
                self.previous[y] = spans
        self.pending.clear()
        y, x = self.cursor
        tail = f"\x1b[{y+1};{x+1}H\x1b[?25h" if _cursor else ""
        sys.stdout.write("\x1b[?25l" + "".join(out) + "\x1b[0m" + tail)
        sys.stdout.flush()

    def get_wch(self):
        global _mouse
        while True:
            if self.repeat:
                self.repeat -= 1
                return self.last
            if self.wait_ms >= 0 and self.wait_input and not self.wait_input(self.wait_ms):
                raise error("timeout")
            record = self.read_record()
            if record.kind == 4:  # WINDOW_BUFFER_SIZE_EVENT
                self.previous.clear()
                return KEY_RESIZE
            if record.kind == 2:  # MOUSE_EVENT
                mouse = record.event.mouse
                if mouse.event == 4:  # MOUSE_WHEELED，滚轮方向在高 16 位
                    button = BUTTON5_PRESSED if mouse.buttons & 0x80000000 else BUTTON4_PRESSED
                elif mouse.event == 0 and mouse.buttons & 1:
                    button = BUTTON1_PRESSED
                else:
                    continue
                _mouse = (0, mouse.x, mouse.y, 0, button)
                return KEY_MOUSE
            if record.kind != 1 or not record.event.key.down:
                continue
            key = record.event.key
            char = key.char
            if char == "\x03":
                raise KeyboardInterrupt
            if key.vk in _special:
                char = key.vk
            elif char == "\t" and key.flags & 0x10:
                char = KEY_BTAB
            elif char == "\0":
                continue
            elif 0xd800 <= ord(char) <= 0xdbff:
                self.high = ord(char)
                continue
            elif 0xdc00 <= ord(char) <= 0xdfff:
                if self.high is None:
                    continue
                char = chr(0x10000 + ((self.high-0xd800) << 10) + ord(char)-0xdc00)
            self.high = None
            self.last = char
            self.repeat = max(0, key.repeat-1)
            return char


def wrapper(start):
    import msvcrt
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    stdin = wt.HANDLE(msvcrt.get_osfhandle(sys.stdin.fileno()))
    stdout = wt.HANDLE(msvcrt.get_osfhandle(sys.stdout.fileno()))
    mode_in, mode_out = wt.DWORD(), wt.DWORD()
    if not (kernel.GetConsoleMode(stdin, ct.byref(mode_in)) and
            kernel.GetConsoleMode(stdout, ct.byref(mode_out))):
        raise error("需要 Windows 控制台")

    def read_record():
        record, count = _Record(), wt.DWORD()
        if not kernel.ReadConsoleInputW(stdin, ct.byref(record), 1, ct.byref(count)):
            raise error("读取控制台失败")
        return record

    def wait_input(milliseconds):
        state = kernel.WaitForSingleObject(stdin, milliseconds)
        if state == 258:  # WAIT_TIMEOUT
            return False
        if state != 0:
            raise OSError("无法等待键盘输入")
        return True

    try:
        # 开启窗口和鼠标事件，关闭逐行回显及快速选择。VT 仅用于绘制。
        if not (kernel.SetConsoleMode(stdin, 0x0080 | 0x0010 | 0x0008) and
                kernel.SetConsoleMode(stdout, mode_out.value | 0x0004 | 0x0001)):
            raise error("请使用 Windows Terminal")
        sys.stdout.write("\x1b[?1049h\x1b[?7l\x1b[?25l")
        sys.stdout.flush()
        try:
            return start(Window(read_record, wait_input))
        finally:
            sys.stdout.write("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()
    finally:
        kernel.SetConsoleMode(stdin, mode_in)
        kernel.SetConsoleMode(stdout, mode_out)

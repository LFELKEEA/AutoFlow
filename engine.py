# -*- coding: utf-8 -*-
"""AutoFlow 执行引擎：零第三方依赖，通过 CDP 协议驱动系统 Edge。

关键行为：
- 启动独立 profile 的 Edge 实例，不影响用户正在使用的浏览器
- 窗口默认移动到屏幕外；点击/输入通过 CDP 注入渲染进程，
  不抢占系统键盘鼠标，浏览器在后台时依然可以执行
- 步骤定义见 STEP_SPECS，流程为纯 JSON
"""

import base64
import json
import os
import random
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PROFILE_DIR = os.path.join(APP_DIR, "data", "edge-profile")

CREATE_NO_WINDOW = 0x08000000

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

KEY_MAP = {
    "Enter": {"key": "Enter", "code": "Enter", "vk": 13, "text": "\r"},
    "Tab": {"key": "Tab", "code": "Tab", "vk": 9},
    "Escape": {"key": "Escape", "code": "Escape", "vk": 27},
    "Backspace": {"key": "Backspace", "code": "Backspace", "vk": 8},
    "Delete": {"key": "Delete", "code": "Delete", "vk": 46},
    "ArrowDown": {"key": "ArrowDown", "code": "ArrowDown", "vk": 40},
    "ArrowUp": {"key": "ArrowUp", "code": "ArrowUp", "vk": 38},
    "ArrowLeft": {"key": "ArrowLeft", "code": "ArrowLeft", "vk": 37},
    "ArrowRight": {"key": "ArrowRight", "code": "ArrowRight", "vk": 39},
    "Space": {"key": " ", "code": "Space", "vk": 32, "text": " "},
    "PageDown": {"key": "PageDown", "code": "PageDown", "vk": 34},
    "PageUp": {"key": "PageUp", "code": "PageUp", "vk": 33},
}

# 步骤规格：fields 中每项为 (键, 标签, 控件类型, 默认值)
STEP_SPECS = {
    "nav": {
        "title": "打开网址",
        "fields": [("url", "网址", "entry", "https://")],
    },
    "click": {
        "title": "点击",
        "fields": [
            ("target", "目标", "entry", ""),
            ("match", "定位方式", "combo", "css"),
        ],
    },
    "fill": {
        "title": "输入文字",
        "fields": [
            ("target", "目标", "entry", ""),
            ("text", "内容", "entry", ""),
            ("match", "定位方式", "combo", "css"),
        ],
    },
    "delay": {
        "title": "延时",
        "fields": [("ms", "毫秒", "entry", "1000")],
    },
    "key": {
        "title": "按键",
        "fields": [("key", "按键", "keys", "Enter")],
    },
    "wait": {
        "title": "等待元素",
        "fields": [
            ("target", "目标", "entry", ""),
            ("match", "定位方式", "combo", "css"),
            ("timeout", "超时(秒)", "entry", "15"),
        ],
    },
    "scroll": {
        "title": "滚动",
        "fields": [
            ("direction", "方向", "combo", "down"),
            ("pixels", "像素", "entry", "600"),
        ],
    },
    "js": {
        "title": "执行JS",
        "fields": [("code", "代码", "entry", "")],
    },
    "screenshot": {
        "title": "截图",
        "fields": [("name", "文件名前缀", "entry", "")],
    },
    "tab": {
        "title": "切换最新标签页",
        "fields": [],
    },
}

STEP_CHOICES = {
    "match": ["css", "xpath", "text"],
    "direction": ["down", "up", "top", "bottom"],
}

DIRECTION_LABELS = {"down": "向下", "up": "向上", "top": "到页顶", "bottom": "到页底"}

# 这些步骤可以指定在内嵌 frame 里执行
FRAME_STEPS = {"click", "fill", "wait", "scroll", "js"}


class Stopped(Exception):
    """用户手动停止。"""


class CDPError(Exception):
    """浏览器协议或连接错误。"""


def find_edge():
    for p in EDGE_CANDIDATES:
        if os.path.exists(p):
            return p
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if not base:
            continue
        p = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
        if os.path.exists(p):
            return p
    return None


def http_json(url, timeout=3.0):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def screen_size():
    try:
        import ctypes

        return (
            ctypes.windll.user32.GetSystemMetrics(0),
            ctypes.windll.user32.GetSystemMetrics(1),
        )
    except Exception:
        return 1366, 768


def port_open(port=9333, timeout=0.35):
    """调试端口是否有人监听（快速判断，不做 HTTP 请求）。"""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def port_alive(port=9333):
    """自动化浏览器是否在线（CDP 端口可用）。"""
    try:
        http_json("http://127.0.0.1:%d/json/version" % port, timeout=1.0)
        return True
    except Exception:
        return False


def _powershell(script, timeout=20):
    try:
        p = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return p.stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def edge_pids_for_profile(profile_dir):
    """查找使用本应用独立 profile 的 msedge 进程（不会碰用户日常 Edge）。"""
    if not profile_dir:
        return []
    d = profile_dir.replace("'", "''")
    script = (
        "$d='%s'; " % d
        + "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
        + "Where-Object { $_.CommandLine -and "
        + "$_.CommandLine.IndexOf($d, [StringComparison]::OrdinalIgnoreCase) -ge 0 } | "
        + "ForEach-Object { $_.ProcessId }"
    )
    out = _powershell(script)
    pids = []
    for line in out.splitlines():
        line = line.strip()
        if line.isdigit():
            pids.append(int(line))
    return pids


def activate_browser_window(profile_dir=None, title_hint=""):
    """把自动化浏览器窗口恢复到前台（只认本应用独立 profile 的窗口）。

    返回是否成功。用于「拾取元素」时确保用户能直接看到并操作浏览器，
    避免窗口被 AutoFlow 或其他程序挡在后面。
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return False
    user32 = ctypes.windll.user32
    try:
        pids = set(edge_pids_for_profile(profile_dir or PROFILE_DIR))
    except Exception:
        pids = set()
    if not pids:
        return False

    hint = (title_hint or "").strip().lower()
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids or not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if "devtools" in title.lower():
            return True
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value != "Chrome_WidgetWin_1":
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
        matched = bool(hint and hint in title.lower())
        found.append((matched, area, hwnd))
        return True

    try:
        user32.EnumWindows(_enum, 0)
    except Exception:
        return False
    if not found:
        return False
    found.sort(reverse=True)
    hwnd = found[0][2]
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    except Exception:
        return False
    return True


def kill_pids(pids):
    """按 PID 强制结束进程（仅用于用户确认后的残留浏览器清理）。"""
    ids = []
    for p in pids or []:
        try:
            ids.append(int(p))
        except Exception:
            pass
    if not ids:
        return 0
    script = " ".join(
        "Stop-Process -Id %d -Force -ErrorAction SilentlyContinue;" % p for p in ids
    )
    _powershell(script)
    return len(ids)


def kill_edge_for_profile(profile_dir):
    """强制结束使用本应用独立 profile 的 msedge 进程，返回处理数量。"""
    if not profile_dir:
        return 0
    d = profile_dir.replace("'", "''")
    script = (
        "$d='%s'; " % d
        + "$p=@(Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
        + "Where-Object { $_.CommandLine -and "
        + "$_.CommandLine.IndexOf($d, [StringComparison]::OrdinalIgnoreCase) -ge 0 }); "
        + "$p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force "
        + "-ErrorAction SilentlyContinue }; $p.Count"
    )
    out = _powershell(script)
    count = 0
    for line in out.splitlines():
        line = line.strip()
        if line.isdigit():
            count = int(line)
    return count


def shutdown_browser(port=9333, profile_dir=None, force=False, wait=6.0):
    """关闭自动化浏览器实例（仅影响本应用启动的实例）。

    force=True 时，若 CDP 关闭后进程仍未退出，会按独立 profile 路径
    精确结束残留的 msedge 进程，确保下次能正常启动。
    """
    try:
        ver = http_json("http://127.0.0.1:%d/json/version" % port, timeout=1.5)
        bws = ver.get("webSocketDebuggerUrl")
        if bws:
            b = CDP(bws, timeout=5)
            try:
                b.call("Browser.close")
            finally:
                b.close()
    except Exception:
        pass

    deadline = time.time() + wait
    while time.time() < deadline:
        if not port_open(port, 0.3):
            break
        time.sleep(0.25)

    if force and profile_dir:
        # 端口关闭后再确认没有残留进程，确保"彻底退出"
        time.sleep(0.4)
        if port_open(port, 0.3) or edge_pids_for_profile(profile_dir):
            kill_edge_for_profile(profile_dir)
            deadline = time.time() + 3
            while time.time() < deadline:
                if not port_open(port, 0.3) and not edge_pids_for_profile(
                    profile_dir
                ):
                    return True
                time.sleep(0.4)
            return False
        return True
    return not port_open(port, 0.3)


def substitute(s):
    """替换内置变量。"""
    if not isinstance(s, str):
        return s
    now = time.localtime()
    repl = (
        ("{{APP_DIR}}", APP_DIR.replace("\\", "/")),
        ("{{date}}", time.strftime("%Y-%m-%d", now)),
        ("{{time}}", time.strftime("%H:%M:%S", now)),
        ("{{datetime}}", time.strftime("%Y-%m-%d %H:%M:%S", now)),
        ("{{random}}", str(random.randint(0, 999999)).zfill(6)),
    )
    for k, v in repl:
        s = s.replace(k, v)
    return s


def step_title(st):
    spec = STEP_SPECS.get(st.get("type"))
    return spec["title"] if spec else str(st.get("type", "?"))


def frame_label(chain):
    """把 frame 链 [{name,url}] 显示成用户能看懂的一行。"""
    if not isinstance(chain, list):
        return ""
    parts = []
    for f in chain:
        if not isinstance(f, dict):
            continue
        name = (f.get("name") or "").strip()
        url = (f.get("url") or "").strip()
        if name:
            parts.append(name)
        elif url:
            try:
                parts.append(urllib.parse.urlsplit(url).netloc or url)
            except Exception:
                parts.append(url)
    return " > ".join(parts)


def step_desc(st):
    base = _step_desc_base(st)
    if st.get("frame") and st.get("type") in FRAME_STEPS:
        label = frame_label(st.get("frame"))
        base += " · 内嵌页面" + ("（%s）" % label if label else "")
    return base


def _step_desc_base(st):
    t = st.get("type")
    if t == "nav":
        return st.get("url", "")
    if t == "click":
        return "[%s] %s" % (st.get("match", "css"), st.get("target", ""))
    if t == "fill":
        return "[%s] %s <- %s" % (st.get("match", "css"), st.get("target", ""), st.get("text", ""))
    if t == "delay":
        return "%s 毫秒" % st.get("ms", "")
    if t == "key":
        return str(st.get("key", ""))
    if t == "wait":
        return "[%s] %s (<=%s 秒)" % (st.get("match", "css"), st.get("target", ""), st.get("timeout", "15"))
    if t == "scroll":
        d = DIRECTION_LABELS.get(st.get("direction", "down"), st.get("direction", ""))
        return "%s %s px" % (d, st.get("pixels", "600"))
    if t == "js":
        return (st.get("code", "") or "")[:60]
    if t == "screenshot":
        return st.get("name", "") or "(自动命名)"
    if t == "tab":
        return "切换到最近打开的新标签页"
    return ""


# ---------------------------------------------------------------- 查找元素 JS

def js_find_element(target, match):
    t = json.dumps(target, ensure_ascii=False)
    if match == "xpath":
        return "document.evaluate(%s, document, null, 9, null).singleNodeValue" % t
    if match == "text":
        return (
            "(() => { const txt = " + t + ";"
            " const cands = document.querySelectorAll('a,button,[role=button],[role=link],[role=tab],[role=menuitem],input[type=submit],input[type=button],label,span,div,p,li,td,th,h1,h2,h3,h4,h5,h6,summary');"
            " let best = null, bestDepth = 0;"
            " for (const el of cands) {"
            "   let hay = (el.tagName === 'INPUT') ? (el.value || '') : (el.innerText || el.textContent || '');"
            "   if (!hay || !hay.includes(txt)) continue;"
            "   const r = el.getBoundingClientRect();"
            "   if (r.width === 0 && r.height === 0) continue;"
            "   let d = 0, p = el; while (p) { d++; p = p.parentElement; }"
            "   if (d > bestDepth) { bestDepth = d; best = el; }"
            " }"
            " return best; })()"
        )
    return "document.querySelector(%s)" % t


def js_element_rect(finder):
    return (
        "(() => { const el = " + finder + ";"
        " if (!el) return null;"
        " try { el.scrollIntoView({block:'center', inline:'center'}); } catch (e) {}"
        " const r = el.getBoundingClientRect();"
        " if (!r || (r.width === 0 && r.height === 0)) return null;"
        " return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()"
    )


def js_element_exists(finder):
    return "(() => !!(%s))()" % finder


# ---------------------------------------------------------------- WebSocket

class WsClient:
    """极简 RFC6455 客户端，仅用于本机 CDP 连接。"""

    def __init__(self, url, timeout=20.0):
        if not url.startswith("ws://"):
            raise CDPError("不支持的调试地址: %s" % url)
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        port = int(port or 80)
        self.sock = socket.create_connection((host, port), timeout=10)
        self.sock.settimeout(timeout)
        key = base64.b64encode(bytes(random.getrandbits(8) for _ in range(16))).decode()
        req = (
            "GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key)
        )
        self.sock.sendall(req.encode("ascii"))
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CDPError("WebSocket 握手失败：连接被关闭")
            raw += chunk
        head, _, pre = raw.partition(b"\r\n\r\n")
        status = head.split(b"\r\n")[0]
        if b" 101 " not in status:
            raise CDPError("WebSocket 握手失败: " + status.decode("latin1", "replace"))
        self._buf = pre
        self._closed = False

    def _read_exact(self, n):
        out = b""
        if self._buf:
            out = self._buf[:n]
            self._buf = self._buf[len(out):]
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise CDPError("调试连接已断开")
            out += chunk
        return out

    def _send_frame(self, opcode, payload):
        mask = bytes(random.getrandbits(8) for _ in range(4))
        n = len(payload)
        b1 = 0x80 | opcode
        if n < 126:
            header = struct.pack("!BB", b1, 0x80 | n)
        elif n < 65536:
            header = struct.pack("!BBH", b1, 0x80 | 126, n)
        else:
            header = struct.pack("!BBQ", b1, 0x80 | 127, n)
        masked = bytes(payload[i] ^ mask[i % 4] for i in range(n))
        self.sock.sendall(header + mask + masked)

    def send_text(self, text):
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self):
        frags = []
        while True:
            b1, b2 = self._read_exact(2)
            fin = b1 & 0x80
            op = b1 & 0x0F
            masked = b2 & 0x80
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", self._read_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if masked else None
            data = self._read_exact(ln)
            if mask:
                data = bytes(data[i] ^ mask[i % 4] for i in range(ln))
            if op == 0x9:  # ping
                self._send_frame(0xA, data)
                continue
            if op == 0xA:  # pong
                continue
            if op == 0x8:
                raise CDPError("调试连接已被浏览器关闭")
            if op in (0x0, 0x1, 0x2):
                frags.append(data)
                if fin:
                    return b"".join(frags).decode("utf-8", "replace")

    def close(self):
        if self._closed:
            return
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        self._closed = True
        try:
            self.sock.close()
        except Exception:
            pass


class CDP:
    """同步 CDP 客户端：一次 call 一个往返。"""

    def __init__(self, ws_url, timeout=20.0):
        self.ws = WsClient(ws_url, timeout=timeout)
        self._id = 0
        self.events = []

    def call(self, method, params=None):
        self._id += 1
        mid = self._id
        self.ws.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            try:
                msg = json.loads(self.ws.recv_text())
            except socket.timeout:
                raise CDPError("等待浏览器响应超时: %s" % method)
            if msg.get("id") == mid:
                if "error" in msg:
                    err = msg["error"]
                    raise CDPError("%s: %s" % (method, err.get("message", err)))
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)
                if len(self.events) > 400:
                    self.events.pop(0)

    def wait_event(self, name, timeout=20.0):
        deadline = time.time() + timeout
        for i, ev in enumerate(self.events):
            if ev.get("method") == name:
                return self.events.pop(i)
        while time.time() < deadline:
            try:
                msg = json.loads(self.ws.recv_text())
            except socket.timeout:
                break
            if msg.get("method") == name:
                return msg
            if "method" in msg:
                self.events.append(msg)
        raise CDPError("等待事件超时: %s" % name)

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


# ---------------------------------------------------------------- 执行器

class Runner:
    """一次运行对应一个 Runner；浏览器实例按需启动、按配置关闭。"""

    def __init__(self, cfg=None, log=None):
        self.cfg = dict(cfg or {})
        self.port = int(self.cfg.get("port") or 9333)
        self.show_window = bool(self.cfg.get("show_window"))
        self.close_after = bool(self.cfg.get("close_after_run", False))
        self.edge_path = self.cfg.get("edge_path") or find_edge()
        self.profile_dir = PROFILE_DIR
        self.screens_dir = os.path.join(APP_DIR, "screenshots")
        self._log_fn = log or (lambda lvl, msg: print("[%s] %s" % (lvl, msg)))
        self.proc = None
        self.cdp = None
        self.page_id = None
        self.known_ids = set()
        self.last_value = None
        self._dom_ready = False

    # ---------- 基础 ----------

    def log(self, lvl, msg):
        try:
            self._log_fn(lvl, msg)
        except Exception:
            pass

    def _http_json(self, path, timeout=3.0):
        return http_json("http://127.0.0.1:%d%s" % (self.port, path), timeout)

    def _port_alive(self):
        try:
            self._http_json("/json/version", timeout=1.5)
            return True
        except Exception:
            return False

    def subst(self, s):
        return substitute(s)

    # ---------- 浏览器生命周期 ----------

    def start_browser(self):
        if not self.edge_path:
            raise CDPError("未找到 Microsoft Edge，请安装 Edge 或在 config.json 中配置 edge_path")
        os.makedirs(self.profile_dir, exist_ok=True)
        os.makedirs(self.screens_dir, exist_ok=True)
        was_running = self._port_alive()
        if was_running:
            self.log("info", "检测到自动化浏览器已在运行，直接复用")
        else:
            args = [
                self.edge_path,
                "--remote-debugging-port=%d" % self.port,
                "--user-data-dir=%s" % self.profile_dir,
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-features=Translate",
                "--disable-background-mode",
                "--window-size=1280,900",
            ]
            if not self.show_window:
                args.append("--window-position=-32000,-32000")
            args.append("about:blank")
            self.log("info", "正在启动浏览器（独立实例，不影响你正在用的 Edge）…")
            self.proc = subprocess.Popen(
                args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            deadline = time.time() + 30
            while time.time() < deadline:
                if self._port_alive():
                    break
                if self.proc.poll() is not None:
                    raise CDPError(
                        "浏览器启动失败或已退出。若上次未正常关闭，请等几秒重试；"
                        "仍失败可删除 data 目录后重试。"
                    )
                time.sleep(0.4)
            else:
                raise CDPError("浏览器启动超时")
        self._connect_page()
        # Edge 会记住上次窗口位置，这里按本次设置强制纠正（显示/移出屏幕）
        self.set_window_visible(self.show_window)

    def _connect_page(self):
        deadline = time.time() + 20
        last_err = None
        while time.time() < deadline:
            try:
                targets = self._http_json("/json/list")
                pages = [t for t in targets if t.get("type") == "page"]
                if pages:
                    self.known_ids = {t.get("id") for t in targets}
                    page = self._first_visible_page(pages)
                    self._open_page(page["webSocketDebuggerUrl"], page["id"])
                    self.log("info", "已连接浏览器：%s" % (page.get("url") or ""))
                    return
            except Exception as e:
                last_err = e
            time.sleep(0.5)
        raise CDPError("无法连接浏览器调试端口: %s" % last_err)

    def _open_page(self, ws_url, page_id):
        if self.cdp is not None:
            try:
                self.cdp.close()
            except Exception:
                pass
        self.cdp = CDP(ws_url)
        self.page_id = page_id
        self._dom_ready = False
        self.cdp.call("Page.enable")
        self.cdp.call("Runtime.enable")
        # 让后台页面也能接收键盘事件（不抢占系统焦点，
        # 这是 Playwright 等工具在后台标签页打字所依赖的同一机制）。
        try:
            self.cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        except Exception:
            pass
        try:
            self.cdp.call("Page.bringToFront")
        except Exception:
            pass

    # ---------- 标签页选择 ----------

    def _page_visibility(self, page):
        """页面可见性：当前激活标签页为 visible，后台标签页为 hidden。"""
        try:
            c = CDP(page["webSocketDebuggerUrl"], timeout=3)
            try:
                res = c.call(
                    "Runtime.evaluate",
                    {"expression": "document.visibilityState", "returnByValue": True},
                )
                return res.get("result", {}).get("value")
            finally:
                c.close()
        except Exception:
            return None

    def _first_visible_page(self, pages):
        if len(pages) <= 1:
            return pages[0]
        for p in pages[:8]:
            if self._page_visibility(p) == "visible":
                return p
        return pages[0]

    def find_active_page(self):
        """返回用户正在查看的那个标签页（可能为 None）。

        /json/list 按最近使用排序；有多个页面同时可见（比如开了多个窗口）时，
        取最靠前的一个，也就是用户最近操作过的那个。
        """
        try:
            pages = [
                t for t in self._http_json("/json/list") if t.get("type") == "page"
            ]
        except Exception:
            return None
        for p in pages[:8]:
            if self._page_visibility(p) == "visible":
                return p
        return None

    def follow_visible_page(self):
        """用户在浏览器里切换了标签页时，把自动化连接切到当前标签页。"""
        p = self.find_active_page()
        if p and p.get("id") != self.page_id:
            self._open_page(p["webSocketDebuggerUrl"], p["id"])
            return True
        return False

    # ---------- 内嵌页面（iframe） ----------

    @staticmethod
    def _norm_frame_url(url):
        try:
            p = urllib.parse.urlsplit(url or "")
        except Exception:
            return (url or "").strip()
        return (p.scheme.lower(), p.netloc.lower(), p.path)

    @classmethod
    def _frame_matches(cls, want, actual):
        """frame 描述匹配：有 name 时以 name 为准（导航后 URL 会变），
        没有 name 时比较 URL 的 scheme+host+path（忽略 hash 和查询串）。"""
        name = (want.get("name") or "").strip()
        if name:
            return (actual.get("name") or "").strip() == name
        wurl = (want.get("url") or "").strip()
        if not wurl:
            return False
        return cls._norm_frame_url(wurl) == cls._norm_frame_url(actual.get("url"))

    def list_frames(self):
        """列出当前页面所有内嵌 frame（不含顶层），chain 从顶层下一级开始。"""
        tree = self.cdp.call("Page.getFrameTree", {})
        out = []

        def walk(node, ancestors):
            f = node.get("frame") or {}
            cur = ancestors + [
                {
                    "id": f.get("id") or "",
                    "name": f.get("name") or "",
                    "url": f.get("url") or "",
                }
            ]
            if ancestors:
                out.append(
                    {
                        "id": cur[-1]["id"],
                        "name": cur[-1]["name"],
                        "url": cur[-1]["url"],
                        "chain": cur[1:],
                    }
                )
            for child in node.get("childFrames") or []:
                walk(child, cur)

        top = tree.get("frameTree") or {}
        if top:
            walk(top, [])
        return out

    def resolve_frame(self, chain):
        """按保存的 frame 链定位当前页面里的同一个内嵌页面。"""
        chain = [f for f in (chain or []) if isinstance(f, dict)]
        if not chain:
            return None
        for entry in self.list_frames():
            actual = entry["chain"]
            if len(actual) != len(chain):
                continue
            if all(self._frame_matches(w, a) for w, a in zip(chain, actual)):
                return entry
        raise CDPError("未找到内嵌页面：%s" % (frame_label(chain) or "未知"))

    def _dom_ensure(self):
        if self._dom_ready:
            return
        self.cdp.call("DOM.enable")
        self.cdp.call("DOM.getDocument", {"depth": 1})
        self._dom_ready = True

    def _frame_owner_node(self, frame_id):
        self._dom_ensure()
        owner = self.cdp.call("DOM.getFrameOwner", {"frameId": frame_id})
        node_id = owner.get("nodeId")
        if not node_id:
            # 部分版本只返回 backendNodeId，需要先转成 frontend nodeId
            backend = owner.get("backendNodeId")
            if backend is not None:
                pushed = self.cdp.call(
                    "DOM.pushNodesByBackendIdsToFrontend",
                    {"backendNodeIds": [backend]},
                )
                ids = pushed.get("nodeIds") or []
                if ids:
                    node_id = ids[0]
        if not node_id:
            raise CDPError("无法定位内嵌页面元素")
        try:
            self.cdp.call("DOM.scrollIntoViewIfNeeded", {"nodeId": node_id})
            time.sleep(0.05)
        except Exception:
            pass
        return node_id

    def _frame_content_offset(self, frame_id, chain=None):
        """内嵌页面内容区左上角在顶层视口中的绝对坐标。"""
        # 多级 iframe：从外到内逐级滚进视口，否则内层坐标可能落在屏幕外
        for f in (chain or [])[:-1]:
            try:
                self._frame_owner_node(f.get("id"))
            except Exception:
                pass
        last = None
        for attempt in (0, 1):
            try:
                node_id = self._frame_owner_node(frame_id)
                model = (
                    self.cdp.call("DOM.getBoxModel", {"nodeId": node_id}).get("model")
                    or {}
                )
                quad = model.get("content") or []
                if len(quad) >= 8:
                    return quad[0], quad[1]
                raise CDPError("无法获取内嵌页面位置")
            except Exception as e:
                last = e
                # DOM 结构可能已变化，下一次重新拉取文档后重试
                self._dom_ready = False
                time.sleep(0.1)
        raise CDPError("无法获取内嵌页面位置：%s" % last)

    def enter_frame(self, chain):
        """进入指定 frame，返回带 executionContextId 的句柄。"""
        entry = self.resolve_frame(chain)
        if entry is None:
            return None
        try:
            world = self.cdp.call(
                "Page.createIsolatedWorld",
                {
                    "frameId": entry["id"],
                    "worldName": "__autoflow_exec",
                    "grantUniveralAccess": True,
                },
            )
            context_id = world.get("executionContextId")
        except Exception as e:
            raise CDPError(
                "无法进入内嵌页面（%s）：%s" % (frame_label(chain), e)
            )
        if context_id is None:
            raise CDPError("无法进入内嵌页面（%s）" % frame_label(chain))
        return {
            "frameId": entry["id"],
            "contextId": context_id,
            "chain": entry["chain"],
            "label": frame_label(chain),
        }

    def activate_window(self):
        """把浏览器窗口提到前台（拾取时使用）。"""
        try:
            title = self.evaluate("document.title") or ""
        except Exception:
            title = ""
        return activate_browser_window(self.profile_dir, title)

    def set_window_visible(self, visible):
        """把浏览器窗口移到屏幕中央（拾取/调试）或屏幕外（后台运行）。"""
        if not self.page_id:
            return
        try:
            ver = self._http_json("/json/version", timeout=2)
            bws = ver.get("webSocketDebuggerUrl")
            if not bws:
                return
            b = CDP(bws, timeout=5)
            try:
                win = b.call("Browser.getWindowForTarget", {"targetId": self.page_id})
                wid = win.get("windowId")
                if wid is None:
                    return
                cur = b.call("Browser.getWindowBounds", {"windowId": wid}).get("bounds", {})
                w = cur.get("width") or 1280
                h = cur.get("height") or 900
                if visible:
                    sw, sh = screen_size()
                    w = min(max(w, 900), max(900, sw - 80))
                    h = min(max(h, 640), max(640, sh - 80))
                    left = max(0, (sw - w) // 2)
                    top = max(0, (sh - h) // 2)
                else:
                    left, top = -32000, -32000
                b.call(
                    "Browser.setWindowBounds",
                    {
                        "windowId": wid,
                        "bounds": {
                            "left": left,
                            "top": top,
                            "width": w,
                            "height": h,
                            "windowState": "normal",
                        },
                    },
                )
            finally:
                b.close()
        except Exception:
            pass

    def close(self):
        cdp = self.cdp
        self.cdp = None
        if cdp is not None:
            try:
                cdp.close()
            except Exception:
                pass
        if self.close_after:
            try:
                ver = self._http_json("/json/version", timeout=2)
                bws = ver.get("webSocketDebuggerUrl")
                if bws:
                    b = CDP(bws, timeout=8)
                    try:
                        b.call("Browser.close")
                    finally:
                        b.close()
            except Exception:
                pass
            if self.proc is not None:
                try:
                    self.proc.wait(timeout=8)
                except Exception:
                    try:
                        self.proc.terminate()
                    except Exception:
                        pass
            self.log("info", "浏览器已关闭")
        elif port_open(self.port):
            self.log("info", "浏览器保持运行（下次运行直接复用）")

    # ---------- 页面基础操作 ----------

    def evaluate(self, expression):
        return self.evaluate_context(None, expression)

    def evaluate_context(self, context_id, expression):
        params = {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        }
        if context_id is not None:
            params["contextId"] = context_id
        res = self.cdp.call("Runtime.evaluate", params)
        if "exceptionDetails" in res:
            detail = res["exceptionDetails"]
            text = (
                (detail.get("exception") or {}).get("description")
                or detail.get("text")
                or "脚本执行出错"
            )
            raise CDPError(str(text).splitlines()[0])
        return res.get("result", {}).get("value")

    def _mouse_click(self, x, y):
        self.cdp.call(
            "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y}
        )
        self.cdp.call(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1},
        )
        self.cdp.call(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1},
        )

    def navigate(self, url, stop):
        if not url:
            raise CDPError("网址为空")
        self.cdp.call("Page.navigate", {"url": url})
        deadline = time.time() + 30
        while time.time() < deadline:
            if stop.is_set():
                raise Stopped()
            try:
                ready = self.evaluate("document.readyState")
            except Exception:
                ready = None
            if ready == "complete":
                return
            time.sleep(0.2)
        self.log("warn", "页面加载等待超过 30 秒，继续执行后续步骤")

    def _rect_in_page(self, rect, frame):
        """frame 内的坐标 -> 顶层视口坐标。"""
        if not frame:
            return rect
        ox, oy = self._frame_content_offset(frame["frameId"], frame.get("chain"))
        return {"x": rect["x"] + ox, "y": rect["y"] + oy}

    def click(self, target, match, frame=None):
        if not target:
            raise CDPError("目标为空")
        finder = js_find_element(target, match)
        ctx = frame.get("contextId") if frame else None
        rect = self.evaluate_context(ctx, js_element_rect(finder))
        if not rect:
            where = "（内嵌页面 %s）" % frame.get("label", "") if frame else ""
            raise CDPError("未找到可点击的元素%s: %s" % (where, target))
        rect = self._rect_in_page(rect, frame)
        self._mouse_click(rect["x"], rect["y"])

    def fill(self, target, text, match, mode="fill", frame=None):
        if not target:
            raise CDPError("目标为空")
        finder = js_find_element(target, match)
        ctx = frame.get("contextId") if frame else None
        rect = self.evaluate_context(ctx, js_element_rect(finder))
        if not rect:
            where = "（内嵌页面 %s）" % frame.get("label", "") if frame else ""
            raise CDPError("未找到输入元素%s: %s" % (where, target))
        rect = self._rect_in_page(rect, frame)
        self._mouse_click(rect["x"], rect["y"])
        if mode != "append":
            self.evaluate_context(
                ctx,
                "(() => { const el = " + finder + ";"
                " if (!el) return;"
                " try { el.focus(); if (el.select) el.select(); } catch (e) {} })()",
            )
        self.cdp.call("Input.insertText", {"text": text})

    def press_key(self, name):
        info = KEY_MAP.get(name)
        if not info:
            raise CDPError("不支持的按键: %s" % name)
        down = {
            "type": "keyDown",
            "key": info["key"],
            "code": info["code"],
            "windowsVirtualKeyCode": info.get("vk", 0),
            "nativeVirtualKeyCode": info.get("vk", 0),
        }
        if "text" in info:
            down["text"] = info["text"]
            down["unmodifiedText"] = info["text"]
        self.cdp.call("Input.dispatchKeyEvent", down)
        up = dict(down)
        up["type"] = "keyUp"
        up.pop("text", None)
        up.pop("unmodifiedText", None)
        self.cdp.call("Input.dispatchKeyEvent", up)

    def wait_for(self, target, match, timeout, stop, frame=None):
        if not target:
            raise CDPError("目标为空")
        finder = js_find_element(target, match)
        expr = js_element_exists(finder)
        ctx = frame.get("contextId") if frame else None
        deadline = time.time() + max(1.0, timeout)
        while time.time() < deadline:
            if stop.is_set():
                raise Stopped()
            try:
                if self.evaluate_context(ctx, expr):
                    return
            except Exception:
                pass
            time.sleep(0.25)
        raise CDPError("等待元素超时: %s" % target)

    def scroll(self, direction, pixels, frame=None):
        ctx = frame.get("contextId") if frame else None
        if direction in ("down", "up"):
            dy = pixels if direction == "down" else -pixels
            self.evaluate_context(ctx, "window.scrollBy(0, %d)" % dy)
        elif direction == "top":
            self.evaluate_context(ctx, "window.scrollTo(0, 0)")
        elif direction == "bottom":
            self.evaluate_context(
                ctx,
                "window.scrollTo(0, document.documentElement ? "
                "document.documentElement.scrollHeight : 0)",
            )
        else:
            raise CDPError("未知滚动方向: %s" % direction)

    def screenshot(self, name=""):
        res = self.cdp.call("Page.captureScreenshot", {"format": "png"})
        safe = "".join(c for c in (name or "") if c not in '\\/:*?"<>|').strip()
        fn = time.strftime("%Y%m%d-%H%M%S") + ("_" + safe if safe else "") + ".png"
        path = os.path.join(self.screens_dir, fn)
        with open(path, "wb") as f:
            f.write(base64.b64decode(res.get("data", "")))
        self.log("info", "截图已保存: %s" % path)
        return path

    def switch_latest_tab(self):
        targets = self._http_json("/json/list")
        pages = [t for t in targets if t.get("type") == "page"]
        fresh = [p for p in pages if p.get("id") not in self.known_ids]
        self.known_ids.update(p.get("id") for p in pages)
        if not fresh:
            self.log("warn", "没有发现新标签页，保持当前页面")
            return
        target = fresh[0]
        self._open_page(target["webSocketDebuggerUrl"], target["id"])
        self.log("info", "已切换到新标签页: %s" % (target.get("url") or ""))

    def sleep_ms(self, ms, stop):
        end = time.time() + ms / 1000.0
        while True:
            left = end - time.time()
            if left <= 0:
                return
            if stop.is_set():
                raise Stopped()
            time.sleep(min(left, 0.2))

    # ---------- 步骤执行 ----------

    def exec_step(self, st, stop):
        frame = None
        chain = st.get("frame") if isinstance(st.get("frame"), list) else []
        if chain and st.get("type") in FRAME_STEPS:
            frame = self.enter_frame(chain)
        self._exec_step(st, stop, frame)

    def _exec_step(self, st, stop, frame):
        t = st.get("type")
        if t == "nav":
            self.navigate(self.subst(st.get("url", "")), stop)
        elif t == "click":
            self.click(st.get("target", ""), st.get("match", "css"), frame)
        elif t == "fill":
            self.fill(
                st.get("target", ""),
                self.subst(st.get("text", "")),
                st.get("match", "css"),
                st.get("mode", "fill"),
                frame,
            )
        elif t == "delay":
            try:
                ms = int(float(st.get("ms", 1000) or 0))
            except ValueError:
                ms = 1000
            self.sleep_ms(max(0, ms), stop)
        elif t == "key":
            self.press_key(st.get("key", "Enter"))
        elif t == "wait":
            try:
                timeout = float(st.get("timeout", 15) or 15)
            except ValueError:
                timeout = 15.0
            self.wait_for(
                st.get("target", ""), st.get("match", "css"), timeout, stop, frame
            )
        elif t == "scroll":
            try:
                px = int(float(st.get("pixels", 600) or 600))
            except ValueError:
                px = 600
            self.scroll(st.get("direction", "down"), px, frame)
        elif t == "js":
            ctx = frame.get("contextId") if frame else None
            val = self.evaluate_context(ctx, self.subst(st.get("code", "")))
            self.last_value = val
            try:
                shown = json.dumps(val, ensure_ascii=False)
            except Exception:
                shown = str(val)
            self.log("info", "返回: %s" % shown[:500])
        elif t == "screenshot":
            self.screenshot(st.get("name", ""))
        elif t == "tab":
            self.switch_latest_tab()
        else:
            raise CDPError("未知步骤类型: %s" % t)

    def run(self, flow, stop_event=None):
        stop = stop_event or threading.Event()
        steps = flow.get("steps") or []
        if not steps:
            self.log("warn", "流程没有任何步骤")
            return False
        self.start_browser()
        total = len(steps)
        started = time.time()
        for i, st in enumerate(steps, 1):
            if stop.is_set():
                self.log("warn", "已停止（完成 %d/%d 步）" % (i - 1, total))
                return False
            self.log("info", "[%d/%d] %s：%s" % (i, total, step_title(st), step_desc(st)))
            try:
                self.exec_step(st, stop)
            except Stopped:
                self.log("warn", "已停止（完成 %d/%d 步）" % (i - 1, total))
                return False
            except Exception as e:
                self.log("error", "第 %d 步失败：%s" % (i, e))
                try:
                    self.screenshot("error")
                except Exception:
                    pass
                return False
            time.sleep(0.15)
        self.log("ok", "全部 %d 步执行完成，用时 %.1f 秒" % (total, time.time() - started))
        return True

    def run_loop(self, flow, stop_event=None, count=1, delay=0.0, on_round=None):
        """按次数循环执行流程。count=0 表示一直循环，直到 stop_event 被置位。

        每轮都会重新执行整个流程（包括「打开网址」步骤），轮与轮之间等待 delay 秒。
        浏览器只在第一轮按需启动，之后各轮直接复用。
        返回 (是否全部成功, 实际执行轮数)。
        """
        stop = stop_event or threading.Event()
        try:
            count = int(count)
        except Exception:
            count = 1
        if count < 0:
            count = 0
        try:
            delay = max(0.0, float(delay))
        except Exception:
            delay = 0.0

        rounds = 0
        all_ok = True
        while not stop.is_set():
            rounds += 1
            if count != 1:
                self.log(
                    "info",
                    "===== 第 %d 轮%s ====="
                    % (rounds, "" if count == 0 else " / 共 %d 轮" % count),
                )
            if on_round is not None:
                try:
                    on_round(rounds)
                except Exception:
                    pass
            ok = self.run(flow, stop)
            all_ok = all_ok and ok
            if stop.is_set():
                break
            if count != 0 and rounds >= count:
                break
            if delay > 0:
                self.log("info", "%.1f 秒后开始下一轮…" % delay)
                if stop.wait(delay):
                    break
        if count != 1 and rounds > 0:
            self.log("info", "循环结束，共执行 %d 轮" % rounds)
        return (all_ok and rounds > 0), rounds


# ---------------------------------------------------------------- 元素拾取器

PICKER_JS = r"""
(() => {
  if (window.__autoflowPicked) return 'has-result';
  if (window.__autoflowPickerActive) return 'already';
  window.__autoflowPickerActive = true;
  window.__autoflowPicked = null;

  const tip = document.createElement('div');
  tip.setAttribute('data-autoflow-picker', '1');
  tip.style.cssText = 'position:fixed;z-index:2147483647;background:rgba(24,24,24,.92);' +
    'color:#fff;padding:5px 12px;font:12px/1.6 "Microsoft YaHei UI","Microsoft YaHei",sans-serif;' +
    'border-radius:4px;pointer-events:none;max-width:480px;white-space:nowrap;overflow:hidden;' +
    'text-overflow:ellipsis;display:none;box-shadow:0 2px 8px rgba(0,0,0,.35);';
  tip.textContent = '点击选中元素 · 右键或 ESC 取消';
  (document.documentElement || document.body).appendChild(tip);

  let hovered = null, oldOutline = '', oldOffset = '';
  let isTopFrame = true;
  try { isTopFrame = window === window.top; } catch (e) {}

  function esc(s) {
    try { return CSS.escape(s); } catch (e) {
      return String(s).replace(/[^a-zA-Z0-9_-]/g, '\\$&');
    }
  }

  function restoreHover() {
    if (hovered) {
      try {
        hovered.style.outline = oldOutline;
        hovered.style.outlineOffset = oldOffset;
      } catch (e) {}
      hovered = null;
    }
  }

  function highlight(el) {
    if (el === hovered) return;
    restoreHover();
    hovered = el;
    try {
      oldOutline = el.style.outline;
      oldOffset = el.style.outlineOffset;
      el.style.outline = '2px solid #ff6600';
      el.style.outlineOffset = '1px';
    } catch (e) {}
  }

  function cssSelector(el) {
    try {
      if (el.id && document.querySelectorAll('#' + esc(el.id)).length === 1) {
        return { sel: '#' + esc(el.id), match: 'css' };
      }
    } catch (e) {}
    for (const attr of ['data-testid', 'name', 'aria-label', 'placeholder']) {
      const v = el.getAttribute && el.getAttribute(attr);
      if (v) {
        const q = String(v).split('"').join('\\"');
        const sel = el.tagName.toLowerCase() + '[' + attr + '="' + q + '"]';
        try {
          if (document.querySelectorAll(sel).length === 1) return { sel: sel, match: 'css' };
        } catch (e) {}
      }
    }
    if (typeof el.className === 'string' && el.className.trim()) {
      const classes = el.className.trim().split(/\s+/).filter(function (c) {
        return c && c.length < 40 && !/^(is-|has-|js-)/.test(c);
      });
      for (let n = Math.min(classes.length, 3); n >= 1; n--) {
        const sel = el.tagName.toLowerCase() + '.' +
          classes.slice(0, n).map(esc).join('.');
        try {
          if (document.querySelectorAll(sel).length === 1) return { sel: sel, match: 'css' };
        } catch (e) {}
      }
    }
    const txt = (el.innerText || el.value || '').trim();
    if (txt && txt.length <= 40 &&
        ['BUTTON', 'A', 'LABEL', 'SUMMARY', 'LI', 'TD', 'TH', 'SPAN', 'H1', 'H2', 'H3'].includes(el.tagName)) {
      let count = 0;
      const sameText = document.querySelectorAll(
        'button,a,label,summary,li,td,th,span,h1,h2,h3');
      for (const cand of sameText) {
        if ((cand.innerText || '').trim() === txt) count++;
        if (count > 1) break;
      }
      if (count === 1) return { sel: txt, match: 'text' };
    }
    let parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && cur !== document.body && cur !== document.documentElement) {
      let part = cur.tagName.toLowerCase();
      const parent = cur.parentElement;
      if (parent) {
        const same = Array.prototype.filter.call(parent.children, function (x) {
          return x.tagName === cur.tagName;
        });
        if (same.length > 1) part += ':nth-of-type(' + (same.indexOf(cur) + 1) + ')';
        if (parent.id) {
          try {
            if (document.querySelectorAll('#' + esc(parent.id)).length === 1) {
              parts.unshift(part);
              parts.unshift('#' + esc(parent.id));
              break;
            }
          } catch (e) {}
        }
      }
      parts.unshift(part);
      cur = parent;
    }
    return { sel: parts.join(' > ') || el.tagName.toLowerCase(), match: 'css' };
  }

  function moveTip(e) {
    const x = Math.min(Math.max(0, e.clientX + 16), Math.max(0, innerWidth - 500));
    const y = Math.min(Math.max(e.clientY + 18, 4), Math.max(4, innerHeight - 36));
    tip.style.left = x + 'px';
    tip.style.top = y + 'px';
  }

  function showTip(t) {
    tip.textContent = t;
    tip.style.display = 'block';
  }

  function hideTip() {
    tip.style.display = 'none';
  }

  function realTarget(e) {
    let el = null;
    try {
      const path = e.composedPath ? e.composedPath() : null;
      if (path) {
        for (const n of path) {
          if (n && n.nodeType === 1 && n !== tip) { el = n; break; }
        }
      }
    } catch (err) {}
    if (!el) el = e.target;
    if (!el || el.nodeType !== 1 || el === tip) return null;
    // 穿透 Shadow DOM：选到最外层宿主，保证选择器能在 document 上使用
    try {
      let root = el.getRootNode ? el.getRootNode() : null;
      while (root && root !== document && root.host) {
        el = root.host;
        root = el.getRootNode ? el.getRootNode() : null;
      }
    } catch (err) {}
    return el;
  }

  function interactiveTarget(el) {
    try {
      if (el.closest) {
        const hit = el.closest('a,button,input,textarea,select,label,summary,' +
          '[role=button],[role=link],[role=tab],[role=menuitem],[contenteditable="true"]');
        if (hit) {
          if (hit.tagName === 'LABEL' && hit.control) return hit.control;
          return hit;
        }
      }
    } catch (err) {}
    return el;
  }

  function isBlank(el) {
    return !el || el === document.body || el === document.documentElement;
  }

  function describe(el) {
    let label = el.tagName.toLowerCase();
    if (el.id) label += '#' + el.id;
    const t = (el.innerText || el.value || '').trim().replace(/\s+/g, ' ').slice(0, 40);
    if (t) label += '  "' + t + '"';
    return label;
  }

  function onMove(e) {
    const raw = realTarget(e);
    if (!raw) return;
    const tag = raw.tagName;
    if (tag === 'IFRAME' || tag === 'FRAME' || tag === 'OBJECT' || tag === 'EMBED') {
      restoreHover();
      hideTip();
      return;
    }
    const el = interactiveTarget(raw);
    if (el === hovered) {
      moveTip(e);
      return;
    }
    highlight(el);
    showTip(describe(el) + ' · 点击选中，右键取消');
    moveTip(e);
  }

  function onClick(e) {
    const raw = realTarget(e);
    if (!raw) return;
    const tag = raw.tagName;
    if (tag === 'IFRAME' || tag === 'FRAME' || tag === 'OBJECT' || tag === 'EMBED') {
      showTip('内容在内嵌页面里，请点击页面内的元素');
      moveTip(e);
      return;
    }
    const el = interactiveTarget(raw);
    if (isBlank(el)) {
      showTip('这里是页面空白处，请点击具体的按钮、输入框或文字');
      moveTip(e);
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    e.stopImmediatePropagation();
    const info = cssSelector(el);
    const isInput = ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) || el.isContentEditable;
    window.__autoflowPicked = {
      selector: info.sel,
      match: info.match,
      text: (el.innerText || el.value || '').trim().replace(/\s+/g, ' ').slice(0, 60),
      tag: (el.tagName || '').toLowerCase(),
      inputLike: !!isInput,
      url: location.href,
      frameName: window.name || '',
      time: Date.now()
    };
    cleanup();
  }

  function onContext(e) {
    e.preventDefault();
    e.stopPropagation();
    window.__autoflowPicked = { canceled: true, time: Date.now() };
    cleanup();
  }

  function onKey(e) {
    if (e.key === 'Escape') {
      window.__autoflowPicked = { canceled: true, time: Date.now() };
      cleanup();
    }
  }

  function cleanup() {
    restoreHover();
    document.removeEventListener('mousemove', onMove, true);
    document.removeEventListener('click', onClick, true);
    document.removeEventListener('contextmenu', onContext, true);
    document.removeEventListener('keydown', onKey, true);
    try { tip.remove(); } catch (e) {}
    window.__autoflowPickerActive = false;
  }

  window.__autoflowPickerStop = function () {
    try { cleanup(); } catch (e) {}
  };

  if (isTopFrame) {
    tip.style.left = '16px';
    tip.style.top = '16px';
    showTip('拾取模式：把鼠标移到要操作的元素上，点击选中 · 右键或 ESC 取消');
    setTimeout(function () { if (hovered === null) hideTip(); }, 6000);
  }

  document.addEventListener('mousemove', onMove, true);
  document.addEventListener('click', onClick, true);
  document.addEventListener('contextmenu', onContext, true);
  document.addEventListener('keydown', onKey, true);
  return 'ok';
})()
"""

PICKER_PROBE_JS = (
    "(() => ({ picked: window.__autoflowPicked || null,"
    " active: window.__autoflowPickerActive === true }))()"
)


class Picker:
    """可视化元素拾取：显示浏览器，用户点选元素，自动生成选择器。

    顶层页面注入主世界，所有内嵌 frame 注入隔离世界，这样跨域 iframe 里
    的课程/后台界面也能直接点选。
    """

    def __init__(self, cfg=None, log=None):
        cfg = dict(cfg or {})
        cfg["show_window"] = True
        cfg["close_after_run"] = False
        self.runner = Runner(cfg, log)
        self._last_time = 0
        self._last_fail = None
        self._targets = []
        self._page_id = None

    def begin(self, url=None):
        """显示浏览器并开始拾取。

        如果浏览器已经在运行（用户点过「打开浏览器」），不会重新导航，
        而是在用户当前停留的页面上拾取。
        """
        r = self.runner
        was_running = port_alive(r.port)
        r.start_browser()
        if url and not was_running:
            r.navigate(url, threading.Event())
        r.follow_visible_page()
        r.set_window_visible(True)
        r.activate_window()
        self._last_time = int(time.time() * 1000)
        self._page_id = r.page_id
        self._targets = []
        if not self._inject():
            try:
                current = r.evaluate("location.href") or ""
            except Exception:
                current = ""
            if not current or current.startswith(
                ("edge://", "chrome://", "devtools://")
            ):
                raise CDPError(
                    "当前标签页是浏览器内置页面，无法拾取。"
                    "请先在地址栏打开目标网页（http/https），再点「拾取元素」。"
                )
            raise CDPError(
                "无法在当前页面注入拾取脚本（可能是受保护页面），"
                "请换一个普通网页后再试。"
            )
        self._sync_targets()
        for t in self._targets:
            if not t["main"]:
                self._inject_target(t)
        return r

    def _inject(self):
        """重新激活顶层页面的拾取（兼容测试与手动重试）。"""
        try:
            self.runner.evaluate("window.__autoflowPicked = null")
            result = self.runner.evaluate(PICKER_JS)
            return result in ("ok", "already")
        except Exception:
            return False

    # ---------- 多 frame 支持 ----------

    def _sync_targets(self):
        r = self.runner
        if self._page_id != r.page_id:
            self._page_id = r.page_id
            self._targets = []
        try:
            current_url = r.evaluate("location.href") or ""
        except Exception:
            current_url = ""
        fresh = [
            {
                "main": True,
                "frame_id": r.page_id,
                "context_id": None,
                "chain": [],
                "name": "",
                "url": current_url,
            }
        ]
        try:
            for f in r.list_frames():
                fresh.append(
                    {
                        "main": False,
                        "frame_id": f["id"],
                        "context_id": None,
                        "chain": f["chain"],
                        "name": f["name"],
                        "url": f["url"],
                    }
                )
        except Exception:
            pass
        old = {t["frame_id"]: t for t in self._targets}
        merged = []
        for f in fresh:
            prev = old.get(f["frame_id"])
            if prev is not None:
                prev["chain"] = f["chain"]
                prev["name"] = f["name"]
                prev["url"] = f["url"]
                merged.append(prev)
            else:
                merged.append(f)
        self._targets = merged
        return merged

    def _ensure_active(self, ctx):
        """在指定执行上下文里激活拾取；清掉上一次残留的结果。"""
        r = self.runner
        result = r.evaluate_context(ctx, PICKER_JS)
        if result in ("ok", "already"):
            return True
        if result == "has-result":
            # 同一名称的隔离世界会被复用，里面可能还留着上一轮的结果
            try:
                old = r.evaluate_context(ctx, "window.__autoflowPicked || null")
            except Exception:
                old = None
            t = old.get("time") if isinstance(old, dict) else None
            if t and t > self._last_time:
                # 这是刚产生的新结果，留给 poll 读取，不要覆盖
                return True
            r.evaluate_context(ctx, "window.__autoflowPicked = null")
            result = r.evaluate_context(ctx, PICKER_JS)
            return result in ("ok", "already")
        return False

    def _inject_target(self, t):
        r = self.runner
        if t["main"]:
            try:
                return self._ensure_active(None)
            except Exception:
                return False
        ctx = t.get("context_id")
        if not ctx:
            try:
                world = r.cdp.call(
                    "Page.createIsolatedWorld",
                    {
                        "frameId": t["frame_id"],
                        "worldName": "__autoflow_picker",
                        "grantUniveralAccess": True,
                    },
                )
                ctx = world.get("executionContextId")
                t["context_id"] = ctx
            except Exception:
                return False
        if not ctx:
            return False
        try:
            return self._ensure_active(ctx)
        except Exception:
            # frame 导航后旧 context 会失效，下一轮重建
            t["context_id"] = None
            return False

    def _poll_targets(self):
        r = self.runner
        for t in list(self._targets):
            if not t["main"] and not t.get("context_id"):
                if not self._inject_target(t):
                    continue
            try:
                res = r.evaluate_context(t.get("context_id"), PICKER_PROBE_JS)
            except Exception:
                if not t["main"]:
                    t["context_id"] = None
                continue
            if not isinstance(res, dict):
                continue
            picked = res.get("picked")
            if (
                isinstance(picked, dict)
                and picked.get("time")
                and picked.get("time") != self._last_time
            ):
                self._last_time = picked["time"]
                info = dict(picked)
                chain = [dict(f) for f in (t.get("chain") or [])]
                if chain:
                    info["frame"] = chain
                else:
                    info.pop("frame", None)
                self._stop_all()
                return info
            if res.get("active") is not True:
                self._inject_target(t)
        return None

    def _stop_all(self):
        for t in list(self._targets):
            if not t["main"] and not t.get("context_id"):
                continue
            try:
                self.runner.evaluate_context(
                    t.get("context_id"),
                    "try { window.__autoflowPickerStop && window.__autoflowPickerStop(); }"
                    " catch (e) {}",
                )
            except Exception:
                pass
        self._targets = []

    def poll(self, stop_event=None, timeout=600.0):
        """等待用户点选；返回元素信息 dict / {'canceled': True} / None。"""
        r = self.runner
        deadline = time.time() + timeout
        next_follow = 0.0
        while time.time() < deadline:
            if stop_event is not None and stop_event.is_set():
                return None
            now = time.time()
            if now >= next_follow:
                next_follow = now + 2.0
                # 用户切换标签页时跟随；同时补注入新出现的 frame
                try:
                    r.follow_visible_page()
                except Exception:
                    pass
                self._sync_targets()
                ok = False
                for t in self._targets:
                    if self._inject_target(t):
                        ok = True
                if ok:
                    self._last_fail = None
                elif r.page_id != self._last_fail:
                    self._last_fail = r.page_id
                    try:
                        current = r.evaluate("location.href") or ""
                    except Exception:
                        current = ""
                    r.log(
                        "warn",
                        "当前标签页无法拾取（%s），请切换到普通网页"
                        % (current or "浏览器内置页面"),
                    )
            info = self._poll_targets()
            if info is not None:
                return info
            time.sleep(0.25)
        return None

    def stop_and_detach(self):
        try:
            self._stop_all()
        except Exception:
            pass
        try:
            self.runner.evaluate("window.__autoflowPicked = null")
        except Exception:
            pass
        self.runner.close_after = False
        self.runner.close()

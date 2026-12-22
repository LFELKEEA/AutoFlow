# -*- coding: utf-8 -*-
"""AutoFlow 图形界面：管理流程、编辑步骤、运行自动化。"""

import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import engine
import instance
import tray

CONFIG_PATH = os.path.join(engine.APP_DIR, "config.json")
FLOWS_DIR = os.path.join(engine.APP_DIR, "flows")
LOGS_DIR = os.path.join(engine.APP_DIR, "logs")
ICON_PATH = os.path.join(engine.APP_DIR, "assets", "autoflow.ico")
APP_USER_MODEL_ID = "Tianxi.AutoFlow.BrowserAutomation"


def _set_app_user_model_id():
    """让任务栏把 AutoFlow 与公用 pythonw.exe 分开，避免显示成别的程序图标。"""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            APP_USER_MODEL_ID
        )
    except Exception:
        pass


_set_app_user_model_id()

DEFAULT_CFG = {
    "port": 9333,
    "show_window": False,
    "close_after_run": False,
    "close_to_tray": True,
    "edge_path": "",
    "loop_count": 1,
    "loop_delay": 3,
}

FONT = ("Microsoft YaHei UI", 10)
FONT_BOLD = ("Microsoft YaHei UI", 10, "bold")
FONT_TITLE = ("Microsoft YaHei UI", 12, "bold")
FONT_LOG = ("Microsoft YaHei UI", 9)


def load_config():
    cfg = dict(DEFAULT_CFG)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def safe_name(name):
    keep = []
    for ch in name:
        if ch in '\\/:*?"<>|':
            keep.append("_")
        else:
            keep.append(ch)
    return "".join(keep).strip() or "未命名"


class App(tk.Tk):
    def __init__(self, selftest=False):
        super().__init__()
        self.title("AutoFlow - 浏览器流程自动化")
        self._apply_window_identity()
        self.geometry("1080x800")
        self.minsize(940, 660)

        self.selftest = selftest
        self.cfg = load_config()
        self.queue = queue.Queue()
        self.worker = None
        self.stop_event = None
        self.picker = None
        self.picker_worker = None
        self.picker_stop = None
        self.flow = {"name": "", "steps": []}
        self.flow_name = ""
        self.dirty = False
        self.field_widgets = {}
        self.title_to_type = {v["title"]: k for k, v in engine.STEP_SPECS.items()}
        self.type_to_title = {k: v["title"] for k, v in engine.STEP_SPECS.items()}
        self.tray = None
        self.browser_busy = False
        self.browser_alive = False
        self._state_checking = False
        self._next_state_check = 0.0
        self._hidden = False
        self._quitting = False

        self._init_style()
        self._build_ui()
        self._init_flows()
        self._start_tray()
        self._poll()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if not selftest:
            self.after(800, self._check_leftover_browser)

    # ------------------------------------------------------------ 样式与布局

    def _init_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except Exception:
            pass
        style.configure(".", font=FONT)
        style.configure("TButton", font=FONT, padding=(8, 4))
        style.configure("Accent.TButton", font=FONT_BOLD, padding=(14, 6))
        style.configure("Treeview", font=FONT, rowheight=26)
        style.configure("Treeview.Heading", font=FONT_BOLD)
        style.configure("TLabel", font=FONT)
        style.configure("TCheckbutton", font=FONT)
        style.configure("Status.TLabel", font=FONT_BOLD)

    def _build_ui(self):
        root = ttk.Frame(self, padding=(10, 8))
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=3)
        root.rowconfigure(3, weight=2)

        # 顶部：流程管理
        top = ttk.LabelFrame(root, text=" 流程 ", padding=(8, 6))
        top.grid(row=0, column=0, sticky="we", pady=(0, 8))
        ttk.Label(top, text="当前流程：").pack(side="left")
        self.flow_var = tk.StringVar()
        self.flow_box = ttk.Combobox(
            top, textvariable=self.flow_var, state="readonly", width=34, font=FONT
        )
        self.flow_box.pack(side="left", padx=(0, 8))
        self.flow_box.bind("<<ComboboxSelected>>", self._on_flow_change)
        ttk.Button(top, text="新建流程", command=self._new_flow).pack(side="left", padx=2)
        ttk.Button(top, text="保存", command=self._save_current).pack(side="left", padx=2)
        ttk.Button(top, text="另存为", command=self._saveas_flow).pack(side="left", padx=2)
        ttk.Button(top, text="删除流程", command=self._delete_flow).pack(side="left", padx=2)
        ttk.Button(top, text="退出程序", command=self._quit_app).pack(side="right", padx=2)

        # 中部：左侧步骤列表 + 右侧编辑区
        mid = ttk.Frame(root)
        mid.grid(row=1, column=0, sticky="nsew")
        mid.columnconfigure(0, weight=1)
        mid.rowconfigure(0, weight=1)

        left = ttk.LabelFrame(mid, text=" 步骤列表 ", padding=(6, 6))
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)

        columns = ("no", "type", "desc")
        self.tree = ttk.Treeview(left, columns=columns, show="headings", selectmode="browse")
        self.tree.heading("no", text="#")
        self.tree.heading("type", text="类型")
        self.tree.heading("desc", text="内容")
        self.tree.column("no", width=44, anchor="center", stretch=False)
        self.tree.column("type", width=130, anchor="w", stretch=False)
        self.tree.column("desc", width=420, anchor="w")
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_step_select)

        ops = ttk.Frame(left)
        ops.grid(row=1, column=0, columnspan=2, sticky="we", pady=(6, 0))
        ttk.Button(ops, text="上移", command=lambda: self._move_step(-1)).pack(side="left", padx=2)
        ttk.Button(ops, text="下移", command=lambda: self._move_step(1)).pack(side="left", padx=2)
        ttk.Button(ops, text="删除选中", command=self._delete_step).pack(side="left", padx=2)

        right = ttk.LabelFrame(mid, text=" 步骤编辑 ", padding=(10, 8))
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)

        ttk.Label(right, text="步骤类型：").grid(row=0, column=0, sticky="w")
        self.type_var = tk.StringVar()
        self.type_box = ttk.Combobox(
            right,
            textvariable=self.type_var,
            state="readonly",
            values=list(self.title_to_type.keys()),
            width=26,
            font=FONT,
        )
        self.type_box.grid(row=1, column=0, sticky="we", pady=(2, 8))
        self.type_box.bind("<<ComboboxSelected>>", self._on_type_change)

        self.fields_frame = ttk.Frame(right)
        self.fields_frame.grid(row=2, column=0, sticky="we")
        self.fields_frame.columnconfigure(1, weight=1)

        btns = ttk.Frame(right)
        btns.grid(row=3, column=0, sticky="we", pady=(12, 0))
        ttk.Button(btns, text="添加为新步骤", command=self._add_step).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="应用到选中", command=self._update_step).pack(side="left")
        self.pick_btn = ttk.Button(btns, text="🎯 拾取元素", command=self._toggle_picker)
        self.pick_btn.pack(side="right")

        hint = (
            "不想研究选择器？先点「🌐 打开浏览器」，在浏览器里打开目标网页、登录好，\n"
            "再点「🎯 拾取元素」：鼠标移到目标位置会自动高亮，点一下即自动生成步骤。\n"
            "手动填写时：css 如 #q、.btn ；xpath 如 //button ；text 填页面上可见的文字。"
        )
        ttk.Label(right, text=hint, foreground="#666", justify="left", font=FONT_LOG).grid(
            row=4, column=0, sticky="w", pady=(16, 0)
        )

        # 运行控制条
        ctrl = ttk.Frame(root)
        ctrl.grid(row=2, column=0, sticky="we", pady=(10, 6))
        self.run_btn = ttk.Button(
            ctrl, text="▶ 运行流程", style="Accent.TButton", command=self._on_run
        )
        self.run_btn.pack(side="left")
        self.stop_btn = ttk.Button(ctrl, text="■ 停止", command=self._on_stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))

        self.browser_btn = ttk.Button(
            ctrl, text="🌐 打开浏览器", command=self._on_browser_btn
        )
        self.browser_btn.pack(side="left", padx=(10, 16))

        self.var_show = tk.BooleanVar(value=bool(self.cfg.get("show_window")))
        ttk.Checkbutton(
            ctrl, text="显示浏览器窗口", variable=self.var_show,
            command=self._on_cfg_change,
        ).pack(side="left", padx=(0, 12))
        self.var_close = tk.BooleanVar(value=bool(self.cfg.get("close_after_run", False)))
        ttk.Checkbutton(
            ctrl, text="运行后关闭浏览器", variable=self.var_close,
            command=self._on_cfg_change,
        ).pack(side="left", padx=(0, 12))
        self.var_tray = tk.BooleanVar(value=bool(self.cfg.get("close_to_tray", True)))
        ttk.Checkbutton(
            ctrl, text="关闭窗口后转入托盘", variable=self.var_tray,
            command=self._on_cfg_change,
        ).pack(side="left")

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(ctrl, textvariable=self.status_var, style="Status.TLabel", foreground="#0a7f45").pack(
            side="right"
        )

        # 第二行：循环设置 + 关闭浏览器
        ctrl2 = ttk.Frame(ctrl)
        ctrl2.pack(fill="x", pady=(6, 0))
        ttk.Label(ctrl2, text="循环次数：").pack(side="left")
        self.loop_var = tk.StringVar(value=str(self.cfg.get("loop_count", 1)))
        self.loop_box = ttk.Spinbox(
            ctrl2, from_=0, to=9999, width=6, textvariable=self.loop_var,
            command=self._on_loop_change,
        )
        self.loop_box.pack(side="left")
        self.loop_box.bind("<FocusOut>", lambda e: self._on_loop_change())
        self.loop_box.bind("<Return>", lambda e: self._on_loop_change())
        ttk.Label(ctrl2, text="  每轮间隔：").pack(side="left")
        self.loop_delay_var = tk.StringVar(value=str(self.cfg.get("loop_delay", 3)))
        self.loop_delay_box = ttk.Spinbox(
            ctrl2, from_=0, to=86400, width=6, textvariable=self.loop_delay_var,
            command=self._on_loop_change,
        )
        self.loop_delay_box.pack(side="left")
        self.loop_delay_box.bind("<FocusOut>", lambda e: self._on_loop_change())
        self.loop_delay_box.bind("<Return>", lambda e: self._on_loop_change())
        ttk.Label(ctrl2, text="秒    次数填 0 = 一直循环，直到点「停止」").pack(side="left")

        self.browser_close_btn = ttk.Button(
            ctrl2, text="✕ 关闭浏览器", command=self._on_close_browser_btn,
            state="disabled",
        )
        self.browser_close_btn.pack(side="right")

        # 日志
        log_frame = ttk.LabelFrame(root, text=" 运行日志 ", padding=(6, 6))
        log_frame.grid(row=3, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_frame, height=10, wrap="word", font=FONT_LOG, state="disabled",
            background="#1e1e1e", foreground="#d4d4d4", insertbackground="#d4d4d4",
            relief="flat", padx=8, pady=6,
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        lsb = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        lsb.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=lsb.set)
        self.log_text.tag_configure("info", foreground="#d4d4d4")
        self.log_text.tag_configure("ok", foreground="#4ec9b0")
        self.log_text.tag_configure("warn", foreground="#e8b84d")
        self.log_text.tag_configure("error", foreground="#f14c4c")

    # ------------------------------------------------------------ 托盘与窗口

    def _apply_window_identity(self):
        """使用 AutoFlow 自己的窗口图标，不再显示 pythonw.exe 的默认图标。"""
        if os.path.exists(ICON_PATH):
            try:
                self.iconbitmap(default=ICON_PATH)
            except Exception:
                pass
        _set_app_user_model_id()

    def _ensure_tray(self):
        """确保托盘图标可用；失败时返回 None（调用方决定降级方式）。"""
        if self.selftest:
            return None
        if self.tray is not None and self.tray.failed is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
            self.tray = None
        if self.tray is None:
            try:
                self.tray = tray.TrayIcon(
                    tooltip="AutoFlow - 浏览器流程自动化",
                    edge_path=engine.find_edge(),
                    on_show=lambda: self.queue.put(("activate",)),
                    on_quit=lambda: self.queue.put(("quit",)),
                )
                self.tray.start()
            except Exception:
                self.tray = None
        if self.tray is None:
            return None
        if not self.tray.wait_ready(2.0):
            return None
        return self.tray

    def _start_tray(self):
        self._ensure_tray()

    def _hide_to_tray(self):
        t = self._ensure_tray()
        if t is None:
            # 托盘不可用时不直接退出：最小化到任务栏，保证一定能找回窗口
            try:
                self.iconify()
            except Exception:
                pass
            self._hidden = False
            self._log("warn", "系统托盘不可用，已最小化到任务栏")
            messagebox.showwarning(
                "转入后台",
                "系统托盘暂时不可用，AutoFlow 已最小化到任务栏。\n"
                "点击任务栏上的 AutoFlow 窗口即可继续使用。",
            )
            return
        self.withdraw()
        self._hidden = True
        running = self.worker is not None or self.picker_stop is not None
        msg = "当前任务仍在后台继续运行。" if running else "AutoFlow 仍在后台运行。"
        msg += (
            "\n托盘图标是蓝色圆角方块里的白色 ▶。"
            "\n如果没看到，点任务栏右下角的 ^ 展开。"
            "\n双击它，或再次运行 start.bat，即可恢复界面。\n右键它可彻底退出。"
        )
        t.notify("AutoFlow 已转入后台", msg)
        t.set_tooltip("AutoFlow — 后台运行中（双击打开）")
        self._log("info", "已转入后台运行（系统托盘，蓝色 ▶ 图标）")

    def _show_window(self):
        try:
            self.deiconify()
            self.state("normal")
            self.lift()
            self.attributes("-topmost", True)
            self.after(200, lambda: self.attributes("-topmost", False))
            self.focus_force()
        except Exception:
            pass
        self._hidden = False
        if self.tray is not None:
            self.tray.set_tooltip("AutoFlow - 浏览器流程自动化")

    def _ensure_foreground(self):
        if self._hidden:
            self._show_window()
        else:
            try:
                self.state("normal")
                self.deiconify()
                self.lift()
                self.attributes("-topmost", True)
                self.after(600, lambda: self.attributes("-topmost", False))
                self.focus_force()
            except Exception:
                pass
        # Tk 的 lift 偶尔会被浏览器窗口压住，再用 Win32 顶一下
        try:
            hwnd = ctypes.windll.user32.GetAncestor(self.winfo_id(), 2)  # GA_ROOT
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                ctypes.windll.user32.BringWindowToTop(hwnd)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def _on_close(self):
        if self.cfg.get("close_to_tray", True):
            self._hide_to_tray()
        else:
            self._quit_app()

    def _quit_app(self):
        """彻底退出 AutoFlow：停止任务、移除托盘图标。

        自动化浏览器是独立进程，不随 AutoFlow 退出而关闭；若它当前在屏幕外，
        退出时会把窗口移回屏幕，避免“应用退了、浏览器找不到了”。
        """
        if self._quitting:
            return
        if self._hidden:
            self._show_window()
        if self.worker is not None and self.worker.is_alive():
            if not messagebox.askyesno(
                "退出",
                "流程正在运行，退出会停止流程（自动化浏览器会保持运行）。\n确定退出？",
            ):
                return
        if self.picker_stop is not None:
            if not messagebox.askyesno(
                "退出", "正在拾取元素，退出会结束拾取（自动化浏览器会保持运行）。\n确定退出？"
            ):
                return
        if self.dirty:
            ans = messagebox.askyesnocancel("退出", "当前流程有未保存的修改，是否保存？")
            if ans is None:
                return
            if ans and not self._save_current(quiet=True):
                return

        self._quitting = True
        self.status_var.set("正在退出…")
        if self.picker_stop is not None:
            self.picker_stop.set()
            if self.picker_worker is not None:
                self.picker_worker.join(timeout=2)
        if self.stop_event is not None:
            self.stop_event.set()
        if self.worker is not None:
            self.worker.join(timeout=3)

        # 自动化浏览器是独立进程：AutoFlow 退出不关闭它，下次运行可直接复用。
        port = self.cfg.get("port", 9333)
        try:
            if engine.port_alive(port):
                self._log("info", "自动化浏览器保持运行（AutoFlow 退出不会关闭它）")
                try:
                    r = engine.Runner(
                        {"port": port, "show_window": True, "close_after_run": False},
                        lambda lvl, msg: None,
                    )
                    r.start_browser()
                    r.close_after = False
                    r.close()
                except Exception:
                    pass
            else:
                self._log("info", "自动化浏览器当前没有运行")
        except Exception:
            pass
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
            self.tray = None
        self.destroy()

    # ------------------------------------------------------------ 浏览器会话

    def _on_browser_btn(self):
        if self.browser_busy:
            return
        if self.worker is not None or self.picker_stop is not None:
            return
        if self.browser_alive or engine.port_alive(self.cfg.get("port", 9333)):
            self._show_browser()
        else:
            self._open_browser()

    def _on_close_browser_btn(self):
        if self.browser_busy:
            return
        if self.worker is not None or self.picker_stop is not None:
            return
        if not (self.browser_alive or engine.port_alive(self.cfg.get("port", 9333))):
            return
        if not messagebox.askyesno(
            "关闭浏览器",
            "关闭自动化浏览器？\n\n窗口里打开的网页会全部关闭；你自己的 Edge 不受影响。\n"
            "AutoFlow 本身会继续运行，随时可以再点「打开浏览器」。",
        ):
            return
        self._set_browser_busy(True, "正在关闭…")
        threading.Thread(target=self._close_browser_worker, daemon=True).start()

    def _open_browser(self):
        url = None
        for st in self.flow.get("steps", []):
            if st.get("type") == "nav" and st.get("url"):
                url = engine.substitute(st["url"])
                break
        cfg = dict(self.cfg)
        cfg["show_window"] = True
        cfg["close_after_run"] = False
        self._set_browser_busy(True, "正在打开…")
        self._log("info", "正在打开浏览器…")
        if url:
            self._log("info", "将打开流程里的网址：%s" % url)
        else:
            self._log(
                "info", "打开浏览器后，在地址栏输入目标网址；登录、操作到需要的页面后再拾取元素"
            )
        threading.Thread(
            target=self._open_browser_worker, args=(cfg, url), daemon=True
        ).start()

    def _open_browser_worker(self, cfg, url):
        def log(lvl, msg):
            self.queue.put(("log", lvl, msg))

        runner = engine.Runner(cfg, log)
        try:
            runner.start_browser()
            if url:
                runner.navigate(url, threading.Event())
            try:
                current = runner.evaluate("location.href") or ""
            except Exception:
                current = url or ""
            log("info", "浏览器已打开：%s" % current)
            log(
                "info",
                "可以在浏览器里自由打开网页、登录、点到需要的页面；完成后点「🎯 拾取元素」在当前页面拾取",
            )
            log(
                "info",
                "浏览器是独立进程：关闭 AutoFlow 不会关闭它；也可以双击「打开浏览器.bat」单独启动",
            )
            self.queue.put(("browser_ready",))
        except Exception as e:
            self.queue.put(("browser_error", str(e)))
        finally:
            runner.close_after = False
            try:
                runner.close()
            except Exception:
                pass

    def _show_browser(self):
        cfg = dict(self.cfg)
        cfg["show_window"] = True
        cfg["close_after_run"] = False
        self._set_browser_busy(True, "正在显示…")
        self._log("info", "正在把自动化浏览器窗口调回屏幕…")
        threading.Thread(target=self._show_browser_worker, args=(cfg,), daemon=True).start()

    def _show_browser_worker(self, cfg):
        def log(lvl, msg):
            self.queue.put(("log", lvl, msg))

        runner = engine.Runner(cfg, log)
        try:
            runner.start_browser()
            runner.activate_window()
            self.queue.put(("browser_shown",))
        except Exception as e:
            self.queue.put(("browser_error", str(e)))
        finally:
            runner.close_after = False
            try:
                runner.close()
            except Exception:
                pass

    def _close_browser_worker(self):
        ok = engine.shutdown_browser(
            self.cfg.get("port", 9333), engine.PROFILE_DIR, force=False
        )
        self.queue.put(("browser_closed", ok))

    def _set_browser_busy(self, busy, text=None):
        self.browser_busy = busy
        try:
            if busy:
                self.browser_btn.configure(
                    state="disabled", text=text or "🌐 打开浏览器"
                )
                self.browser_close_btn.configure(state="disabled")
            else:
                self.browser_btn.configure(state="normal")
                self.browser_close_btn.configure(state="normal")
        except Exception:
            pass
        if not busy:
            self._refresh_browser_btn()

    def _refresh_browser_btn(self):
        if self.browser_busy:
            return
        disabled = self.worker is not None or self.picker_stop is not None
        try:
            if disabled:
                self.browser_btn.configure(state="disabled")
                self.browser_close_btn.configure(state="disabled")
                return
            if self.browser_alive:
                self.browser_btn.configure(text="🌐 显示浏览器", state="normal")
                self.browser_close_btn.configure(state="normal")
            else:
                self.browser_btn.configure(text="🌐 打开浏览器", state="normal")
                self.browser_close_btn.configure(state="disabled")
        except Exception:
            pass

    def _schedule_browser_state(self):
        if self._state_checking:
            return
        self._state_checking = True

        def work():
            alive = engine.port_open(self.cfg.get("port", 9333), 0.3)
            self.queue.put(("browser_state", alive))

        threading.Thread(target=work, daemon=True).start()

    def _check_leftover_browser(self):
        if self.selftest or self._quitting:
            return
        port = self.cfg.get("port", 9333)
        if engine.port_alive(port):
            self.browser_alive = True
            self._refresh_browser_btn()
            self._log(
                "info",
                "检测到自动化浏览器已在运行，后续操作直接复用；点「🌐 显示浏览器」可调出窗口",
            )
            return

        def work():
            pids = engine.edge_pids_for_profile(engine.PROFILE_DIR)
            self.queue.put(("orphans", pids))

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ 流程管理

    def _init_flows(self):
        os.makedirs(FLOWS_DIR, exist_ok=True)
        names = self._list_flows()
        self.flow_box["values"] = names
        if names:
            self._load_flow(names[0])
        else:
            self._render_fields("nav")

    def _list_flows(self):
        names = []
        if os.path.isdir(FLOWS_DIR):
            for fn in sorted(os.listdir(FLOWS_DIR)):
                if fn.lower().endswith(".json"):
                    names.append(os.path.splitext(fn)[0])
        return names

    def _refresh_flows(self, select=None):
        names = self._list_flows()
        self.flow_box["values"] = names
        if select and select in names:
            self.flow_var.set(select)

    def _load_flow(self, name):
        path = os.path.join(FLOWS_DIR, name + ".json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("载入失败", "无法读取流程《%s》：\n%s" % (name, e))
            return
        if not isinstance(data, dict):
            data = {"name": name, "steps": []}
        data.setdefault("name", name)
        data.setdefault("steps", [])
        self.flow = data
        self.flow_name = name
        self.dirty = False
        self.flow_var.set(name)
        self._refresh_tree()
        self._render_fields("nav")
        self._update_title()

    def _on_flow_change(self, _evt=None):
        name = self.flow_var.get()
        if not name or name == self.flow_name:
            return
        if self.dirty:
            if not messagebox.askyesno("提示", "当前流程有未保存的修改，切换后将丢失。继续？"):
                self.flow_var.set(self.flow_name)
                return
        self._load_flow(name)

    def _new_flow(self):
        if self.worker is not None:
            messagebox.showinfo("提示", "流程运行中，暂不能新建")
            return
        name = simpledialog.askstring("新建流程", "流程名称：", parent=self)
        if not name or not name.strip():
            return
        name = safe_name(name.strip())
        path = os.path.join(FLOWS_DIR, name + ".json")
        if os.path.exists(path):
            messagebox.showwarning("提示", "同名流程已存在")
            return
        self.flow = {"name": name, "steps": []}
        self.flow_name = name
        self.dirty = False
        self.flow_var.set(name)
        self._save_current(quiet=True)
        self._refresh_flows(select=name)
        self._refresh_tree()
        self._render_fields("nav")
        self._update_title()
        self._log("ok", "已创建流程《%s》" % name)

    def _save_current(self, quiet=False):
        if not self.flow_name:
            messagebox.showinfo("提示", "请先新建流程")
            return False
        self.flow["name"] = self.flow_name
        path = os.path.join(FLOWS_DIR, self.flow_name + ".json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.flow, f, ensure_ascii=False, indent=2)
        except Exception as e:
            messagebox.showerror("保存失败", str(e))
            return False
        self.dirty = False
        self._update_title()
        self._refresh_flows(select=self.flow_name)
        if not quiet:
            self._log("ok", "已保存流程《%s》" % self.flow_name)
        return True

    def _saveas_flow(self):
        base = self.flow_name or "新流程"
        name = simpledialog.askstring("另存为", "新名称：", initialvalue=base + "-副本", parent=self)
        if not name or not name.strip():
            return
        name = safe_name(name.strip())
        if os.path.exists(os.path.join(FLOWS_DIR, name + ".json")):
            messagebox.showwarning("提示", "同名流程已存在")
            return
        old = self.flow_name
        self.flow_name = name
        self.flow["name"] = name
        if not self._save_current(quiet=True):
            self.flow_name = old
            return
        self._refresh_flows(select=name)
        self._log("ok", "已另存为《%s》" % name)

    def _delete_flow(self):
        if not self.flow_name:
            return
        if self.worker is not None:
            messagebox.showinfo("提示", "流程运行中，暂不能删除")
            return
        if not messagebox.askyesno("删除流程", "确定删除流程《%s》？\n文件将从 flows 目录移除。" % self.flow_name):
            return
        path = os.path.join(FLOWS_DIR, self.flow_name + ".json")
        try:
            os.remove(path)
        except Exception as e:
            messagebox.showerror("删除失败", str(e))
            return
        self._log("warn", "已删除流程《%s》" % self.flow_name)
        self.flow_name = ""
        self.flow = {"name": "", "steps": []}
        self.dirty = False
        names = self._list_flows()
        self.flow_box["values"] = names
        if names:
            self._load_flow(names[0])
        else:
            self.flow_var.set("")
            self._refresh_tree()
            self._update_title()

    def _mark_dirty(self):
        self.dirty = True
        self._update_title()

    def _update_title(self):
        mark = " *" if self.dirty else ""
        name = self.flow_name or "未命名"
        self.title("AutoFlow - %s%s" % (name, mark))

    # ------------------------------------------------------------ 步骤编辑

    def _render_fields(self, type_key, values=None):
        for w in self.fields_frame.winfo_children():
            w.destroy()
        self.field_widgets = {}
        self.type_var.set(self.type_to_title[type_key])
        spec = engine.STEP_SPECS[type_key]
        values = values or {}
        for row, (key, label, kind, default) in enumerate(spec["fields"]):
            ttk.Label(self.fields_frame, text=label + "：").grid(
                row=row, column=0, sticky="w", padx=(0, 8), pady=4
            )
            if kind == "combo":
                choices = engine.STEP_CHOICES.get(key, [])
                w = ttk.Combobox(
                    self.fields_frame, values=choices, state="readonly", width=24, font=FONT
                )
                w.set(str(values.get(key) or default))
            elif kind == "keys":
                w = ttk.Combobox(
                    self.fields_frame,
                    values=list(engine.KEY_MAP.keys()),
                    state="readonly",
                    width=24,
                    font=FONT,
                )
                w.set(str(values.get(key) or default))
            else:
                w = ttk.Entry(self.fields_frame, width=28, font=FONT)
                val = values.get(key, default)
                w.insert(0, "" if val is None else str(val))
            w.grid(row=row, column=1, sticky="we", pady=4)
            self.field_widgets[key] = w
        frame = values.get("frame") or []
        if frame and type_key in engine.FRAME_STEPS:
            ttk.Label(
                self.fields_frame,
                text="执行位置：内嵌页面 %s" % engine.frame_label(frame),
                foreground="#b35c00",
                font=FONT_LOG,
            ).grid(
                row=len(spec["fields"]), column=0, columnspan=2, sticky="w", pady=(6, 0)
            )

    def _on_type_change(self, _evt=None):
        type_key = self.title_to_type.get(self.type_var.get())
        if type_key:
            self._render_fields(type_key)

    def _form_step(self):
        type_key = self.title_to_type.get(self.type_var.get())
        if not type_key:
            return None
        spec = engine.STEP_SPECS[type_key]
        st = {"type": type_key}
        for key, label, kind, default in spec["fields"]:
            w = self.field_widgets.get(key)
            if w is None:
                st[key] = default
                continue
            val = w.get().strip() if kind == "entry" else w.get()
            st[key] = val if val != "" else default
        return st

    def _validate_step(self, st):
        if st["type"] in ("click", "fill", "wait") and not st.get("target"):
            messagebox.showwarning("提示", "请填写目标（选择器或文字）")
            return False
        if st["type"] == "nav" and not st.get("url"):
            messagebox.showwarning("提示", "请填写网址")
            return False
        return True

    def _refresh_tree(self, select_index=None):
        self.tree.delete(*self.tree.get_children())
        for i, st in enumerate(self.flow.get("steps", []), 1):
            self.tree.insert(
                "", "end", iid=str(i - 1),
                values=(i, engine.step_title(st), engine.step_desc(st)),
            )
        if select_index is not None and 0 <= select_index < len(self.flow.get("steps", [])):
            self.tree.selection_set(str(select_index))
            self.tree.see(str(select_index))

    def _selected_index(self):
        sel = self.tree.selection()
        if not sel:
            return None
        return int(sel[0])

    def _on_step_select(self, _evt=None):
        idx = self._selected_index()
        if idx is None:
            return
        steps = self.flow.get("steps", [])
        if 0 <= idx < len(steps):
            st = steps[idx]
            type_key = st.get("type", "nav")
            if type_key not in engine.STEP_SPECS:
                type_key = "nav"
            self._render_fields(type_key, st)

    def _add_step(self):
        if self.worker is not None:
            messagebox.showinfo("提示", "流程运行中，暂不能编辑")
            return
        st = self._form_step()
        if st is None or not self._validate_step(st):
            return
        self.flow.setdefault("steps", []).append(st)
        self._mark_dirty()
        self._refresh_tree(select_index=len(self.flow["steps"]) - 1)

    def _update_step(self):
        if self.worker is not None:
            messagebox.showinfo("提示", "流程运行中，暂不能编辑")
            return
        idx = self._selected_index()
        if idx is None:
            messagebox.showinfo("提示", "请先在左侧选中要更新的步骤")
            return
        st = self._form_step()
        if st is None or not self._validate_step(st):
            return
        old = self.flow["steps"][idx]
        if old.get("frame") and st["type"] in engine.FRAME_STEPS:
            st["frame"] = old["frame"]
        self.flow["steps"][idx] = st
        self._mark_dirty()
        self._refresh_tree(select_index=idx)

    def _move_step(self, delta):
        if self.worker is not None:
            return
        idx = self._selected_index()
        if idx is None:
            return
        steps = self.flow.get("steps", [])
        new_idx = idx + delta
        if 0 <= new_idx < len(steps):
            steps[idx], steps[new_idx] = steps[new_idx], steps[idx]
            self._mark_dirty()
            self._refresh_tree(select_index=new_idx)

    def _delete_step(self):
        if self.worker is not None:
            return
        idx = self._selected_index()
        if idx is None:
            return
        steps = self.flow.get("steps", [])
        if 0 <= idx < len(steps):
            del steps[idx]
            self._mark_dirty()
            self._refresh_tree(select_index=min(idx, len(steps) - 1) if steps else None)

    # ------------------------------------------------------------ 元素拾取

    def _toggle_picker(self):
        if self.picker_stop is not None:
            self.picker_stop.set()
            self._log("warn", "正在结束拾取…")
            return
        if self.worker is not None:
            messagebox.showinfo("提示", "流程运行中，请先等待或停止")
            return
        url = None
        for st in self.flow.get("steps", []):
            if st.get("type") == "nav" and st.get("url"):
                url = engine.substitute(st["url"])
                break
        cfg = dict(self.cfg)
        cfg["show_window"] = True
        cfg["close_after_run"] = False
        self.picker_stop = threading.Event()
        self.pick_btn.configure(text="■ 结束拾取")
        self.browser_btn.configure(state="disabled")
        self._log("info", "拾取模式已开启…")
        self.picker_worker = threading.Thread(
            target=self._picker_worker, args=(cfg, url), daemon=True
        )
        self.picker_worker.start()

    def _picker_worker(self, cfg, url):
        def log(lvl, msg):
            self.queue.put(("log", lvl, msg))

        was_running = engine.port_alive(cfg.get("port", 9333))
        picker = engine.Picker(cfg, log)
        self.picker = picker
        try:
            r = picker.begin(url)
            try:
                current = r.evaluate("location.href") or ""
            except Exception:
                current = ""
            if was_running:
                log("info", "浏览器已打开：%s" % current)
                log("info", "已在你当前停留的页面上开启拾取")
            elif url:
                log("info", "浏览器已打开：%s" % current)
            else:
                log(
                    "info",
                    "浏览器已打开。请在地址栏输入目标网址，登录、操作到需要的页面后再拾取",
                )
            try:
                frame_count = len(r.list_frames())
            except Exception:
                frame_count = 0
            if frame_count:
                log("info", "检测到 %d 个内嵌页面，已一并开启拾取" % frame_count)
            log("info", "把鼠标移到想操作的元素上（会橙色高亮），点击一下即可；右键或 ESC 取消")
            info = picker.poll(self.picker_stop)
            if info is None or info.get("canceled"):
                self.queue.put(("pick_stopped",))
            else:
                self.queue.put(("picked", info))
        except Exception as e:
            self.queue.put(("pick_error", str(e)))
        finally:
            try:
                picker.stop_and_detach()
            except Exception:
                pass
            self.picker = None

    def _finish_picker_ui(self):
        self.picker_stop = None
        try:
            self.pick_btn.configure(text="🎯 拾取元素", state="normal")
        except Exception:
            pass
        self._refresh_browser_btn()

    def _on_picked(self, info):
        self._finish_picker_ui()
        self._ensure_foreground()
        target = info.get("selector") or ""
        if not target:
            messagebox.showwarning("提示", "没有识别到元素，请再试一次")
            return
        frame = info.get("frame") or []
        where = engine.frame_label(frame)
        self._log(
            "info",
            "拾取到元素：%s%s"
            % (target, "（内嵌页面 %s）" % where if where else ""),
        )
        dlg = PickedDialog(self, info)
        self.wait_window(dlg)
        if dlg.result is None:
            self._log("info", "已取消使用拾取结果")
            return
        action, text = dlg.result
        match = info.get("match") or "css"
        if action == "click":
            st = {"type": "click", "target": target, "match": match}
        else:
            st = {"type": "fill", "target": target, "match": match, "text": text}
        if frame:
            # 只保存定位所需的信息，frame id 每次启动都会变化
            st["frame"] = [
                {"name": f.get("name") or "", "url": f.get("url") or ""}
                for f in frame
            ]
        self.flow.setdefault("steps", []).append(st)
        self._mark_dirty()
        self._refresh_tree(select_index=len(self.flow["steps"]) - 1)
        self._log("ok", "已添加步骤：%s %s" % (engine.step_title(st), engine.step_desc(st)))

    # ------------------------------------------------------------ 运行控制

    def _set_running(self, running):
        if running:
            self.run_btn.configure(state="disabled")
            self.stop_btn.configure(state="normal")
            self.pick_btn.configure(state="disabled")
            self.browser_btn.configure(state="disabled")
            self.browser_close_btn.configure(state="disabled")
            self.status_var.set("运行中…")
        else:
            self.run_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")
            if self.picker_stop is None:
                self.pick_btn.configure(state="normal")
            self.status_var.set("就绪")
            self._refresh_browser_btn()

    def _on_cfg_change(self):
        self.cfg["show_window"] = bool(self.var_show.get())
        self.cfg["close_after_run"] = bool(self.var_close.get())
        self.cfg["close_to_tray"] = bool(self.var_tray.get())
        save_config(self.cfg)

    def _int_value(self, var, default, lo, hi):
        try:
            v = int(float(str(var.get()).strip()))
        except Exception:
            v = default
        return max(lo, min(hi, v))

    def _on_loop_change(self):
        self.cfg["loop_count"] = self._int_value(self.loop_var, 1, 0, 999999)
        self.cfg["loop_delay"] = self._int_value(self.loop_delay_var, 3, 0, 86400)
        save_config(self.cfg)

    def _on_run(self):
        if self.worker is not None:
            return
        if self.picker_stop is not None:
            messagebox.showinfo("提示", "正在拾取元素，请先点「结束拾取」")
            return
        if not self.flow.get("steps"):
            messagebox.showinfo("提示", "当前流程没有步骤，请先添加步骤")
            return
        if self.dirty:
            if not self._save_current(quiet=True):
                return
        self._on_cfg_change()
        self._on_loop_change()
        self.stop_event = threading.Event()
        flow_copy = json.loads(json.dumps(self.flow, ensure_ascii=False))
        self._set_running(True)
        self._log("info", "=" * 40)
        self.worker = threading.Thread(target=self._run_worker, args=(flow_copy,), daemon=True)
        self.worker.start()

    def _run_worker(self, flow):
        def log(lvl, msg):
            self.queue.put(("log", lvl, msg))

        ok = False
        rounds = 0
        runner = None
        try:
            runner = engine.Runner(self.cfg, log)
            ok, rounds = runner.run_loop(
                flow,
                self.stop_event,
                count=self.cfg.get("loop_count", 1),
                delay=self.cfg.get("loop_delay", 3),
                on_round=lambda n: self.queue.put(("round", n)),
            )
        except engine.Stopped:
            log("warn", "已手动停止")
        except Exception as e:
            log("error", "运行异常：%s" % e)
        finally:
            if runner is not None:
                try:
                    runner.close()
                except Exception as e:
                    log("warn", "运行收尾出错：%s" % e)
            if rounds and rounds != 1:
                log("info", "本次共执行 %d 轮" % rounds)
            self.queue.put(("done", ok))

    def _on_stop(self):
        if self.stop_event is not None and not self.stop_event.is_set():
            self.stop_event.set()
            self.status_var.set("正在停止…")
            self._log("warn", "收到停止指令，等待当前操作结束…")

    def _on_done(self, ok):
        self.worker = None
        self.stop_event = None
        self._set_running(False)
        self._log("ok" if ok else "warn", "运行结束" if ok else "运行结束（未完成）")

    # ------------------------------------------------------------ 日志与轮询

    def _log(self, lvl, msg):
        ts = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", "[%s] %s\n" % (ts, msg), lvl)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")
        try:
            os.makedirs(LOGS_DIR, exist_ok=True)
            path = os.path.join(LOGS_DIR, time.strftime("run-%Y%m%d.log"))
            with open(path, "a", encoding="utf-8") as f:
                f.write("[%s] [%s] %s\n" % (ts, lvl, msg))
        except Exception:
            pass

    def _poll(self):
        try:
            while True:
                item = self.queue.get_nowait()
                kind = item[0]
                if kind == "log":
                    self._log(item[1], item[2])
                elif kind == "done":
                    self._on_done(item[1])
                elif kind == "picked":
                    self._on_picked(item[1])
                elif kind == "pick_stopped":
                    self._finish_picker_ui()
                    self._log("warn", "已退出拾取")
                elif kind == "pick_error":
                    self._finish_picker_ui()
                    self._log("error", "拾取失败：%s" % item[1])
                    self._ensure_foreground()
                    messagebox.showerror("拾取失败", item[1])
                elif kind == "browser_state":
                    self._state_checking = False
                    self.browser_alive = bool(item[1])
                    self._refresh_browser_btn()
                elif kind == "round":
                    total = self.cfg.get("loop_count", 1)
                    if total == 0:
                        self.status_var.set("运行中…（第 %d 轮 · 一直循环）" % item[1])
                    elif total > 1:
                        self.status_var.set("运行中…（第 %d/%d 轮）" % (item[1], total))
                elif kind == "browser_ready":
                    self.browser_alive = True
                    self._set_browser_busy(False)
                    self._log("ok", "浏览器已打开，可以自由操作；AutoFlow 不会有下一步动作直到你点运行")
                elif kind == "browser_shown":
                    self.browser_alive = True
                    self._set_browser_busy(False)
                    self._log("ok", "浏览器窗口已显示在屏幕上")
                elif kind == "browser_error":
                    self._set_browser_busy(False)
                    self._log("error", "打开浏览器失败：%s" % item[1])
                    self._ensure_foreground()
                    messagebox.showerror("打开浏览器失败", item[1])
                elif kind == "browser_closed":
                    self.browser_alive = False
                    self._set_browser_busy(False)
                    if item[1]:
                        self._log("ok", "自动化浏览器已关闭，可随时点「打开浏览器」重新启动")
                    else:
                        self._log("warn", "浏览器未能完全关闭，可稍后重试或重启电脑后清理")
                elif kind == "orphans":
                    self._handle_orphans(item[1])
                elif kind == "activate":
                    self._show_window()
                elif kind == "quit":
                    self._quit_app()
        except queue.Empty:
            pass
        if not self._quitting and time.time() >= self._next_state_check:
            self._next_state_check = time.time() + 2.0
            self._schedule_browser_state()
        self.after(120, self._poll)

    def _handle_orphans(self, pids):
        if not pids or self._quitting:
            return
        if (
            self.worker is not None
            or self.picker_stop is not None
            or engine.port_alive(self.cfg.get("port", 9333))
        ):
            self._log("info", "检测到自动化浏览器已在运行，后续操作会直接复用它")
            return
        self._ensure_foreground()
        ok = messagebox.askyesno(
            "清理残留浏览器",
            "发现上次没有正常退出的自动化浏览器进程（%d 个）。\n"
            "残留进程会占用浏览器配置，导致下次无法启动。\n\n"
            "是否立即清理？\n"
            "（只清理 AutoFlow 自己的浏览器，不影响你日常使用的 Edge）" % len(pids),
        )
        if not ok:
            self._log("warn", "未清理残留进程，下次启动浏览器可能失败")
            return

        def work():
            n = engine.kill_pids(pids)
            self.queue.put(("log", "info", "已清理残留的自动化浏览器进程：%d 个" % n))

        threading.Thread(target=work, daemon=True).start()


class PickedDialog(tk.Toplevel):
    """拾取结果对话框：选择对这个元素做什么。"""

    def __init__(self, parent, info):
        super().__init__(parent)
        self.title("拾取结果")
        self.resizable(False, False)
        self.transient(parent)
        self.result = None

        tag = info.get("tag") or ""
        text = info.get("text") or ""
        selector = info.get("selector") or ""
        match = info.get("match") or "css"

        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)

        head = tag
        if text:
            head += " “%s”" % text[:30]
        ttk.Label(body, text="已选中：<%s>" % head, font=FONT_BOLD).pack(anchor="w")
        frame = info.get("frame") or []
        ttk.Label(
            body,
            text="自动定位：%s" % selector,
            foreground="#666",
            font=FONT_LOG,
        ).pack(anchor="w", pady=(4, 2 if frame else 12))
        if frame:
            ttk.Label(
                body,
                text="所在位置：内嵌页面 %s" % engine.frame_label(frame),
                foreground="#666",
                font=FONT_LOG,
            ).pack(anchor="w", pady=(0, 12))

        ttk.Label(body, text="要对它做什么？", font=FONT).pack(anchor="w")
        self.var_action = tk.StringVar(value="fill" if info.get("inputLike") else "click")
        ttk.Radiobutton(
            body, text="点击这个元素", variable=self.var_action, value="click"
        ).pack(anchor="w", pady=(6, 2))
        ttk.Radiobutton(
            body, text="在这个元素里输入文字", variable=self.var_action, value="fill"
        ).pack(anchor="w")

        self.text_var = tk.StringVar()
        self.entry = ttk.Entry(body, textvariable=self.text_var, width=36, font=FONT)
        self.entry.pack(anchor="w", pady=(4, 4))
        ttk.Label(
            body,
            text="输入内容可包含 {{date}} {{time}} 等变量",
            foreground="#888",
            font=FONT_LOG,
        ).pack(anchor="w", pady=(0, 12))

        btnrow = ttk.Frame(body)
        btnrow.pack(anchor="e")
        ttk.Button(btnrow, text="确定", command=self._ok).pack(side="left", padx=(0, 8))
        ttk.Button(btnrow, text="取消", command=self._cancel).pack(side="left")

        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self._cancel())

        self.update_idletasks()
        try:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            w, h = self.winfo_reqwidth(), self.winfo_reqheight()
            self.geometry(
                "+%d+%d"
                % (max(0, (sw - w) // 2), max(40, (sh - h) // 3))
            )
        except Exception:
            pass
        try:
            self.attributes("-topmost", True)
            self.after(800, lambda: self.attributes("-topmost", False))
            self.deiconify()
            self.lift()
            self.focus_force()
        except Exception:
            pass
        if self.var_action.get() == "fill":
            self.entry.focus_set()
        try:
            self.grab_set()
        except Exception:
            pass

    def _ok(self):
        if self.var_action.get() == "fill":
            text = self.text_var.get()
            if not text:
                messagebox.showwarning("提示", "请输入要写入的文字", parent=self)
                return
            self.result = ("fill", text)
        else:
            self.result = ("click", "")
        self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()


def _main():
    selftest = "--selftest" in sys.argv
    guard = None
    if not selftest:
        try:
            guard = instance.SingleInstance()
        except Exception:
            guard = None
        if guard is not None and guard.already_running:
            # 已经有一个 AutoFlow 在运行：唤醒它的窗口，本进程退出
            if not guard.signal_existing():
                ctypes.windll.user32.MessageBoxW(
                    0,
                    "AutoFlow 已在运行，但无法唤醒它的窗口。\n"
                    "请在任务管理器中结束 pythonw.exe 后重新打开。",
                    "AutoFlow",
                    0x30,
                )
            return

    app = App(selftest=selftest)
    if guard is not None:
        guard.start_waiting(lambda: app.queue.put(("activate",)))

    if selftest:
        app.after(1200, app.destroy)
        app.mainloop()
        if guard is not None:
            guard.close()
        print("GUI SELFTEST PASSED")
        return
    app.mainloop()
    if guard is not None:
        guard.close()


def main():
    try:
        _main()
    except Exception:
        import traceback

        detail = traceback.format_exc()
        try:
            os.makedirs(LOGS_DIR, exist_ok=True)
            path = os.path.join(LOGS_DIR, "error.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(
                    "\n===== %s =====\n%s\n"
                    % (time.strftime("%Y-%m-%d %H:%M:%S"), detail)
                )
        except Exception:
            pass
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                "AutoFlow 启动或运行失败：\n\n%s\n\n详细信息已写入 logs\\error.log"
                % detail[-1200:],
                "AutoFlow",
                0x10,
            )
        except Exception:
            pass


if __name__ == "__main__":
    main()

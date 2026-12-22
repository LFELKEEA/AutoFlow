# -*- coding: utf-8 -*-
"""界面集成自检：打开浏览器 -> 在自己停留的页面拾取 -> 生成步骤 -> 退出。"""
import os
import sys
import threading
import time
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as appmod
import engine

page_url = "file:///" + os.path.join(engine.APP_DIR, "test_page.html").replace("\\", "/")
STATE = {"clicked": False}


class FakeDialog(tk.Toplevel):
    """代替拾取结果对话框，自动选择「点击」。"""

    def __init__(self, parent, info):
        super().__init__(parent)
        self.withdraw()
        self.result = ("click", "")
        print("拾取结果对话框：", info.get("selector"), info.get("url"))
        self.after(50, self.destroy)


def click_element(selector):
    targets = engine.http_json("http://127.0.0.1:9333/json/list", timeout=3)
    pages = [t for t in targets if t.get("type") == "page" and "test_page" in (t.get("url") or "")]
    assert pages, "没有找到测试页面"
    c = engine.CDP(pages[0]["webSocketDebuggerUrl"], timeout=8)
    try:
        expr = engine.js_element_rect(engine.js_find_element(selector, "css"))
        res = c.call(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True, "awaitPromise": True},
        )
        rect = res["result"]["value"]
        for typ, extra in (
            ("mouseMoved", {}),
            ("mousePressed", {"button": "left", "clickCount": 1}),
            ("mouseReleased", {"button": "left", "clickCount": 1}),
        ):
            params = {"type": typ, "x": rect["x"], "y": rect["y"]}
            params.update(extra)
            c.call("Input.dispatchMouseEvent", params)
    finally:
        c.close()


def main():
    appmod.PickedDialog = FakeDialog
    app = appmod.App(selftest=False)
    app.flow = {"name": "gui-pick-test", "steps": [{"type": "nav", "url": page_url}]}
    app.dirty = False

    def open_browser():
        print("打开浏览器")
        app._open_browser()

    def start_pick():
        if app.browser_busy:
            app.after(250, start_pick)
            return
        assert app.browser_alive, "浏览器未就绪"
        print("开始拾取")
        app._toggle_picker()
        app.after(900, do_click)

    def do_click():
        if app.picker is None or app.picker.runner.cdp is None:
            app.after(250, do_click)
            return
        print("点击 #go")
        click_element("#go")
        STATE["clicked"] = True

    def wait_picked():
        steps = app.flow.get("steps", [])
        if len(steps) < 2:
            app.after(250, wait_picked)
            return
        st = steps[-1]
        print("生成步骤:", st)
        STATE["step"] = st
        app.dirty = False
        print("退出程序")
        app._quit_app()

    app.after(600, open_browser)
    app.after(1500, start_pick)
    app.after(2200, wait_picked)
    app.mainloop()

    st = STATE.get("step") or {}
    assert st.get("type") == "click", "没有生成点击步骤: %r" % st
    assert st.get("target") == "#go", "拾取目标不正确: %r" % st
    assert app.tray is None
    print("退出后浏览器仍在运行:", engine.port_alive(9333))
    assert engine.port_alive(9333), "AutoFlow 退出后不应关闭浏览器"

    # 测试收尾：显式关闭浏览器，避免影响后续用例
    engine.shutdown_browser(9333, engine.PROFILE_DIR, force=True)
    assert not engine.port_alive(9333)
    print("GUI PICK TEST PASSED")


if __name__ == "__main__":
    main()

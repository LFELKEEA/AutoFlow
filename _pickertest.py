# -*- coding: utf-8 -*-
"""拾取器自检：模拟鼠标点选，验证选择器生成。"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine

# 使用独立端口和 profile，避免影响用户正在使用的自动化浏览器
TEST_PORT = 9444
TEST_PROFILE = os.path.join(engine.APP_DIR, "data", "test-profile")


def log(lvl, msg):
    print("[%s] %s" % (lvl, msg), flush=True)


def main():
    page_url = "file:///" + os.path.join(engine.APP_DIR, "test_page.html").replace("\\", "/")
    cfg = {"port": TEST_PORT}
    assert TEST_PROFILE != engine.PROFILE_DIR
    p = engine.Picker(cfg, log)
    p.runner.profile_dir = TEST_PROFILE
    try:
        r = p.begin(page_url)
        time.sleep(0.5)
        print("脚本注入状态:", r.evaluate("window.__autoflowPickerActive === true"))
        activated = r.activate_window()
        print("浏览器窗口激活:", activated)
        assert activated, "应能把自动化浏览器窗口提到前台"

        def click_sel(sel):
            rect = r.evaluate(engine.js_element_rect(engine.js_find_element(sel, "css")))
            r._mouse_click(rect["x"], rect["y"])

        # 场景1：点击有 id 的按钮
        click_sel("#go")
        info = p.poll(timeout=8)
        print("场景1(按钮#go):", json.dumps(info, ensure_ascii=False))
        assert info and info["selector"] == "#go" and info["match"] == "css", info
        assert info["tag"] == "button" and info["inputLike"] is False

        # 场景2：点击输入框
        p._inject()
        time.sleep(0.3)
        click_sel("#q")
        info2 = p.poll(timeout=8)
        print("场景2(输入框#q):", json.dumps(info2, ensure_ascii=False))
        assert info2 and info2["selector"] == "#q" and info2["inputLike"] is True

        # 场景3：点击无 id 的元素（h1）
        p._inject()
        time.sleep(0.3)
        rect = r.evaluate(engine.js_element_rect(engine.js_find_element("h1", "css")))
        r._mouse_click(rect["x"], rect["y"])
        info3 = p.poll(timeout=8)
        print("场景3(标题h1):", json.dumps(info3, ensure_ascii=False))
        assert info3 and info3["selector"], info3

        # 场景4：生成的选择器实际可用
        sel = info3["selector"]
        match = info3["match"]
        ok = r.evaluate(engine.js_element_exists(engine.js_find_element(sel, match)))
        print("场景3生成的选择器可用:", ok)
        assert ok

        # 场景4b：点到页面空白处不应把 body 当成选中结果
        p._inject()
        time.sleep(0.3)
        size = r.evaluate("({w: innerWidth, h: innerHeight})")
        r._mouse_click(size["w"] - 6, size["h"] - 6)
        blank = p.poll(timeout=1.0)
        print("空白处点击结果:", blank)
        assert blank is None, "点击空白处不应选中 body"
        rect = r.evaluate(engine.js_element_rect(engine.js_find_element("#go", "css")))
        r._mouse_click(rect["x"], rect["y"])
        info4 = p.poll(timeout=8)
        print("空白后继续拾取:", info4)
        assert info4 and info4["selector"] == "#go"

        # 场景5：拾取模式下窗口应在屏幕内（用户可见可操作）
        def window_bounds(runner):
            ver = runner._http_json("/json/version", timeout=2)
            b = engine.CDP(ver["webSocketDebuggerUrl"], timeout=5)
            try:
                win = b.call("Browser.getWindowForTarget", {"targetId": runner.page_id})
                return b.call("Browser.getWindowBounds", {"windowId": win["windowId"]})
            finally:
                b.close()

        wb = window_bounds(r).get("bounds", {})
        print("拾取时窗口位置:", wb.get("left"), wb.get("top"))
        assert (wb.get("left") or -32000) > -1000, "拾取时窗口应在屏幕内"

        # 场景6：之后运行流程（后台模式）窗口应自动移回屏幕外
        p.stop_and_detach()
        cfg_run = {"port": TEST_PORT, "show_window": False, "close_after_run": True}
        r2 = engine.Runner(cfg_run, log)
        r2.profile_dir = TEST_PROFILE
        try:
            flow = {"steps": [{"type": "delay", "ms": "100"}]}
            ok = r2.run(flow, __import__("threading").Event())
            wb2 = window_bounds(r2).get("bounds", {})
            print("运行模式窗口位置:", wb2.get("left"), wb2.get("top"))
            assert ok
            assert (wb2.get("left") or 0) <= -20000, "运行模式下窗口应在屏幕外"
        finally:
            r2.close()
        print("PICKER + WINDOW TEST PASSED")
    finally:
        try:
            p.stop_and_detach()
        except Exception:
            pass
        try:
            engine.shutdown_browser(TEST_PORT, TEST_PROFILE, force=False)
            if engine.port_alive(TEST_PORT):
                engine.shutdown_browser(TEST_PORT, TEST_PROFILE, force=True, wait=2.0)
        except Exception:
            pass


if __name__ == "__main__":
    main()

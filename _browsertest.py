# -*- coding: utf-8 -*-
"""「打开浏览器后再拾取」以及浏览器生命周期自检。"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine


def log(lvl, msg):
    print("[%s] %s" % (lvl, msg), flush=True)


def browser_call(port, method, params=None):
    ver = engine.http_json("http://127.0.0.1:%d/json/version" % port, timeout=3)
    b = engine.CDP(ver["webSocketDebuggerUrl"], timeout=8)
    try:
        return b.call(method, params or {})
    finally:
        b.close()


def main():
    page_url = "file:///" + os.path.join(engine.APP_DIR, "test_page.html").replace("\\", "/")
    port = 9333
    cfg = {"port": port, "show_window": True, "close_after_run": False}

    # 1) 模拟点「打开浏览器」：显示浏览器、打开流程里的网址，然后断开 CDP 连接
    r = engine.Runner(cfg, log)
    r.start_browser()
    r.navigate(page_url, threading.Event())
    runner_window = None
    try:
        ver = r._http_json("/json/version", timeout=2)
        b = engine.CDP(ver["webSocketDebuggerUrl"], timeout=5)
        try:
            win = b.call("Browser.getWindowForTarget", {"targetId": r.page_id})
            runner_window = b.call("Browser.getWindowBounds", {"windowId": win["windowId"]})
        finally:
            b.close()
    finally:
        r.close_after = False
        r.close()
    wb = (runner_window or {}).get("bounds", {})
    print("打开浏览器时窗口位置:", wb.get("left"), wb.get("top"))
    assert (wb.get("left") or -32000) > -1000, "打开浏览器时应显示在屏幕内"
    assert engine.port_alive(port)

    # 2) 用户在浏览器里自己打开/停留的页面：拾取时不得强制导航到流程网址
    p = engine.Picker({"port": port}, log)
    try:
        r2 = p.begin("https://cn.bing.com/")
        time.sleep(0.4)
        current = r2.evaluate("location.href") or ""
        print("拾取时当前页面:", current)
        assert "test_page.html" in current, "浏览器已运行时，拾取不应强制导航"
        assert r2.evaluate("window.__autoflowPickerActive === true")

        # 3) 用户新开一个标签页，拾取应跟随到当前可见标签页
        target = browser_call(
            port,
            "Target.createTarget",
            {"url": page_url + "#tab2", "background": False},
        )
        tab2 = target.get("targetId")
        time.sleep(0.8)
        active = r2.find_active_page()
        print("当前可见标签页:", (active or {}).get("url"), (active or {}).get("id") == tab2)
        assert active and active.get("id") == tab2, "没有识别到用户新开的标签页"
        moved = r2.follow_visible_page()
        print("切换到可见标签页:", moved, r2.page_id == tab2)
        assert moved and r2.page_id == tab2

        # 4) 在新标签页上拾取
        p._inject()
        time.sleep(0.3)
        rect = r2.evaluate(engine.js_element_rect(engine.js_find_element("#go", "css")))
        r2._mouse_click(rect["x"], rect["y"])
        info = p.poll(timeout=8)
        print("新标签页拾取结果:", json.dumps(info, ensure_ascii=False))
        assert info and info["selector"] == "#go"
        assert "#tab2" in (info.get("url") or "")

        # 5) 残留进程检测（只应命中本应用的独立 profile）
        pids = engine.edge_pids_for_profile(engine.PROFILE_DIR)
        print("自动化浏览器进程数:", len(pids))
        assert pids, "没有检测到自动化浏览器进程"
    finally:
        try:
            p.stop_and_detach()
        except Exception:
            pass

    # 6) 彻底关闭并确认端口释放、进程清理
    ok = engine.shutdown_browser(port, engine.PROFILE_DIR, force=True)
    print("关闭浏览器:", ok, "端口在线:", engine.port_alive(port))
    assert ok and not engine.port_alive(port)
    time.sleep(0.8)
    left = engine.edge_pids_for_profile(engine.PROFILE_DIR)
    print("关闭后残留进程数:", len(left))
    assert not left, "关闭后仍有残留的自动化浏览器进程"

    print("BROWSER SESSION TEST PASSED")


if __name__ == "__main__":
    main()

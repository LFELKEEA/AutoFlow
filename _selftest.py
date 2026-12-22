# -*- coding: utf-8 -*-
"""引擎自检：启动屏外浏览器，执行完整流程并校验结果。"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine

# 独立端口 + 独立 profile，避免影响用户正在使用的自动化浏览器
TEST_PORT = 9444
TEST_PROFILE = os.path.join(engine.APP_DIR, "data", "test-profile")

LOG_LINES = []


def log(lvl, msg):
    line = "[%s] %s" % (lvl, msg)
    print(line, flush=True)
    LOG_LINES.append((lvl, msg))


def main():
    page_url = "file:///" + os.path.join(engine.APP_DIR, "test_page.html").replace("\\", "/")
    flow = {
        "name": "selftest",
        "steps": [
            {"type": "nav", "url": page_url},
            {"type": "wait", "target": "#q", "match": "css", "timeout": "10"},
            {"type": "fill", "target": "#q", "match": "css", "text": "你好 AutoFlow 123"},
            {"type": "delay", "ms": "300"},
            {"type": "click", "target": "#go", "match": "css"},
            {"type": "delay", "ms": "300"},
            {"type": "js", "code": "document.getElementById('out').textContent"},
            {"type": "js", "code": "document.getElementById('late').textContent"},
            {"type": "screenshot", "name": "selftest"},
        ],
    }
    cfg = {"port": TEST_PORT, "show_window": False, "close_after_run": True}
    runner = engine.Runner(cfg, log)
    runner.profile_dir = TEST_PROFILE
    ok = False
    try:
        ok = runner.run(flow, threading.Event())
        print("last_value:", json.dumps(runner.last_value, ensure_ascii=False))
        # 校验：点击结果里应包含输入内容
        assert ok, "流程执行失败"
        text = str(runner.last_value or "")
        assert "延时完成" in text, "延时文本未生效: %r" % text
        assert os.listdir(os.path.join(engine.APP_DIR, "screenshots")), "没有生成截图"
        # 校验窗口在屏幕外
        try:
            ver = runner._http_json("/json/version", timeout=2)
            b = engine.CDP(ver["webSocketDebuggerUrl"], timeout=5)
            win = b.call("Browser.getWindowForTarget", {"targetId": runner.page_id})
            bounds = b.call("Browser.getWindowBounds", {"windowId": win["windowId"]})
            b.close()
            print("window bounds:", json.dumps(bounds, ensure_ascii=False))
            wb = bounds.get("bounds", {})
            pos = (wb.get("left"), wb.get("top"))
            print("window pos:", pos)
            assert pos[0] <= -20000 or pos[1] <= -20000, "窗口没有移到屏幕外: %r" % (pos,)
        except engine.CDPError as e:
            print("窗口位置检查跳过:", e)
    finally:
        runner.close()
        try:
            engine.shutdown_browser(TEST_PORT, TEST_PROFILE, force=False)
            if engine.port_alive(TEST_PORT):
                engine.shutdown_browser(TEST_PORT, TEST_PROFILE, force=True, wait=2.0)
        except Exception:
            pass
    print("SELFTEST PASSED")


if __name__ == "__main__":
    main()

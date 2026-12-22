# -*- coding: utf-8 -*-
"""界面集成自检：打开浏览器 -> 显示/复用 -> 退出 AutoFlow 后浏览器仍独立运行。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as appmod
import engine

page_url = "file:///" + os.path.join(engine.APP_DIR, "test_page.html").replace("\\", "/")
STATE = {}


def main():
    app = appmod.App(selftest=False)
    app.flow = {"name": "gui-open-test", "steps": [{"type": "nav", "url": page_url}]}
    app.dirty = False

    def start_open():
        print("点击「打开浏览器」")
        app._open_browser()

    def watch_open():
        if app.browser_busy:
            app.after(250, watch_open)
            return
        STATE["alive"] = app.browser_alive
        STATE["btn"] = app.browser_btn.cget("text")
        STATE["close_state"] = str(app.browser_close_btn.cget("state"))
        print("浏览器在线:", app.browser_alive, "按钮:", STATE["btn"], "关闭按钮:", STATE["close_state"])
        assert app.browser_alive, "浏览器没有启动"
        assert "显示浏览器" in STATE["btn"]
        assert STATE["close_state"] == "normal"
        print("再次点击「显示浏览器」")
        app._on_browser_btn()
        app.after(600, watch_show)

    def watch_show():
        if app.browser_busy:
            app.after(250, watch_show)
            return
        STATE["alive2"] = app.browser_alive
        print("显示后浏览器在线:", app.browser_alive)
        assert app.browser_alive
        print("退出 AutoFlow（浏览器应保持运行）")
        app._quit_app()

    app.after(600, start_open)
    app.after(1400, watch_open)
    app.mainloop()

    print("托盘已移除:", app.tray is None)
    STATE["alive_after_quit"] = engine.port_alive(9333)
    print("退出后浏览器仍在运行:", STATE["alive_after_quit"])
    assert app.tray is None
    assert STATE["alive_after_quit"], "AutoFlow 退出后不应关闭浏览器"

    # 测试收尾：显式关闭，避免影响后续用例
    ok = engine.shutdown_browser(9333, engine.PROFILE_DIR, force=True)
    time.sleep(0.6)
    left = engine.edge_pids_for_profile(engine.PROFILE_DIR)
    print("手动关闭:", ok, "端口在线:", engine.port_alive(9333), "残留进程:", len(left))
    assert not engine.port_alive(9333)
    assert not left
    print("GUI OPEN BROWSER TEST PASSED")


if __name__ == "__main__":
    main()

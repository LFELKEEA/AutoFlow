# -*- coding: utf-8 -*-
"""界面生命周期自检：托盘隐藏 -> 重新唤醒 -> 彻底退出。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as appmod
import engine

STATE = {}


def main():
    app = appmod.App(selftest=False)

    def after_start():
        STATE["tray_ready"] = bool(app.tray and app.tray.ready.is_set())
        STATE["own_icon"] = bool(app.tray and getattr(app.tray, "_owns_icon", False))
        print("托盘就绪:", STATE["tray_ready"], "自有图标:", STATE["own_icon"])
        # 走真实的窗口 X 关闭路径
        app._on_close()
        STATE["hidden"] = app._hidden
        STATE["state"] = app.state()
        print("窗口已隐藏:", app._hidden, "状态:", STATE["state"])
        app.queue.put(("activate",))

    def after_activate():
        STATE["shown"] = not app._hidden
        print("窗口已唤醒:", not app._hidden)
        print("彻底退出…")
        app._quit_app()

    app.after(700, after_start)
    app.after(1800, after_activate)
    app.mainloop()

    print("托盘已移除:", app.tray is None)
    print("端口已释放:", not engine.port_alive(9333))
    assert STATE.get("tray_ready"), "托盘未就绪"
    assert STATE.get("own_icon"), "托盘没有使用 AutoFlow 自己的图标"
    assert STATE.get("hidden"), "窗口未隐藏"
    assert STATE.get("state") == "withdrawn", "窗口应处于隐藏（后台）状态"
    assert STATE.get("shown"), "窗口未重新唤醒"
    assert app.tray is None
    assert not engine.port_alive(9333)
    print("LIFECYCLE TEST PASSED")


if __name__ == "__main__":
    main()

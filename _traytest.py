# -*- coding: utf-8 -*-
"""托盘与单实例自检。"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import instance
import tray


def main():
    t = tray.TrayIcon(
        tooltip="AutoFlow 自检",
        edge_path=None,
        on_show=lambda: print("tray: on_show"),
        on_quit=lambda: print("tray: on_quit"),
    )
    t.start()
    ok = t.wait_ready(3.0)
    print("tray ready:", ok, "failed:", t.failed)
    print("custom icon:", bool(t.hicon), "owns:", t._owns_icon, "guid mode:", t._use_guid)
    assert os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "autoflow.ico"))
    assert t._owns_icon, "没有加载 AutoFlow 自己的图标"
    assert t._use_guid, "托盘图标没有使用独立 GUID"
    assert ok, "托盘图标创建失败: %s" % t.failed
    try:
        import winreg

        root = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Control Panel\NotifyIconSettings"
        )
        found = None
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                k = winreg.OpenKey(root, name)
                val = None
                for field in ("IconGuid", "Guid"):
                    try:
                        val, _ = winreg.QueryValueEx(k, field)
                        break
                    except OSError:
                        pass
                if val and str(val).strip("{}").lower() == tray.TRAY_GUID.strip("{}").lower():
                    found = name
            except OSError:
                pass
        print("registry guid entry:", found)
        assert found, "托盘图标没有以独立 GUID 注册"
        winreg.CloseKey(root)
    except OSError:
        print("registry check skipped")
    time.sleep(0.5)
    print("notify:", t.notify("AutoFlow 自检", "托盘图标工作正常"))
    print("tooltip:", t.set_tooltip("AutoFlow 自检中"))
    time.sleep(0.6)
    t.stop()
    print("tray stopped")

    # 单实例：第一个实例占位，子进程应检测到"已在运行"
    g1 = instance.SingleInstance("Local\\AutoFlow_Test_Mutex", "Local\\AutoFlow_Test_Event")
    print("first already_running:", g1.already_running)
    assert not g1.already_running
    hits = []

    def on_activate():
        hits.append(time.time())

    g1.start_waiting(on_activate)

    code = (
        "import sys; sys.path.insert(0, r'%s'); import instance; "
        "g=instance.SingleInstance('Local\\\\AutoFlow_Test_Mutex','Local\\\\AutoFlow_Test_Event'); "
        "print('SECOND_ALREADY', g.already_running); "
        "print('SECOND_SIGNAL', g.signal_existing())" % os.path.dirname(os.path.abspath(__file__))
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=20
    )
    print(out.stdout.strip())
    assert "SECOND_ALREADY True" in out.stdout
    assert "SECOND_SIGNAL True" in out.stdout
    time.sleep(0.8)
    print("activation callbacks:", len(hits))
    assert hits, "命名事件没有唤醒第一个实例"
    g1.close()

    # 关闭后应能重新获取（模拟"退出后重新打开"）
    g2 = instance.SingleInstance("Local\\AutoFlow_Test_Mutex", "Local\\AutoFlow_Test_Event")
    print("reopen already_running:", g2.already_running)
    assert not g2.already_running
    g2.close()
    print("TRAY + INSTANCE TEST PASSED")


if __name__ == "__main__":
    main()

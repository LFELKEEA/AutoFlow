# -*- coding: utf-8 -*-
"""独立打开 / 显示 AutoFlow 的自动化浏览器，不需要启动 AutoFlow 界面。

浏览器进程与 AutoFlow 完全独立：
- 关闭 AutoFlow 不会关闭浏览器；
- 之后再次运行 AutoFlow 或本脚本，会直接复用它当前打开的页面。
"""

import ctypes
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine


def main():
    cfg = {
        "port": 9333,
        "show_window": True,
        "close_after_run": False,
        "edge_path": "",
    }
    try:
        with open(os.path.join(engine.APP_DIR, "config.json"), "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    cfg["show_window"] = True
    cfg["close_after_run"] = False

    runner = engine.Runner(cfg, lambda lvl, msg: None)
    try:
        runner.start_browser()
    except Exception as e:
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                "无法打开自动化浏览器：\n\n%s\n\n"
                "若提示配置被占用，请稍等几秒重试；仍失败可删除 data\\edge-profile 后重试。"
                % e,
                "AutoFlow 浏览器",
                0x10,
            )
        except Exception:
            pass
        sys.exit(1)
    finally:
        # 浏览器独立运行，本脚本退出不关闭它
        runner.close_after = False
        try:
            runner.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()

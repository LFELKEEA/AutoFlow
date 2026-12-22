# -*- coding: utf-8 -*-
"""循环功能自检：固定轮数 + 无限循环 + 停止响应。"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine

LOG = []


def log(lvl, msg):
    print("[%s] %s" % (lvl, msg), flush=True)
    LOG.append((lvl, msg))


def main():
    cfg = {"port": 9333, "show_window": False, "close_after_run": False}
    flow = {"steps": [{"type": "delay", "ms": "100"}]}

    r = engine.Runner(cfg, log)
    rounds = []
    started = time.time()
    try:
        ok, n = r.run_loop(flow, threading.Event(), count=3, delay=0.4, on_round=rounds.append)
        elapsed = time.time() - started
        print("固定轮数：ok=%s rounds=%s 用时=%.1fs" % (ok, n, elapsed))
        assert ok and n == 3 and rounds == [1, 2, 3]
        assert elapsed >= 0.8, "每轮间隔没有生效"
        assert engine.port_alive(9333), "运行结束后浏览器不应被关闭"
    finally:
        r.close_after = False
        r.close()

    # 无限循环：执行至少 3 轮后手动停止，应能及时退出
    r2 = engine.Runner(cfg, log)
    rounds2 = []
    stop = threading.Event()
    t = threading.Thread(
        target=lambda: r2.run_loop(flow, stop, count=0, delay=0.2, on_round=rounds2.append),
        daemon=True,
    )
    t.start()
    deadline = time.time() + 20
    while len(rounds2) < 3 and time.time() < deadline:
        time.sleep(0.1)
    assert len(rounds2) >= 3, "无限循环没有继续执行：%r" % rounds2
    stop.set()
    t.join(6)
    print("无限循环：已执行 %d 轮，停止后线程存活=%s" % (len(rounds2), t.is_alive()))
    assert not t.is_alive(), "停止后循环没有退出"
    r2.close_after = False
    r2.close()

    # 收尾：浏览器在 AutoFlow 退出后应保持运行，这里显式关闭
    assert engine.port_alive(9333)
    engine.shutdown_browser(9333, engine.PROFILE_DIR, force=True)
    assert not engine.port_alive(9333)
    print("LOOP TEST PASSED")


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""内嵌页面拾取/执行测试。

使用独立的端口和 profile（不会碰到用户正在使用的自动化浏览器），
浏览器窗口保持在屏幕外，全部通过 CDP 完成。
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine

TEST_PORT = 9444
TEST_PROFILE = os.path.join(engine.APP_DIR, "data", "test-profile")


def log(lvl, msg):
    print("[%s] %s" % (lvl, msg), flush=True)


def absolute_center(runner, chain, selector):
    world = runner.enter_frame(chain)
    rect = runner.evaluate_context(
        world["contextId"],
        engine.js_element_rect(engine.js_find_element(selector, "css")),
    )
    assert rect, "frame 内没找到元素 %s" % selector
    ox, oy = runner._frame_content_offset(world["frameId"])
    return rect["x"] + ox, rect["y"] + oy


def main():
    assert TEST_PROFILE != engine.PROFILE_DIR, "测试必须使用独立 profile"
    page_url = "file:///" + os.path.join(engine.APP_DIR, "test_frames.html").replace(
        "\\", "/"
    )
    cfg = {"port": TEST_PORT, "show_window": False, "close_after_run": False}
    p = engine.Picker(cfg, log)
    p.runner.profile_dir = TEST_PROFILE
    p.runner.show_window = False
    # 测试时不要弹到屏幕前，避免影响用户
    p.runner.set_window_visible = lambda visible: None
    p.runner.activate_window = lambda: False
    r = None
    r2 = None
    try:
        r = p.begin(page_url)
        time.sleep(0.6)
        frames = r.list_frames()
        print(
            "frames:",
            json.dumps(
                [
                    {"name": f["name"], "chain": [x["name"] for x in f["chain"]]}
                    for f in frames
                ],
                ensure_ascii=False,
            ),
        )
        assert len(frames) == 2, frames
        leaf = [f for f in frames if f["name"] == "innerFrame"][0]
        assert [f["name"] for f in leaf["chain"]] == ["outerFrame", "innerFrame"]

        # 1) 在深层 iframe 里模拟真实鼠标点击，拾取器应识别并记录 frame 链
        x, y = absolute_center(r, leaf["chain"], "#deepBtn")
        print("deepBtn 绝对坐标:", x, y)
        assert 0 < x < 1600 and 0 < y < 1000, (x, y)
        r._mouse_click(x, y)
        info = p.poll(timeout=8)
        print("拾取结果:", json.dumps(info, ensure_ascii=False))
        assert info and info["selector"] == "#deepBtn", info
        assert info["tag"] == "button" and info["inputLike"] is False, info
        chain = info.get("frame") or []
        assert [f["name"] for f in chain] == ["outerFrame", "innerFrame"], chain

        # 2) 在 iframe 里输入文字也能拾取（重新开启一轮拾取）
        p._sync_targets()
        for t in p._targets:
            p._inject_target(t)
        time.sleep(0.3)
        x, y = absolute_center(r, leaf["chain"], "#deepInput")
        r._mouse_click(x, y)
        info_input = p.poll(timeout=8)
        print("输入框拾取:", json.dumps(info_input, ensure_ascii=False))
        assert info_input and info_input["selector"] == "#deepInput", info_input
        assert info_input["inputLike"] is True
        assert [f["name"] for f in info_input["frame"]] == ["outerFrame", "innerFrame"]

        # 3) 带 frame 的步骤应真正作用在内层页面
        #    与 app 保存的格式一致：只保留 name/url，不依赖会变化的 frame id
        saved_chain = [
            {"name": f.get("name") or "", "url": f.get("url") or ""} for f in chain
        ]
        steps = [
            {"type": "click", "target": "#deepBtn", "match": "css", "frame": saved_chain},
            {
                "type": "fill",
                "target": "#deepInput",
                "match": "css",
                "text": "内层输入 OK",
                "frame": saved_chain,
            },
            {
                "type": "wait",
                "target": "#deepInput",
                "match": "css",
                "timeout": "3",
                "frame": saved_chain,
            },
            {
                "type": "scroll",
                "direction": "down",
                "pixels": "10",
                "frame": saved_chain,
            },
            {
                "type": "js",
                "code": "document.getElementById('deepOut').textContent",
                "frame": saved_chain,
            },
        ]
        for st in steps:
            print("步骤描述:", engine.step_desc(st))
        assert "内嵌页面" in engine.step_desc(steps[0])

        r2 = engine.Runner(cfg, log)
        r2.profile_dir = TEST_PROFILE
        r2.close_after = False
        ok = r2.run({"steps": steps}, threading.Event())
        print("执行结果:", ok, "JS 返回:", r2.last_value)
        assert ok, "带 frame 的流程执行失败"
        assert r2.last_value == "内层按钮已点击", r2.last_value

        w2 = r2.enter_frame(chain)
        value = r2.evaluate_context(
            w2["contextId"], "document.getElementById('deepInput').value"
        )
        print("输入框内容:", value)
        assert value == "内层输入 OK", value
        print("FRAME PICKER + EXEC TEST PASSED")
    finally:
        for obj in (r2,):
            if obj is not None:
                obj.close_after = False
                try:
                    obj.close()
                except Exception:
                    pass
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

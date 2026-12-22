# -*- coding: utf-8 -*-
"""跨域 iframe 测试：顶层页面和课程内容分别由两个端口提供。

验证拾取器进入跨域内嵌页面、生成 frame 链，以及执行时能点击/输入。
使用独立端口 9444 + 独立测试 profile，不影响正在使用的浏览器。
"""
import functools
import http.server
import json
import os
import socketserver
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine

TEST_PORT = 9444
TEST_PROFILE = os.path.join(engine.APP_DIR, "data", "test-profile")


def log(lvl, msg):
    print("[%s] %s" % (lvl, msg), flush=True)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


class TopHandler(Quiet):
    def do_GET(self):
        if self.path not in ("/", "/index.html"):
            self.send_error(404)
            return
        body = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            "<title>跨域 iframe 外层</title>"
            "<style>body{margin:0;font-family:sans-serif}"
            "iframe{position:absolute;left:50px;top:60px;width:420px;height:320px;"
            "border:2px solid #888}</style></head><body>"
            "<div style='padding:12px'>跨域 iframe 测试（外层）</div>"
            "<iframe name='outerFrame' src='http://127.0.0.1:%d/test_frames_mid.html'>"
            "</iframe></body></html>" % B_PORT
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_server(port, handler):
    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True

    srv = Server(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def absolute_center(runner, chain, selector):
    world = runner.enter_frame(chain)
    rect = runner.evaluate_context(
        world["contextId"],
        engine.js_element_rect(engine.js_find_element(selector, "css")),
    )
    assert rect, "跨域 frame 内没找到 %s" % selector
    ox, oy = runner._frame_content_offset(world["frameId"], world.get("chain"))
    return rect["x"] + ox, rect["y"] + oy


def main():
    global B_PORT
    b_srv = None
    a_srv = None
    p = None
    r2 = None
    try:
        b_handler = functools.partial(Quiet, directory=engine.APP_DIR)
        b_srv = start_server(0, b_handler)
        B_PORT = b_srv.server_address[1]
        a_srv = start_server(0, TopHandler)
        a_port = a_srv.server_address[1]
        top_url = "http://127.0.0.1:%d/" % a_port
        other_url = "http://127.0.0.1:%d/test_frames_mid.html" % B_PORT
        print("外层:", top_url, "内层:", other_url)

        cfg = {"port": TEST_PORT, "show_window": False, "close_after_run": False}
        p = engine.Picker(cfg, log)
        p.runner.profile_dir = TEST_PROFILE
        p.runner.show_window = False
        p.runner.set_window_visible = lambda visible: None
        p.runner.activate_window = lambda: False
        r = p.begin(top_url)
        time.sleep(0.8)
        frames = r.list_frames()
        print("frames:", json.dumps([f["name"] for f in frames], ensure_ascii=False))
        assert len(frames) == 2, frames
        leaf = [f for f in frames if f["name"] == "innerFrame"][0]

        x, y = absolute_center(r, leaf["chain"], "#deepBtn")
        print("跨域 deepBtn 坐标:", x, y)
        r._mouse_click(x, y)
        info = p.poll(timeout=8)
        print("拾取:", json.dumps(info, ensure_ascii=False))
        assert info and info["selector"] == "#deepBtn", info
        assert [f["name"] for f in info["frame"]] == ["outerFrame", "innerFrame"]
        saved = [
            {"name": f.get("name") or "", "url": f.get("url") or ""}
            for f in info["frame"]
        ]
        steps = [
            {"type": "click", "target": "#deepBtn", "match": "css", "frame": saved},
            {
                "type": "fill",
                "target": "#deepInput",
                "match": "css",
                "text": "跨域输入 OK",
                "frame": saved,
            },
            {
                "type": "js",
                "code": "document.getElementById('deepOut').textContent",
                "frame": saved,
            },
        ]
        r2 = engine.Runner(cfg, log)
        r2.profile_dir = TEST_PROFILE
        r2.close_after = False
        ok = r2.run({"steps": steps}, threading.Event())
        print("执行:", ok, "返回:", r2.last_value)
        assert ok and r2.last_value == "内层按钮已点击"
        w2 = r2.enter_frame(saved)
        value = r2.evaluate_context(
            w2["contextId"], "document.getElementById('deepInput').value"
        )
        assert value == "跨域输入 OK", value
        print("CROSS-ORIGIN FRAME TEST PASSED")
    finally:
        if r2 is not None:
            r2.close_after = False
            try:
                r2.close()
            except Exception:
                pass
        if p is not None:
            try:
                p.stop_and_detach()
            except Exception:
                pass
        for srv in (a_srv, b_srv):
            if srv is not None:
                try:
                    srv.shutdown()
                    srv.server_close()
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

# -*- coding: utf-8 -*-
"""组装安装载荷：源码 + 资源 + 便携 Python 运行时，并做启动自检。

只清理 build/payload 与 build/runtime 这两个由本脚本生成的目录。
"""

import os
import shutil
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")
PAYLOAD = os.path.join(BUILD, "payload")
RUNTIME = os.path.join(PAYLOAD, "runtime")
PYTHON_HOME = sys.base_prefix

APP_FILES = [
    "app.py",
    "engine.py",
    "browser.py",
    "tray.py",
    "instance.py",
    "config.json",
    "README.md",
    "LICENSE",
    "VERSION",
    "start.bat",
    "打开浏览器.bat",
    "test_page.html",
    "test_frames.html",
    "test_frames_mid.html",
    "test_frames_leaf.html",
]

APP_DIRS = ["assets", "flows"]


def safe_rmtree(path):
    path = os.path.abspath(path)
    if not path.startswith(BUILD + os.sep):
        raise RuntimeError("拒绝清理构建目录之外的路径：%s" % path)
    if os.path.isdir(path):
        shutil.rmtree(path)


def copy_app():
    icon = os.path.join(ROOT, "assets", "autoflow.ico")
    if not os.path.isfile(icon):
        print("生成应用图标…")
        subprocess.run([sys.executable, os.path.join(ROOT, "_makeicon.py")], check=True, cwd=ROOT)
    os.makedirs(PAYLOAD, exist_ok=True)
    for name in APP_FILES:
        src = os.path.join(ROOT, name)
        if not os.path.isfile(src):
            raise RuntimeError("缺少文件：%s" % src)
        shutil.copy2(src, os.path.join(PAYLOAD, name))
    for name in APP_DIRS:
        src = os.path.join(ROOT, name)
        if os.path.isdir(src):
            shutil.copytree(
                src,
                os.path.join(PAYLOAD, name),
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )


def build_runtime():
    script = os.path.join(HERE, "build_runtime.py")
    subprocess.run(
        [sys.executable, script, "--python-home", PYTHON_HOME, "--out", RUNTIME],
        check=True,
        cwd=ROOT,
    )


def verify_payload():
    exe = os.path.join(RUNTIME, "python.exe")
    env = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
        env.pop(key, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    imports = (
        "import json, socket, ctypes, urllib.request, base64, struct, queue, "
        "threading, subprocess, random, tkinter, engine, browser, tray, instance, app; "
        "print('IMPORT OK')"
    )
    proc = subprocess.run(
        [exe, "-c", imports],
        cwd=PAYLOAD,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )
    print(proc.stdout.strip())
    if proc.returncode != 0:
        print(proc.stderr.strip(), file=sys.stderr)
        raise RuntimeError("载荷导入自检失败")

    proc = subprocess.run(
        [exe, os.path.join(PAYLOAD, "app.py"), "--selftest"],
        cwd=PAYLOAD,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )
    print(proc.stdout.strip())
    if proc.returncode != 0 or "GUI SELFTEST PASSED" not in proc.stdout:
        print(proc.stderr.strip(), file=sys.stderr)
        raise RuntimeError("载荷界面自检失败")


def main():
    os.makedirs(BUILD, exist_ok=True)
    print("清理旧载荷与运行时…")
    safe_rmtree(PAYLOAD)
    safe_rmtree(RUNTIME)
    safe_rmtree(os.path.join(BUILD, "runtime"))  # 旧版布局留下的运行时目录
    print("复制应用文件…")
    copy_app()
    print("构建便携运行时…")
    build_runtime()
    print("验证载荷…")
    verify_payload()

    total = 0
    count = 0
    for root, _, files in os.walk(PAYLOAD):
        for name in files:
            total += os.path.getsize(os.path.join(root, name))
            count += 1
    print("载荷文件数：%d，大小：%.1f MB" % (count, total / 1024.0 / 1024.0))
    print("PAYLOAD BUILD PASSED")


if __name__ == "__main__":
    main()

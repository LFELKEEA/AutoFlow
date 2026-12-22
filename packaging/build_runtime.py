# -*- coding: utf-8 -*-
"""从本机 Python 安装目录提取一个可随应用分发的便携运行时。

产物结构（out 目录）：
    python.exe / pythonw.exe / pythonXY.dll ...
    pythonXY.zip         标准库（已剔除 test、site-packages 等）
    pythonXY._pth        限制搜索路径，避免依赖目标机器环境
    DLLs/                扩展模块与 Tcl/Tk 运行库
    Lib/tkinter/         tkinter 纯 Python 包
    tcl/                 Tcl/Tk 脚本资源（Tk 9 大部分已内置在 DLL）

用法：
    python packaging/build_runtime.py --out build/runtime
"""

import argparse
import os
import shutil
import subprocess
import sys
import sysconfig
import zipfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass


EXCLUDE_LIB_DIRS = {
    "site-packages",
    "test",
    "tests",
    "tkinter",
    "idlelib",
    "ensurepip",
    "venv",
    "turtledemo",
    "pydoc_data",
    "lib2to3",
    "distutils",
    "__pycache__",
}

EXCLUDE_DLL_PATTERNS = (
    "_test",
    "_ctypes_test",
    "_testcapi",
    "_testclinic",
    "_testconsole",
    "_testimportmultiple",
    "_testinternalcapi",
    "_testlimitedcapi",
    "_testmultiphase",
    "_testsinglephase",
    "_testbuffer",
    "_testembed",
    "_testexternalinspection",
    "_testmonitoring",
    "_testsupport",
    "_tkinter_test",
    "_wmi",
    "_remote_debugging",
)


def is_test_dll(name):
    lower = name.lower()
    for token in EXCLUDE_DLL_PATTERNS:
        if token in lower:
            return True
    return False


def copy_runtime_files(python_home, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    copied = []

    exe_names = ["python.exe", "pythonw.exe"]
    dll_names = []
    for name in os.listdir(python_home):
        lower = name.lower()
        if lower.endswith(".dll") and (
            lower.startswith("python")
            or lower.startswith("vcruntime")
            or lower.startswith("ucrtbase")
        ):
            dll_names.append(name)

    for name in exe_names + dll_names:
        src = os.path.join(python_home, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(out_dir, name))
            copied.append(name)

    # 扩展模块目录：剔除测试模块，其余全部保留，保证标准库完整可用
    src_dlls = os.path.join(python_home, "DLLs")
    dst_dlls = os.path.join(out_dir, "DLLs")
    os.makedirs(dst_dlls, exist_ok=True)
    if os.path.isdir(src_dlls):
        for name in os.listdir(src_dlls):
            src = os.path.join(src_dlls, name)
            if not os.path.isfile(src):
                continue
            lower = name.lower()
            if lower.endswith(".pyd") and is_test_dll(name):
                continue
            if lower.endswith((".lib", ".exp", ".pdb")):
                continue
            shutil.copy2(src, os.path.join(dst_dlls, name))

    return copied


def build_stdlib_zip(python_home, out_dir):
    lib_dir = os.path.join(python_home, "Lib")
    tag = "python%d%d" % (sys.version_info.major, sys.version_info.minor)
    zip_path = os.path.join(out_dir, tag + ".zip")
    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for root, dirs, files in os.walk(lib_dir):
            rel_root = os.path.relpath(root, lib_dir)
            if rel_root == ".":
                rel_root = ""
            top = rel_root.split(os.sep)[0] if rel_root else ""
            if top in EXCLUDE_LIB_DIRS:
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in files:
                if name.endswith((".pyc", ".pyo")):
                    continue
                src = os.path.join(root, name)
                arc = os.path.join(rel_root, name).replace(os.sep, "/") if rel_root else name
                zf.write(src, arc)
                count += 1
    return zip_path, count


def copy_tkinter(python_home, out_dir):
    src = os.path.join(python_home, "Lib", "tkinter")
    dst = os.path.join(out_dir, "Lib", "tkinter")
    if not os.path.isdir(src):
        raise RuntimeError("未找到 tkinter 包：%s" % src)
    shutil.copytree(
        src,
        dst,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "test"),
    )


def copy_tcl(python_home, out_dir):
    src = os.path.join(python_home, "tcl")
    if not os.path.isdir(src):
        return 0
    dst = os.path.join(out_dir, "tcl")
    total = 0
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        parts = [] if rel == "." else rel.split(os.sep)
        # 开发用的头文件、静态库、压缩包和演示脚本不需要随应用分发
        if parts and (parts[0] in {"nmake", "demos"} or "demos" in parts):
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            if name.lower().endswith((".lib", ".exp", ".pdb", ".zip", ".sh")):
                continue
            src_file = os.path.join(root, name)
            dst_file = os.path.join(dst, rel, name)
            os.makedirs(os.path.dirname(dst_file), exist_ok=True)
            shutil.copy2(src_file, dst_file)
            total += 1
    return total


def write_pth(out_dir):
    tag = "python%d%d" % (sys.version_info.major, sys.version_info.minor)
    pth = os.path.join(out_dir, tag + "._pth")
    with open(pth, "w", encoding="ascii", newline="\r\n") as f:
        f.write(tag + ".zip\n")
        f.write(".\n")
        f.write("DLLs\n")
        f.write("Lib\n")
        f.write("..\\\n")
    return pth


def verify(out_dir):
    tag = "python%d%d" % (sys.version_info.major, sys.version_info.minor)
    exe = os.path.join(out_dir, "python.exe")
    code = (
        "import sys, json, socket, ctypes, urllib.request, base64, struct, queue, "
        "threading, subprocess, random, tkinter; "
        "r=tkinter.Tk(); r.withdraw(); r.destroy(); "
        "print('RUNTIME OK', sys.version.split()[0]); "
        "print('PATH', sys.path[0]); "
        "print('TCL', tkinter.TclVersion, 'TK', tkinter.TkVersion)"
    )
    env = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
        env.pop(key, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [exe, "-c", code],
        cwd=os.path.dirname(os.path.abspath(out_dir)) or ".",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=60,
    )
    print(proc.stdout.strip())
    if proc.returncode != 0:
        print(proc.stderr.strip(), file=sys.stderr)
        raise RuntimeError("便携运行时自检失败（exit=%s）" % proc.returncode)
    if "RUNTIME OK" not in proc.stdout:
        raise RuntimeError("便携运行时未输出预期结果")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--python-home", default=sys.base_prefix)
    parser.add_argument("--out", default=os.path.join("build", "runtime"))
    args = parser.parse_args()

    python_home = os.path.abspath(args.python_home)
    out_dir = os.path.abspath(args.out)
    if not os.path.isfile(os.path.join(python_home, "python.exe")):
        raise SystemExit("不是有效的 Python 安装目录：%s" % python_home)

    print("源 Python：", python_home)
    print("输出目录：", out_dir)
    copied = copy_runtime_files(python_home, out_dir)
    zip_path, count = build_stdlib_zip(python_home, out_dir)
    copy_tkinter(python_home, out_dir)
    tcl_count = copy_tcl(python_home, out_dir)
    pth = write_pth(out_dir)

    print("运行时文件：", ", ".join(sorted(copied)))
    print("标准库：%s（%d 个文件）" % (os.path.basename(zip_path), count))
    print("Tcl 资源：%d 个文件" % tcl_count)
    print("路径配置：", os.path.basename(pth))
    verify(out_dir)
    total = 0
    for root, _, files in os.walk(out_dir):
        for name in files:
            total += os.path.getsize(os.path.join(root, name))
    print("运行时大小：%.1f MB" % (total / 1024.0 / 1024.0))
    print("RUNTIME BUILD PASSED")


if __name__ == "__main__":
    main()

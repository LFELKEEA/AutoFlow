# -*- coding: utf-8 -*-
"""一键构建 Windows 安装包：组装载荷 + 调用 Inno Setup 编译器。

用法：
    python packaging/build_installer.py

Inno Setup 的 ISCC.exe 查找顺序：
    1. 环境变量 INNO_SETUP_ISCC
    2. D:\\developer\\InnoSetup7\\ISCC.exe
    3. D:\\developer\\InnoSetup6\\app\\ISCC.exe
    4. C:\\Program Files (x86)\\Inno Setup 7\\ISCC.exe
    5. C:\\Program Files\\Inno Setup 7\\ISCC.exe
    6. C:\\Program Files (x86)\\Inno Setup 6\\ISCC.exe
    7. C:\\Program Files\\Inno Setup 6\\ISCC.exe
    8. C:\\InnoSetup7\\ISCC.exe（CI 安装位置）
"""

import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ISS = os.path.join(HERE, "AutoFlow.iss")

CANDIDATES = [
    os.environ.get("INNO_SETUP_ISCC", ""),
    r"D:\developer\InnoSetup7\ISCC.exe",
    r"D:\developer\InnoSetup6\app\ISCC.exe",
    r"C:\Program Files (x86)\Inno Setup 7\ISCC.exe",
    r"C:\Program Files\Inno Setup 7\ISCC.exe",
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
    r"C:\InnoSetup7\ISCC.exe",
]


def find_iscc():
    for path in CANDIDATES:
        if path and os.path.isfile(path):
            return path
    raise SystemExit("未找到 ISCC.exe，请安装 Inno Setup 6 或设置 INNO_SETUP_ISCC")


def main():
    iscc = find_iscc()
    subprocess.run([sys.executable, os.path.join(HERE, "build_package.py")], check=True, cwd=ROOT)
    print("编译安装包…")
    subprocess.run([iscc, ISS], check=True, cwd=ROOT)
    print("构建完成，安装包位于 dist 目录。")


if __name__ == "__main__":
    main()

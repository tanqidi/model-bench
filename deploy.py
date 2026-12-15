# -*- coding: utf-8 -*-
"""把 dist\\NvidiaBench.exe 部署到源码目录（由 build.bat 调用）。

单独用 Python 做这一步，是因为 bat/cmd 在中文 Windows 上的代码页问题：
bat 里写中文文件名会被 cmd 按 OEM 代码页误解，生成乱码文件名。
Python 内部统一用 UTF-8，不会出问题。
"""
import os
import shutil
import subprocess
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(BASE_DIR, "dist", "model-bench.exe")
# 部署到源码目录本身（不是桌面）
DST = os.path.join(BASE_DIR, "model-bench.exe")


def kill_running():
    """关掉正在运行的旧版本，否则文件被占用复制不进去"""
    for image in ("model-bench.exe", "NvidiaBench.exe",
                  "\u6a21\u578b\u6d4b\u901f\u5de5\u5177.exe",
                  "model_bench.py"):
        try:
            subprocess.run(["taskkill", "/F", "/IM", image],
                           capture_output=True)
        except Exception:
            pass
    time.sleep(1.0)


def main():
    if not os.path.exists(SRC):
        print("  [ERROR] Build output not found: %s" % SRC)
        return 1
    kill_running()

    for attempt in range(8):
        try:
            if os.path.exists(DST):
                os.remove(DST)
            shutil.copyfile(SRC, DST)
            size = os.path.getsize(DST)
            print("  Deployed: %s" % DST)
            print("  Size: %d bytes" % size)
            # 翻译表放在「文档\model-bench」（和 config.json 同一个文件夹），
            # 不放 EXE 旁边 —— 一切以文档目录为准。这里只负责确保文档目录
            # 里有最新的翻译表，方便用户直接编辑。
            try:
                # 优先用 model_bench 的文档目录逻辑（支持 OneDrive 重定向）
                try:
                    import model_bench as _mb
                    doc_dir = os.path.join(_mb._documents_dir(), "model-bench")
                except Exception:
                    doc_dir = os.path.join(
                        os.environ.get("USERPROFILE", os.path.expanduser("~")),
                        "Documents", "model-bench")
                os.makedirs(doc_dir, exist_ok=True)
                for name in ("i18n_en.json", "i18n_zh.json"):
                    src_json = os.path.join(BASE_DIR, name)
                    if os.path.exists(src_json):
                        shutil.copyfile(src_json, os.path.join(doc_dir, name))
            except Exception:
                pass
            return 0
        except PermissionError:
            print("  Retry %d/8 ..." % (attempt + 1))
            time.sleep(1.5)
        except Exception as e:
            print("  [ERROR] %s" % e)
            return 1
    print("  [ERROR] Could not overwrite the EXE.")
    print("  Close the running program and try again.")
    return 1


if __name__ == "__main__":
    sys.exit(main())


# -*- coding: utf-8 -*-
"""验证顶部布局：地址框不再过长，窗口拉宽时不跟着膨胀"""
import os, sys, tempfile, shutil
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb

def main():

    _tmp = tempfile.mkdtemp(prefix="nvidia_bench_ui_")
    nb.CONFIG_DIR = _tmp; nb.CONFIG_FILE = os.path.join(_tmp, "config.json")

    fails=[]
    def check(n,c,e=""):
        print(("  PASS  " if c else "  FAIL  ")+n+("  "+str(e) if e else ""))
        if not c: fails.append(n)

    app = nb.BenchApp()
    app.update()

    # 找地址框和 Key 框
    check("有 e_base 属性", hasattr(app, "e_base"))
    check("有 e_key 属性", hasattr(app, "e_key"))
    w_base = app.e_base.winfo_width()
    w_key = app.e_key.winfo_width()
    print("初始宽度: 地址=%d  Key=%d" % (w_base, w_key))
    check("地址框宽度适中(180~320px)", 180 <= w_base <= 320, w_base)
    check("地址框比 Key 框窄", w_base < w_key, (w_base, w_key))

    print()
    print("=== 窗口拉宽后 ===")
    for width in (1600, 1900):
        app.geometry("%dx820" % width)
        app.update()
        nb2 = app.e_base.winfo_width()
        nk2 = app.e_key.winfo_width()
        print("  窗口%d: 地址=%d  Key=%d" % (width, nb2, nk2))
        check("窗口%d 地址框不膨胀(<330)" % width, nb2 < 330, nb2)
        check("窗口%d Key框吃掉剩余空间" % width, nk2 > nb2, (nb2, nk2))

    print()
    print("=== 两行控件都在容器内不溢出 ===")
    top = None
    for w in app.winfo_children():
        if isinstance(w, nb.ttk.LabelFrame):
            top = w; break
    frames = [ch for ch in top.winfo_children() if isinstance(ch, nb.ttk.Frame)]
    check("顶部有 2 个分组行", len(frames) == 2, len(frames))
    for fr in frames:
        kids = fr.winfo_children()
        if not kids: continue
        last_x = max(k.winfo_x() + k.winfo_width() for k in kids)
        check("行(%d控件)未溢出" % len(kids), last_x <= fr.winfo_width() + 5,
              (last_x, fr.winfo_width()))

    app.geometry("1360x820"); app.update()
    try:
        app.destroy()
    except Exception:
        pass; shutil.rmtree(_tmp, ignore_errors=True)
    print()
    if fails: print("FAILED:", fails); sys.exit(1)
    print("TOP LAYOUT TESTS PASSED")



if __name__ == "__main__":
    main()

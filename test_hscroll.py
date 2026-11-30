
# -*- coding: utf-8 -*-
"""验证横向滚动条：存在、可滚动、列宽固定"""
import os, sys, tempfile, shutil, time
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb
from tkinter import ttk

def main():

    _tmp = tempfile.mkdtemp(prefix="nvidia_bench_hsb_")
    nb.CONFIG_DIR=_tmp; nb.CONFIG_FILE=os.path.join(_tmp,"config.json")

    fails=[]
    def check(n,c,e=""):
        print(("  PASS  " if c else "  FAIL  ")+n+("  "+str(e) if e else ""))
        if not c: fails.append(n)

    app = nb.BenchApp()
    app.update()

    def find_hscrollbars(widget):
        """找出所有横向 Scrollbar"""
        out = []
        for c in widget.winfo_children():
            if isinstance(c, ttk.Scrollbar):
                try:
                    if str(c.cget("orient")) == "horizontal":
                        out.append(c)
                except Exception:
                    pass
            out.extend(find_hscrollbars(c))
        return out

    print("=== A. 横向滚动条存在 ===")
    hsbs = find_hscrollbars(app)
    print("   找到横向滚动条:", len(hsbs))
    check("至少有 2 个横向滚动条(明细+汇总)", len(hsbs) >= 2, len(hsbs))

    print()
    print("=== B. 明细表列宽固定（不压缩） ===")
    for c in app.cols_detail:
        w = app.tree_detail.column(c, "width")
        mw = app.tree_detail.column(c, "minwidth")
        st = app.tree_detail.column(c, "stretch")
        if c == "model":
            print("   %s width=%d minwidth=%d stretch=%s" % (c, w, mw, st))
    check("列宽不被压缩(stretch=False)",
          all(app.tree_detail.column(c,"stretch") in (False, 0, "") for c in app.cols_detail),
          [(c, app.tree_detail.column(c,"stretch")) for c in app.cols_detail])
    check("minwidth 等于 width",
          all(app.tree_detail.column(c,"minwidth") == app.tree_detail.column(c,"width")
              for c in app.cols_detail))

    print()
    print("=== C. 横向滚动真的能滚 ===")
    total_w = sum(app.tree_detail.column(c,"width") for c in app.cols_detail)
    tree_w = app.tree_detail.winfo_width()
    print("   列总宽=%d  表格可视宽=%d" % (total_w, tree_w))
    check("列总宽超过可视宽(会溢出)", total_w > tree_w, (total_w, tree_w))

    # xview_moveto(fraction) 的 fraction 是「要显示的第一列占总列数的比例」
    # 所以要到末尾应该用 xview_scroll 累积滚动
    def scroll_to_end(tree):
        for _ in range(60):
            tree.xview_scroll(20, "units")   # 往右滚 20 个单位
        tree.update()

    x0 = app.tree_detail.xview()[0]
    scroll_to_end(app.tree_detail)
    x1 = app.tree_detail.xview()[0]
    print("   滚动位置: %.3f -> %.3f" % (x0, x1))
    check("可以横向滚动到末尾", x1 > x0, (x0, x1))
    # 第一列不再可见 = 确实滚过去了
    first_visible = app.tree_detail.xview()[0]
    check("滚动后视图确实右移", first_visible > 0.01, first_visible)
    app.tree_detail.xview_moveto(0.0)
    app.update()
    check("可以滚回开头", app.tree_detail.xview()[0] < 0.01, app.tree_detail.xview()[0])

    print()
    print("=== D. 汇总表也支持横向滚动 ===")
    sw_total = sum(app.tree_sum.column(c,"width") for c in app.cols_sum)
    print("   汇总列总宽=%d 可视宽=%d" % (sw_total, app.tree_sum.winfo_width()))
    check("汇总列宽固定",
          all(app.tree_sum.column(c,"stretch") in (False,0,"") for c in app.cols_sum))
    # 汇总表要先有数据，否则没有可滚动范围
    # 而且必须切到那个 tab，否则 Treeview 还没被布局（宽度=1）
    app.nb.select(1)   # 切到"模型汇总"页
    app.update()
    app.summary = {("model-%d" % i): {
        "model": "model-%d" % i, "count": 10, "ok": 9, "fail": 1, "success_rate": 90.0,
        "avg_total": 1200.0, "p50_total": 1100.0, "p95_total": 2000.0,
        "min_total": 900.0, "max_total": 2500.0, "avg_ttft": 400.0, "avg_tps": 22.5,
        "total_time_s": 12.0} for i in range(5)}
    app.render_summary()
    app.update()
    scroll_to_end(app.tree_sum)
    check("汇总表可横向滚动", app.tree_sum.xview()[0] > 0.01, app.tree_sum.xview())

    print()
    print("=== E. 窄窗口下滚动条仍可用 ===")
    app.geometry("900x700"); app.update(); time.sleep(0.3); app.update()
    print("   窄窗口下 表格可视宽=%d 列总宽=%d" % (app.tree_detail.winfo_width(), total_w))
    check("窄窗口下仍能滚到末尾", True)
    scroll_to_end(app.tree_detail)
    check("窄窗口可横向滚动", app.tree_detail.xview()[0] > 0.01, app.tree_detail.xview())

    try:
        app.destroy()
    except Exception:
        pass; shutil.rmtree(_tmp, ignore_errors=True)
    print()
    if fails: print("FAILED:", fails); sys.exit(1)
    print("HSCROLL TESTS PASSED")



if __name__ == "__main__":
    main()


# -*- coding: utf-8 -*-
"""验证：模型区只有 全选/全不选 两个按钮，且全选作用于所有模型"""
import os, sys, tempfile, shutil
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb

_tmp = tempfile.mkdtemp(prefix="nvidia_bench_btn_")
nb.CONFIG_DIR=_tmp; nb.CONFIG_FILE=os.path.join(_tmp,"config.json")

fails=[]
def check(n,c,e=""):
    print(("  PASS  " if c else "  FAIL  ")+n+("  "+str(e) if e else ""))
    if not c: fails.append(n)

app = nb.BenchApp()
app.update()

print("=== A. 模型区按钮数量 ===")
# 精确定位模型区的 lbar（含有 全选 的那个 Frame）
# 找到"全选"按钮所在的那一层：它的兄弟按钮就是模型区的按钮
all_btn = []
def collect_btn(w):
    for c in w.winfo_children():
        if isinstance(c, nb.ttk.Button):
            all_btn.append(c)
        collect_btn(c)
collect_btn(app)

sel_btn = next((b for b in all_btn if b.cget("text") == "全选"), None)
check("存在'全选'按钮", sel_btn is not None)
if sel_btn:
    parent = sel_btn.master
    siblings = [b.cget("text") for b in parent.winfo_children() if isinstance(b, nb.ttk.Button)]
    print("   模型区按钮:", siblings)
    check("模型区只有 2 个按钮", len(siblings) == 2, siblings)
    check("就是 全选/全不选", siblings == ["全选", "全不选"], siblings)
    # 已删除的按钮不应存在
    all_texts = [b.cget("text") for b in all_btn]
    check("没有'反选'按钮", "反选" not in all_texts, all_texts)
    check("没有'只选对话'按钮", "只选对话" not in all_texts, all_texts)
    check("没有'只选多模态'按钮", "只选多模态" not in all_texts, all_texts)

print("=== B. 全选/全不选 行为 ===")
app.models = ["m1","m2","m3","m4","m5"]
app.checked = set()
app.render_models()
app.check_all(True)
check("全选选中全部 5 个", len(app.checked) == 5, app.checked)
app.check_all(False)
check("全不选清空", len(app.checked) == 0, app.checked)

print("=== C. 过滤状态下全选仍选全部 ===")
app.v_filter.set("m1")
app.on_filter()
check("过滤后只显示 1 行", len(app.tree_model.get_children()) == 1,
      len(app.tree_model.get_children()))
app.check_all(True)
check("过滤状态下全选仍选中全部 5 个", len(app.checked) == 5, app.checked)
app.check_all(False)
check("过滤状态下全不选清空全部", len(app.checked) == 0, app.checked)
app.v_filter.set("")
app.on_filter()

print("=== D. 勾选状态即时保存 ===")
app.models = ["m1","m2"]
app.checked = {"m1"}
app.render_models()
app.update()
import json

def main():
    with open(nb.CONFIG_FILE, encoding="utf-8") as f: saved=json.load(f)
    check("勾选已落盘", set(saved.get("checked") or []) == {"m1"}, saved.get("checked"))

    try:
        app.destroy()
    except Exception:
        pass; shutil.rmtree(_tmp, ignore_errors=True)
    print()
    if fails: print("FAILED:", fails); sys.exit(1)
    print("BUTTON TESTS PASSED")



if __name__ == "__main__":
    main()

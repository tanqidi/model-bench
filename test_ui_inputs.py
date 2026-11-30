
# -*- coding: utf-8 -*-
"""验证：两个输入框宽度正常、可编辑、改值实时生效"""
import os, sys, tempfile, shutil
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb

def main():

    _tmp = tempfile.mkdtemp(prefix="nvidia_bench_ui_")
    nb.CONFIG_DIR = _tmp; nb.CONFIG_FILE = os.path.join(_tmp, "config.json")

    app = nb.BenchApp()
    app.update()

    fails = []
    def check(n, c, e=""):
        print(("  PASS  " if c else "  FAIL  ") + n + ("  " + str(e) if e else ""))
        if not c: fails.append(n)

    # 找到 bot LabelFrame 里 row0 col1/col3 的 Entry
    entries = []
    def walk(w):
        for c in w.winfo_children():
            if isinstance(c, nb.ttk.Entry): entries.append(c)
            elif isinstance(c, nb.ttk.Spinbox): entries.append(c)
            walk(c)
    walk(app)

    users_e = per_e = None
    for w in app.winfo_children():
        if isinstance(w, nb.ttk.LabelFrame):
            for c in w.winfo_children():
                if isinstance(c, (nb.ttk.Entry, nb.ttk.Spinbox)):
                    gi = c.grid_info()
                    if gi.get("row") == 0 and gi.get("column") == 1 and c.winfo_x() < 400:
                        users_e = c
                    if gi.get("row") == 0 and gi.get("column") == 3:
                        per_e = c

    check("找到用户数输入框", users_e is not None)
    check("找到每用户对话数输入框", per_e is not None)
    if users_e and per_e:
        wu, wp = users_e.winfo_width(), per_e.winfo_width()
        print("   用户数框宽=%d  每用户对话数框宽=%d" % (wu, wp))
        check("用户数框宽度正常(>=50px)", wu >= 50, wu)
        check("每用户对话数框宽度正常(>=50px)", wp >= 50, wp)
        check("两个框宽度接近(视觉一致)", abs(wu-wp) < 20, (wu,wp))
        check("输入框可见", users_e.winfo_ismapped() and per_e.winfo_ismapped())

        # 模拟真实键入
        users_e.focus_set(); users_e.delete(0,"end"); users_e.insert(0,"123")
        per_e.focus_set(); per_e.delete(0,"end"); per_e.insert(0,"7")
        app.update()
        check("用户数可编辑", app.v_users.get() == "123", app.v_users.get())
        check("每用户对话数可编辑", app.v_per_user.get() == "7", app.v_per_user.get())

    app.models = ["m1","m2"]; app.checked = {"m1","m2"}; app.render_models(); app.update()
    users, per_user, n_models, per_model, total = app.planned_requests()
    check("请求数按输入计算", (users,per_user,per_model,total)==(123,7,861,1722), (users,per_user,per_model,total))
    check("标签实时更新", "1722" in app.lbl_calc.cget("text"), app.lbl_calc.cget("text"))

    # 改回小值确认可变
    users_e.delete(0,"end"); users_e.insert(0,"10")
    app.update()
    check("改成 10 后重算", app.planned_requests()[4] == 140, app.planned_requests())

    try:
        app.destroy()
    except Exception:
        pass; shutil.rmtree(_tmp, ignore_errors=True)
    print()
    if fails: print("FAILED:", fails); sys.exit(1)
    print("UI INPUT TESTS PASSED")



if __name__ == "__main__":
    main()

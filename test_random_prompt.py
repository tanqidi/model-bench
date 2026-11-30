
# -*- coding: utf-8 -*-
"""回归测试：随机提示词 / 随机后缀 / 随机温度 / 布局紧凑"""
import os, sys, time, tempfile, shutil, random
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb
from mock_server import serve

def main():

    _tmp = tempfile.mkdtemp(prefix="nvidia_bench_rnd_")
    nb.CONFIG_DIR = _tmp; nb.CONFIG_FILE = os.path.join(_tmp, "config.json")
    srv = serve(18991); time.sleep(0.5)

    fails=[]
    def check(n,c,e=""):
        print(("  PASS  " if c else "  FAIL  ")+n+("  "+str(e) if e else ""))
        if not c: fails.append(n)

    def pump(app, seconds, stop_when=None):
        t0=time.time()
        while time.time()-t0<seconds:
            app.update()
            if stop_when and stop_when(): return True
            time.sleep(0.01)
        return False

    print("=== A. pick_prompt 逻辑 ===")
    lib = ["问题A", "问题B", "问题C"]
    r = random.Random(1)
    picks = [nb.pick_prompt(lib, "固定", False, False, r) for _ in range(20)]
    check("固定模式始终相同", set(picks) == {"固定"}, set(picks))
    picks = [nb.pick_prompt(lib, "固定", True, False, r) for _ in range(50)]
    check("随机模式有多样性", len(set(picks)) >= 2, set(picks))
    check("随机结果都来自库", set(picks) <= set(lib), set(picks) - set(lib))
    picks = [nb.pick_prompt([], "固定", True, False, r) for _ in range(5)]
    check("空库回退到基础提示词", set(picks) == {"固定"}, set(picks))
    picks = [nb.pick_prompt(lib, "固定", True, True, r) for _ in range(30)]
    check("后缀模式有差异", len(set(picks)) >= 2, len(set(picks)))
    check("后缀仍以库内容开头", all(any(p.startswith(x) for x in lib) for p in picks))
    check("后缀数量合理", len(nb.SUFFIXES) >= 5, len(nb.SUFFIXES))
    check("默认库 >= 15 条", len(nb.DEFAULT_PROMPTS) >= 15, len(nb.DEFAULT_PROMPTS))
    check("默认库无重复", len(set(nb.DEFAULT_PROMPTS)) == len(nb.DEFAULT_PROMPTS))

    print("=== C. GUI 随机模式 ===")
    app = nb.BenchApp()
    app.v_base.set("http://127.0.0.1:18991"); app.v_auto_v1.set(True); app.v_key.set("sk-test")
    app.models = nb.fetch_models("http://127.0.0.1:18991/v1", "sk-test")
    app.checked = {app.models[0]}; app.render_models()
    app.v_users.set("3"); app.v_per_user.set("4")
    app.v_timeout.set("30"); app.v_maxtok.set("16"); app.v_stream.set(True)
    app.v_random_prompt.set(True)
    app.v_add_suffix.set(True)
    app.update()

    check("提示词库计数正确", "(%d 条)" % len(nb.DEFAULT_PROMPTS) in app.lbl_lib_count.cget("text"),
          app.lbl_lib_count.cget("text"))

    app.on_start()
    ok = pump(app, 40, stop_when=lambda: not app.running and len(app.records) >= 12)
    check("跑完 12 条", ok and len(app.records) == 12, len(app.records))
    used = [r.get("prompt_used","") for r in app.records]
    check("每条都记录了实际提示词", all(used), used[:2])
    check("提示词有多种", len(set(used)) >= 2, len(set(used)))
    check("提示词来自默认库", all(any(u.startswith(x) for x in nb.DEFAULT_PROMPTS) for u in used))
    vals = [app.tree_detail.set(i, "prompt") for i in app.tree_detail.get_children()]
    check("明细表显示提示词列", len(vals) == 12 and all(vals), vals[:2])

    print("=== D. 固定模式（随机关闭）===")
    app2 = nb.BenchApp()
    app2.v_base.set("http://127.0.0.1:18991"); app2.v_auto_v1.set(True); app2.v_key.set("sk-test")
    app2.models = app.models; app2.checked = {app.models[0]}; app2.render_models()
    app2.v_users.set("2"); app2.v_per_user.set("3")
    app2.v_timeout.set("30"); app2.v_maxtok.set("16")
    app2.v_random_prompt.set(False); app2.v_add_suffix.set(False)
    app2.v_prompt.set("固定问题ABC")
    app2.update()
    app2.on_start()
    ok2 = pump(app2, 30, stop_when=lambda: not app2.running and len(app2.records) >= 6)
    check("固定模式跑完", ok2 and len(app2.records) == 6, len(app2.records))
    used2 = set(r.get("prompt_used") for r in app2.records)
    check("固定模式提示词一致", used2 == {"固定问题ABC"}, used2)

    print("=== E. 配置持久化 ===")
    app2.v_random_prompt.set(True); app2.v_add_suffix.set(True)
    app2.txt_prompts.delete("1.0","end"); app2.txt_prompts.insert("1.0","我的问题1\n我的问题2")
    app2.update()
    app2.save_config()
    app3 = nb.BenchApp(); app3.update()
    check("随机模式已保存", app3.v_random_prompt.get() is True)
    check("随机后缀已保存", app3.v_add_suffix.get() is True)
    check("提示词库已保存", app3.read_prompt_lib() == ["我的问题1","我的问题2"], app3.read_prompt_lib())
    check("库计数已更新", "(2 条)" in app3.lbl_lib_count.cget("text"), app3.lbl_lib_count.cget("text"))

    print("=== F. 布局：顶部路径行紧凑左对齐 ===")
    top = None
    for w in app3.winfo_children():
        if isinstance(w, nb.ttk.LabelFrame):
            top = w; break
    row1 = None
    for ch in top.winfo_children():
        if isinstance(ch, nb.ttk.Frame) and len(ch.winfo_children()) == 5:
            row1 = ch; break
    check("找到路径行容器", row1 is not None)
    if row1:
        kids = row1.winfo_children()
        check("路径行 5 个控件", len(kids) == 5, len(kids))
        # 关键：整行宽度不应被上方宽控件(地址框/API Key)撑开
        total_w = row1.winfo_width()
        last_x = max(k.winfo_x() + k.winfo_width() for k in kids)
        check("整行紧凑(末尾控件未超出容器)", last_x <= total_w + 5, (last_x, total_w))
        check("整行左对齐(起点贴近左边)", min(k.winfo_x() for k in kids) < 30,
              min(k.winfo_x() for k in kids))
        # 控件之间不应有大片空白（Entry 自身宽度不算空白）
        labels = [k for k in kids if isinstance(k, nb.ttk.Label)]
        entries = [k for k in kids if isinstance(k, nb.ttk.Entry)]
        btns = [k for k in kids if isinstance(k, nb.ttk.Button)]
        check("含 2 标签 2 输入框 1 按钮", len(labels)==2 and len(entries)==2 and len(btns)==1,
              (len(labels),len(entries),len(btns)))
        # 标签和它后面的输入框距离应很小
        for lab in labels:
            nxt = min((e for e in entries if e.winfo_x() >= lab.winfo_x()),
                      key=lambda e: e.winfo_x(), default=None)
            if nxt:
                gap = nxt.winfo_x() - (lab.winfo_x() + lab.winfo_width())
                check("标签与输入框紧邻: %s" % lab.cget("text"), gap < 12, gap)

    print("=== G. 底部参数行也紧凑 ===")
    bot = None
    for w in app3.winfo_children():
        if isinstance(w, nb.ttk.LabelFrame) and w is not top:
            bot = w; break
    frames = [ch for ch in bot.winfo_children() if isinstance(ch, nb.ttk.Frame)]
    check("底部有分组容器", len(frames) >= 2, len(frames))
    for fr in frames:
        if fr.winfo_manager():
            kids = fr.winfo_children()
            if kids:
                last_x = max(k.winfo_x()+k.winfo_width() for k in kids)
                check("分组 %d 控件未溢出" % len(kids), last_x <= fr.winfo_width()+5,
                      (last_x, fr.winfo_width()))

    try:
        app.destroy()
    except Exception:
        pass; app2.destroy(); app3.destroy()
    srv.shutdown(); shutil.rmtree(_tmp, ignore_errors=True)
    print()
    if fails: print("FAILED:", fails); sys.exit(1)
    print("RANDOM PROMPT TESTS PASSED")



if __name__ == "__main__":
    main()

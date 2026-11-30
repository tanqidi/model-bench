
# -*- coding: utf-8 -*-
"""验证：思考强度 + 窗口尺寸/位置/分栏持久化"""
import os, sys, time, json, tempfile, shutil
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb
from mock_server import serve

def main():

    _tmp = tempfile.mkdtemp(prefix="nvidia_bench_win_")
    nb.CONFIG_DIR = _tmp; nb.CONFIG_FILE = os.path.join(_tmp, "config.json")
    srv = serve(19001); time.sleep(0.5)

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

    print("=== A. reasoning_effort 参数 ===")
    r0 = nb.chat_once("http://127.0.0.1:19001/v1", "sk-test", "nvidia/llama-3.1-nemotron-70b-instruct",
                      "x", timeout=30, use_stream=True)
    check("不传 effort 正常", r0["ok"], r0.get("error"))
    for eff in ("minimal", "low", "medium", "high", "max"):
        r = nb.chat_once("http://127.0.0.1:19001/v1", "sk-test", "nvidia/llama-3.1-nemotron-70b-instruct",
                         "x", timeout=30, use_stream=True, reasoning_effort=eff)
        check("effort=%s 正常" % eff, r["ok"], r.get("error"))

    print("=== B. GUI 思考强度 ===")
    app = nb.BenchApp()
    app.v_base.set("http://127.0.0.1:19001"); app.v_auto_v1.set(True); app.v_key.set("sk-test")
    app.models = nb.fetch_models("http://127.0.0.1:19001/v1", "sk-test")
    app.checked = {app.models[0]}; app.render_models()
    app.update()
    vals = list(app.cb_effort.cget("values"))
    check("下拉框有 6 个选项", vals == ["默认","minimal","low","medium","high","max"], vals)
    check("默认为'默认'", app.v_effort.get() == "默认", app.v_effort.get())

    app.v_users.set("2"); app.v_per_user.set("1")
    app.v_timeout.set("30"); app.v_maxtok.set("16"); app.v_stream.set(True)
    app.v_effort.set("high")
    app.update()
    app.on_start()
    ok = pump(app, 30, stop_when=lambda: not app.running and len(app.records) >= 2)
    check("跑完 2 条", ok and len(app.records) == 2, len(app.records))
    check("记录了思考强度", all(r.get("effort_used") == "high" for r in app.records),
          [r.get("effort_used") for r in app.records])
    check("请求仍然成功", all(r["ok"] for r in app.records))

    print("=== C. 思考强度持久化 ===")
    app.save_config()
    with open(nb.CONFIG_FILE, encoding="utf-8") as f: saved=json.load(f)
    check("配置保存了 effort", saved.get("effort") == "high", saved.get("effort"))
    try:
        app.destroy()
    except Exception:
        pass
    app3 = nb.BenchApp(); app3.update()
    check("重启后恢复 effort", app3.v_effort.get() == "high", app3.v_effort.get())
    app3.destroy()

    print("=== D. 窗口尺寸/位置持久化 ===")
    app = nb.BenchApp()
    app.update()
    app.geometry("1500x900+120+80")
    app.update()
    time.sleep(0.3); app.update()
    st = app.get_window_state()
    print("   捕获状态:", st)
    check("捕获到窗口宽", st.get("w", 0) >= 1200, st.get("w"))
    check("捕获到窗口高", st.get("h", 0) >= 700, st.get("h"))
    check("捕获到位置", st.get("x") is not None and st.get("y") is not None, (st.get("x"), st.get("y")))
    check("捕获到分栏位置", "sash" in st, st.get("sash"))

    app.save_window_state()
    with open(nb.CONFIG_FILE, encoding="utf-8") as f: saved=json.load(f)
    check("config.json 里有 window 段", "window" in saved, list(saved.keys())[:6])
    check("window 段含尺寸", saved["window"].get("w") == st.get("w"), saved["window"])

    # 重启恢复
    try:
        app.destroy()
    except Exception:
        pass
    app2 = nb.BenchApp()
    app2.update()
    time.sleep(0.4); app2.update()
    st2 = app2.get_window_state()
    print("   恢复后状态:", st2)
    check("重启后尺寸恢复", abs(st2.get("w",0) - st.get("w",0)) <= 5, (st.get("w"), st2.get("w")))
    check("重启后高度恢复", abs(st2.get("h",0) - st.get("h",0)) <= 5, (st.get("h"), st2.get("h")))
    check("重启后位置恢复", abs(st2.get("x",0) - st.get("x",0)) <= 5 and abs(st2.get("y",0) - st.get("y",0)) <= 5,
          (st.get("x"),st.get("y"),st2.get("x"),st2.get("y")))

    print("=== E. 分栏比例持久化 ===")
    app2.update()
    try:
        app2.main_pane.sashpos(0, 420)
        app2.update()
        s_new = app2.main_pane.sashpos(0)
        print("   新分栏位置:", s_new)
        app2.save_window_state()
        app2.destroy()
        app3 = nb.BenchApp()
        for _ in range(40):
            app3.update(); time.sleep(0.05)
        s_restored = app3.main_pane.sashpos(0)
        print("   恢复后分栏位置:", s_restored)
        check("分栏位置已恢复(接近)", abs(s_restored - s_new) < 20, (s_new, s_restored))
        app3.destroy()
    except Exception as e:
        check("分栏持久化", False, e)

    srv.shutdown(); shutil.rmtree(_tmp, ignore_errors=True)
    print()
    if fails: print("FAILED:", fails); sys.exit(1)
    print("EFFORT + WINDOW TESTS PASSED")



if __name__ == "__main__":
    main()

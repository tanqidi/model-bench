
# -*- coding: utf-8 -*-
"""回归测试：验证请求结果实时出现（不是等整个用户会话结束才批量上报）"""
import os, sys, time, tempfile, shutil, threading
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb
from mock_server import serve

def main():

    _tmp = tempfile.mkdtemp(prefix="nvidia_bench_rt_")
    nb.CONFIG_DIR = _tmp
    nb.CONFIG_FILE = os.path.join(_tmp, "config.json")

    srv = serve(18973)
    time.sleep(0.5)

    fails = []
    def check(name, cond, extra=""):
        print(("  PASS  " if cond else "  FAIL  ") + name + ("  " + str(extra) if extra else ""))
        if not cond: fails.append(name)

    def pump(app, seconds, stop_when=None):
        t0 = time.time()
        while time.time() - t0 < seconds:
            app.update()
            if stop_when and stop_when(): return True
            time.sleep(0.01)
        return False

    app = nb.BenchApp()
    app.v_base.set("http://127.0.0.1:18973")
    app.v_auto_v1.set(True)
    app.v_key.set("sk-test")
    app.models = nb.fetch_models("http://127.0.0.1:18973/v1", "sk-test")
    app.checked = {app.models[0]}
    app.render_models()

    # 关键场景：1 个用户 x 20 次对话（串行）
    # 旧实现要等 20 次全跑完才显示；新实现应该第 1 次完成就出现
    app.v_users.set("1")
    app.v_per_user.set("20")
    app.v_timeout.set("30")
    app.v_maxtok.set("16")
    app.v_stream.set(True)
    app.update()

    print("=== 实时性：单用户 20 次串行对话 ===")
    app.on_start()
    t0 = time.time()
    first = pump(app, 15, stop_when=lambda: len(app.tree_detail.get_children()) >= 1)
    t_first = time.time() - t0
    check("第一条记录很快出现", first, "耗时 %.2fs" % t_first)
    check("第一条不是等全部跑完", t_first < 3.0, "%.2fs (20次串行全部完成约需 %.1fs)" % (t_first, 20*0.06))

    # 等全部完成
    ok = pump(app, 40, stop_when=lambda: not app.running and len(app.records) >= 20)
    check("最终 20 条记录", ok and len(app.records) == 20, len(app.records))
    check("明细 20 行", len(app.tree_detail.get_children()) == 20, len(app.tree_detail.get_children()))
    check("进度条到位", int(app.progress.cget("value")) == 20, app.progress.cget("value"))

    print()
    print("=== 实时性：5 用户 x 4 次 ===")
    app2 = nb.BenchApp()
    app2.v_base.set("http://127.0.0.1:18973")
    app2.v_auto_v1.set(True)
    app2.v_key.set("sk-test")
    app2.models = app.models
    app2.checked = {app.models[0]}
    app2.render_models()
    app2.v_users.set("5")
    app2.v_per_user.set("4")
    app2.v_timeout.set("30")
    app2.v_maxtok.set("16")
    app2.update()
    app2.on_start()
    t0 = time.time()
    first2 = pump(app2, 15, stop_when=lambda: len(app2.tree_detail.get_children()) >= 1)
    t_first2 = time.time() - t0
    check("第一条记录很快出现", first2, "耗时 %.2fs" % t_first2)
    ok2 = pump(app2, 40, stop_when=lambda: not app2.running and len(app2.records) >= 20)
    check("最终 20 条记录", ok2 and len(app2.records) == 20, len(app2.records))

    # 增量可见性：跑的过程中应能看到行数增长
    print()
    print("=== 运行中行数应递增 ===")
    app3 = nb.BenchApp()
    app3.v_base.set("http://127.0.0.1:18973")
    app3.v_auto_v1.set(True)
    app3.v_key.set("sk-test")
    app3.models = app.models
    app3.checked = {app.models[0]}
    app3.render_models()
    app3.v_users.set("3")
    app3.v_per_user.set("6")
    app3.v_timeout.set("30")
    app3.v_maxtok.set("16")
    app3.update()
    app3.on_start()
    counts = []
    t0 = time.time()
    while time.time() - t0 < 12 and app3.running:
        app3.update()
        counts.append(len(app3.tree_detail.get_children()))
        time.sleep(0.05)
    uniq = sorted(set(counts))
    check("行数在增长", len(uniq) >= 2, uniq[:8])
    check("最终 18 条", len(app3.records) == 18, len(app3.records))

    try:
        app.destroy()
    except Exception:
        pass; app2.destroy(); app3.destroy()
    srv.shutdown()
    shutil.rmtree(_tmp, ignore_errors=True)
    print()
    if fails:
        print("FAILED:", fails); sys.exit(1)
    print("REALTIME TESTS PASSED")



if __name__ == "__main__":
    main()


# -*- coding: utf-8 -*-
"""验证「停止」能立刻生效：卡死的请求被掐断，不用等超时"""
import os, sys, time, tempfile, shutil
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb
from mock_slow import serve

def main():

    _tmp = tempfile.mkdtemp(prefix="nvidia_bench_stop_")
    nb.CONFIG_DIR = _tmp; nb.CONFIG_FILE = os.path.join(_tmp, "config.json")
    srv = serve(18981); time.sleep(0.5)

    fails = []
    def check(n, c, e=""):
        print(("  PASS  " if c else "  FAIL  ") + n + ("  " + str(e) if e else ""))
        if not c: fails.append(n)

    def pump(app, seconds, stop_when=None):
        t0 = time.time()
        while time.time()-t0 < seconds:
            app.update()
            if stop_when and stop_when(): return True
            time.sleep(0.01)
        return False

    app = nb.BenchApp()
    app.v_base.set("http://127.0.0.1:18981"); app.v_auto_v1.set(True); app.v_key.set("sk-test")
    app.models = ["slow-model","fast-model"]
    app.checked = {"slow-model","fast-model"}
    app.render_models()
    app.v_users.set("5"); app.v_per_user.set("10")
    app.v_timeout.set("60")      # 超时设很长，模拟"卡住"
    app.v_maxtok.set("16"); app.v_stream.set(True)
    app.update()

    app.on_start()
    # 等卡死的请求真正在途
    time.sleep(1.5)
    app.update()
    inflight = nb.ACTIVE_REQUESTS.count()
    print("在途请求数:", inflight)
    check("压测进程已启动", app._proc is not None, app._proc)

    t0 = time.time()
    app.on_stop()
    ok = pump(app, 15, stop_when=lambda: not app.running)
    t_stop = time.time() - t0
    print("停止耗时: %.2f 秒" % t_stop)
    check("停止在 5 秒内完成", ok and t_stop < 5.0, "%.2fs" % t_stop)
    check("按钮已恢复", str(app.btn_start.cget("state")) == "normal")
    check("停止按钮已禁用", str(app.btn_stop.cget("state")) == "disabled")
    check("在途请求已被掐断", nb.ACTIVE_REQUESTS.count() == 0, nb.ACTIVE_REQUESTS.count())

    try:
        app.destroy()
    except Exception:
        pass; srv.shutdown(); shutil.rmtree(_tmp, ignore_errors=True)
    print()
    if fails: print("FAILED:", fails); sys.exit(1)
    print("STOP SPEED TESTS PASSED")



if __name__ == "__main__":
    main()

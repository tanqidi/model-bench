
# -*- coding: utf-8 -*-
import os, sys, time, tempfile, shutil, multiprocessing as mp, threading
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")

def run_tests():
    import nvidia_bench as nb
    from mock_server import serve
    _tmp=tempfile.mkdtemp(prefix="nvidia_bench_hc_")
    nb.CONFIG_DIR=_tmp; nb.CONFIG_FILE=os.path.join(_tmp,"config.json")
    srv=serve(19135); time.sleep(0.5)

    fails=[]
    def check(n,c,e=""):
        print(("  PASS  " if c else "  FAIL  ")+n+("  "+str(e) if e else ""))
        if not c: fails.append(n)

    app=nb.BenchApp()
    app.v_base.set("http://127.0.0.1:19135"); app.v_auto_v1.set(True); app.v_key.set("sk-test")
    app.models=nb.fetch_models("http://127.0.0.1:19135/v1","sk-test")
    app.checked=set(app.models); app.render_models()
    app.v_users.set("100"); app.v_per_user.set("20")
    app.v_timeout.set("60"); app.v_maxtok.set("16")
    app.update()
    print("计划:", app.planned_requests())

    app.on_start()
    t0=time.time(); max_lag=0; lags=[]
    while app.running and time.time()-t0<120:
        a=time.perf_counter(); app.update(); lag=time.perf_counter()-a
        max_lag=max(max_lag,lag); lags.append(lag)
        time.sleep(0.005)
    el=time.time()-t0
    print("用时 %.1fs 记录 %d 条" % (el, len(app.records)))
    print(">>> UI 最大延迟: %.3f 秒 | 超0.5s: %d/%d" % (
        max_lag, sum(1 for x in lags if x>0.5), len(lags)))
    check("10000 条全部收到", len(app.records)==10000, len(app.records))
    check("UI 完全不卡(最大延迟<0.5s)", max_lag<0.5, "%.3fs"%max_lag)
    check("汇总完整", len(app.summary)==5, len(app.summary))
    check("表格行数<=上限", len(app.tree_detail.get_children())<=nb.MAX_DISPLAY_ROWS)
    try: app.destroy()
    except Exception: pass
    srv.shutdown(); shutil.rmtree(_tmp,ignore_errors=True)
    print()
    if fails: print("FAILED:", fails); sys.exit(1)
    print("HIGH CONC PROC MODE OK")

if __name__ == "__main__":
    mp.freeze_support()
    run_tests()

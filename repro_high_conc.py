
# -*- coding: utf-8 -*-
"""复现高并发卡死：100 并发下的 UI 响应性"""
import os, sys, time, tempfile, shutil, threading, gc
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb
from mock_server import serve

_tmp = tempfile.mkdtemp(prefix="nvidia_bench_hi_")
nb.CONFIG_DIR=_tmp; nb.CONFIG_FILE=os.path.join(_tmp,"config.json")
srv = serve(19011); time.sleep(0.5)

app = nb.BenchApp()
app.v_base.set("http://127.0.0.1:19011"); app.v_auto_v1.set(True); app.v_key.set("sk-test")
app.models = nb.fetch_models("http://127.0.0.1:19011/v1", "sk-test")
app.checked = {app.models[0]}; app.render_models()
app.v_users.set("100"); app.v_per_user.set("20")
app.v_timeout.set("60"); app.v_maxtok.set("16"); app.v_stream.set(True)
app.update()
print("计划请求数:", app.planned_requests())

app.on_start()
t0=time.time()
last_report=0
max_lag=0
while app.running and time.time()-t0 < 120:
    a=time.time()
    app.update()
    lag=time.time()-a
    max_lag=max(max_lag, lag)
    if time.time()-last_report > 2:
        last_report=time.time()
        print("  t=%5.1fs 记录=%-6d 表格行=%-6d 队列=%-6d 线程=%-4d 单次update耗时=%.3fs" % (
            time.time()-t0, len(app.records), len(app.tree_detail.get_children()),
            app._q.qsize(), threading.active_count(), lag))
print()
print("结束: 记录=%d 表格行=%d 用时=%.1fs" % (
    len(app.records), len(app.tree_detail.get_children()), time.time()-t0))
print(">>> 单次 app.update() 最大耗时: %.3f 秒  (超过0.5秒算卡死)" % max_lag)
print(">>> 表格行数:", len(app.tree_detail.get_children()))
app.destroy(); srv.shutdown(); shutil.rmtree(_tmp, ignore_errors=True)

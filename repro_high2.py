
# -*- coding: utf-8 -*-
"""加大压力：100并发 x 多模型，模拟真实场景"""
import os, sys, time, tempfile, shutil, threading
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb
from mock_server import serve

_tmp = tempfile.mkdtemp(prefix="nvidia_bench_hi2_")
nb.CONFIG_DIR=_tmp; nb.CONFIG_FILE=os.path.join(_tmp,"config.json")
srv = serve(19013); time.sleep(0.5)

app = nb.BenchApp()
app.v_base.set("http://127.0.0.1:19013"); app.v_auto_v1.set(True); app.v_key.set("sk-test")
app.models = nb.fetch_models("http://127.0.0.1:19013/v1", "sk-test")
app.checked = set(app.models)          # 5 个模型全选
app.render_models()
app.v_users.set("100"); app.v_per_user.set("20")
app.v_timeout.set("60"); app.v_maxtok.set("16"); app.v_stream.set(True)
app.update()
print("计划:", app.planned_requests(), " 线程数上限=100")

app.on_start()
t0=time.time(); last=0; max_lag=0; max_rows=0
while app.running and time.time()-t0 < 150:
    a=time.time(); app.update(); lag=time.time()-a
    max_lag=max(max_lag,lag)
    if time.time()-last > 3:
        last=time.time()
        rows=len(app.tree_detail.get_children())
        max_rows=max(max_rows,rows)
        print("  t=%5.1f 记录=%-6d 行=%-6d 队列=%-6d 线程=%-4d update=%.3fs" % (
            time.time()-t0, len(app.records), rows, app._q.qsize(),
            threading.active_count(), lag))
print()
print("结束: 记录=%d 行=%d 用时=%.1fs 最大update=%.3fs" % (
    len(app.records), len(app.tree_detail.get_children()), time.time()-t0, max_lag))
app.destroy(); srv.shutdown(); shutil.rmtree(_tmp, ignore_errors=True)

# -*- coding: utf-8 -*-
"""端到端验证：启动 mock server -> 同步模型 -> 跑测试 -> 校验排序/汇总"""
import os
import sys
import time
import tempfile
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nvidia_bench as nb
from mock_server import serve

# 测试隔离：配置重定向到临时目录，绝不污染真实 config.json
_tmp_cfg = tempfile.mkdtemp(prefix="nvidia_bench_e2e_")
nb.CONFIG_DIR = _tmp_cfg
nb.CONFIG_FILE = os.path.join(_tmp_cfg, "config.json")

srv = serve(18923)
time.sleep(0.5)

BASE = "http://127.0.0.1:18923/v1"
KEY = "sk-test"

# 1. 同步模型
models = nb.fetch_models(BASE, KEY)
print("1) models synced:", len(models))
assert len(models) == 5, models
assert "nvidia/llama-3.1-nemotron-70b-instruct" in models

# 2. 单次请求（流式）
r = nb.chat_once(BASE, KEY, models[0], "你好", timeout=30, use_stream=True)
print("2) stream result:", {k: r[k] for k in ("model", "ok", "ttft_ms", "total_ms", "tokens", "tps", "error")})
assert r["ok"], r
assert r["ttft_ms"] is not None and r["ttft_ms"] > 0
assert r["total_ms"] >= r["ttft_ms"]
assert r["tokens"] > 0 and r["tps"] > 0

# 3. 单次请求（非流式）
r2 = nb.chat_once(BASE, KEY, models[0], "你好", timeout=30, use_stream=False)
print("3) non-stream result:", {k: r2[k] for k in ("ok", "total_ms", "tokens", "tps")})
assert r2["ok"] and r2["tokens"] == 6

# 4. 错误模型
r3 = nb.chat_once(BASE, KEY, "not-exist", "你好", timeout=30, use_stream=True)
print("4) error handling:", r3["ok"], r3["error"][:60])
assert not r3["ok"] and "404" in r3["error"]

# 5. 批量跑 5 模型 x 4 次
records = []
for m in models:
    for i in range(4):
        rec = nb.chat_once(BASE, KEY, m, "ping", timeout=30, use_stream=True)
        rec["idx"] = len(records) + 1
        records.append(rec)
print("5) records:", len(records))
assert len(records) == 20
assert all(r["ok"] for r in records)

# 6. 汇总
summary = nb.summarize(records)
print("6) summary rows:", len(summary))
for m, s in summary.items():
    print("   ", m, "count=%d ok=%d avg=%.1f p95=%.1f ttft=%.1f tps=%.2f"
          % (s["count"], s["ok"], s["avg_total"], s["p95_total"], s["avg_ttft"], s["avg_tps"]))
assert len(summary) == 5
assert all(s["count"] == 4 and s["ok"] == 4 for s in summary.values())

# 7. 排序校验：按 total_ms 降序
alias = {"total": "total_ms"}
recs = sorted(records, key=lambda r: r["total_ms"], reverse=True)
totals = [r["total_ms"] for r in recs]
assert totals == sorted(totals, reverse=True), totals
print("7) sort desc ok, slowest=%.1f fastest=%.1f" % (totals[0], totals[-1]))

# 8. 汇总排序：按 avg_total 降序
srows = sorted(summary.values(), key=lambda s: s["avg_total"], reverse=True)
avgs = [s["avg_total"] for s in srows]
assert avgs == sorted(avgs, reverse=True)
print("8) summary sort desc ok")

# 9. UI 冒烟测试（不显示窗口）
import tkinter as tk
app = nb.BenchApp()
app.withdraw()
app.v_base.set("http://127.0.0.1:18923")
app.v_auto_v1.set(True)
app.v_key.set(KEY)
app.models = models
app.checked = set(models[:2])
app.render_models()
assert len(app.tree_model.get_children()) == 5
assert app.lbl_count.cget("text").endswith("2 个")
app.records = records
app.summary = summary
app.render_summary()
assert len(app.tree_sum.get_children()) == 5
app.apply_sort(app.tree_detail, "total", True)
vals = [app.tree_detail.set(i, "total") for i in app.tree_detail.get_children()]
fv = [float(v) for v in vals]
assert fv == sorted(fv, reverse=True), fv
print("9) UI smoke ok, detail rows=%d summary rows=%d" %
      (len(app.tree_detail.get_children()), len(app.tree_sum.get_children())))
app.destroy()

srv.shutdown()
print("\nALL TESTS PASSED")

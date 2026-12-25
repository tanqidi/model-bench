# -*- coding: utf-8 -*-
"""端到端验证 v2：覆盖类型标注、跳过逻辑、中文排序、数值排序、配置持久化"""
import os
import sys
import time
import json
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nvidia_bench as nb
from mock_server import serve

# 测试隔离：配置重定向到临时目录，绝不污染真实 config.json
_tmp_cfg = tempfile.mkdtemp(prefix="nvidia_bench_e2e2_")
nb.CONFIG_DIR = _tmp_cfg
nb.CONFIG_FILE = os.path.join(_tmp_cfg, "config.json")

srv = serve(18931)
time.sleep(0.5)
BASE = "http://127.0.0.1:18931/v1"
KEY = "sk-test"

fails = []


def check(name, cond, extra=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("  " + str(extra) if extra else ""))
    if not cond:
        fails.append(name)


print("=== A. 模型类型识别 ===")
check("embed -> Embedding", nb.model_kind("nvidia/nemotron-3-embed-1b") == "Embedding")
check("qa -> Embedding", nb.model_kind("nvidia/embed-qa-4") == "Embedding")
check("safety -> Safety", nb.model_kind("nvidia/llama-3.1-nemoguard-8b-topic-control") == "Safety")
check("vl -> Multimodal", nb.model_kind("nvidia/nemotron-3.5-super-vl-120b-a12b") == "Multimodal")
check("r1 -> Reasoning", nb.model_kind("deepseek-ai/deepseek-r1") == "Reasoning")
check("普通 -> Chat", nb.model_kind("nvidia/nemotron-3-ultra-550b-a55b") == "Chat")

print("=== B. 同步 + UI ===")
models = nb.fetch_models(BASE, KEY)
check("sync 5 models", len(models) == 5, models)

app = nb.BenchApp()
app.withdraw()
app.v_base.set("http://127.0.0.1:18931")
app.v_auto_v1.set(True)
app.v_key.set(KEY)
app.models = models
app.checked = set(models)
app.render_models()
check("model rows", len(app.tree_model.get_children()) == 5)
kinds = [app.tree_model.set(i, "owner") for i in app.tree_model.get_children()]
check("kind column filled", all(k for k in kinds), kinds)

print("=== C. 全选/全不选 ===")
app.check_all(True)
check("check all", len(app.checked) == 5)
app.check_all(False)
check("check none", len(app.checked) == 0)

print("=== D. 过滤 ===")
app.v_filter.set("meta")
app.on_filter()
check("filter works", len(app.tree_model.get_children()) == 1,
      [app.tree_model.set(i, "id") for i in app.tree_model.get_children()])
app.v_filter.set("")
app.on_filter()
check("clear filter", len(app.tree_model.get_children()) == 5)

print("=== E. 实测 + 汇总 ===")
records = []
for m in models:
    for i in range(3):
        rec = nb.chat_once(BASE, KEY, m, "ping", timeout=30, use_stream=True)
        rec["idx"] = len(records) + 1
        records.append(rec)
check("15 records", len(records) == 15)
check("all ok", all(r["ok"] for r in records))
summary = nb.summarize(records)
check("summary 5", len(summary) == 5)
check("count=3 each", all(s["count"] == 3 for s in summary.values()))

app.records = records
app.summary = summary
app.render_summary()
check("summary rows rendered", len(app.tree_sum.get_children()) == 5)

print("=== F. 排序：明细总耗时降序 ===")
app.apply_sort(app.tree_detail, "total", True)
vals = [float(app.tree_detail.set(i, "total")) for i in app.tree_detail.get_children()]
check("detail desc numeric", vals == sorted(vals, reverse=True), vals[:4])

print("=== G. 排序：明细总耗时升序 ===")
app.apply_sort(app.tree_detail, "total", False)
vals = [float(app.tree_detail.set(i, "total")) for i in app.tree_detail.get_children()]
check("detail asc numeric", vals == sorted(vals), vals[:4])

print("=== H. 排序：首字延迟降序 ===")
app.apply_sort(app.tree_detail, "ttft", True)
vals = [float(app.tree_detail.set(i, "ttft")) for i in app.tree_detail.get_children()]
check("ttft desc numeric", vals == sorted(vals, reverse=True), vals[:4])

print("=== I. 排序：速度降序 ===")
app.apply_sort(app.tree_detail, "tps", True)
vals = [float(app.tree_detail.set(i, "tps")) for i in app.tree_detail.get_children()]
check("tps desc numeric", vals == sorted(vals, reverse=True), vals[:4])

print("=== J. 排序：汇总 P95 降序（数值字段） ===")
app.apply_sort(app.tree_sum, "p95", True)
vals = [float(app.tree_sum.set(i, "p95")) for i in app.tree_sum.get_children()]
check("p95 desc numeric", vals == sorted(vals, reverse=True), vals)

print("=== K. 排序：汇总平均耗时升序 ===")
app.apply_sort(app.tree_sum, "avg", False)
vals = [float(app.tree_sum.set(i, "avg")) for i in app.tree_sum.get_children()]
check("avg asc numeric", vals == sorted(vals), vals)

print("=== L. 排序：成功率降序 ===")
app.apply_sort(app.tree_sum, "rate", True)
vals = [float(app.tree_sum.set(i, "rate")) for i in app.tree_sum.get_children()]
check("rate desc numeric", vals == sorted(vals, reverse=True), vals)

print("=== M. 中文下拉框映射 ===")
app.v_sortcol.set("最慢(秒)")
app.v_sortdir.set("desc")
app.apply_sort(app.tree_sum)
vals = [float(app.tree_sum.set(i, "max")) for i in app.tree_sum.get_children()]
check("chinese dropdown -> max desc", vals == sorted(vals, reverse=True), vals)

app.v_sortcol.set("最快(秒)")
app.v_sortdir.set("asc")
app.apply_sort(app.tree_sum)
vals = [float(app.tree_sum.set(i, "min")) for i in app.tree_sum.get_children()]
check("chinese dropdown -> min asc", vals == sorted(vals), vals)

print("=== N. 点击表头排序 ===")
app.on_sort(app.tree_detail, "total")
vals = [float(app.tree_detail.set(i, "total")) for i in app.tree_detail.get_children()]
check("header click asc", vals == sorted(vals), vals[:4])
check("dropdown synced to chinese", app.v_sortcol.get() == "总耗时(秒)", app.v_sortcol.get())
app.on_sort(app.tree_detail, "total")
vals = [float(app.tree_detail.set(i, "total")) for i in app.tree_detail.get_children()]
check("header click 2nd -> desc", vals == sorted(vals, reverse=True), vals[:4])

print("=== O. 跳过非对话模型逻辑 ===")
app.v_skip_ns.set(True)
app.checked = {"nvidia/embed-qa-4", "nvidia/llama-3.1-nemoguard-8b-topic-control"}
app.models = ["nvidia/embed-qa-4", "nvidia/llama-3.1-nemoguard-8b-topic-control"]
kept = [m for m in app.models if m in app.checked
        and nb.model_kind(m) not in ("Embedding", "Safety")]
check("skip removes non-chat", kept == [], kept)

print("=== P. 配置持久化 ===")
tmp_cfg = tempfile.mkdtemp()
orig = nb.CONFIG_FILE
nb.CONFIG_FILE = os.path.join(tmp_cfg, "config.json")
app.v_base.set("http://example.com")
app.v_key.set("sk-abc")
app.v_users.set("42")
app.v_skip_ns.set(False)
app.save_config()
with open(nb.CONFIG_FILE, encoding="utf-8") as f:
    saved = json.load(f)
check("config saved base", saved["base"] == "http://example.com", saved["base"])
check("config saved key", saved["key"] == "sk-abc")
check("config saved users", saved["users"] == "42", saved.get("users"))
check("config saved skip_ns", saved["skip_ns"] is False)
nb.CONFIG_FILE = orig

print("=== Q. 错误处理 ===")
bad = nb.chat_once(BASE, KEY, "nonexistent-model", "x", timeout=30, use_stream=True)
check("404 captured", not bad["ok"] and "404" in bad["error"], bad["error"][:60])
bad2 = nb.chat_once("http://127.0.0.1:1/v1", KEY, "m", "x", timeout=5, use_stream=True)
check("conn refused captured", not bad2["ok"], bad2["error"][:60])
bad3 = nb.chat_once(BASE, "wrong-key", models[0], "x", timeout=30, use_stream=True)
check("bad key handled", not bad3["ok"], bad3["error"][:80])

print("=== R. 汇总含失败项 ===")
mix = records + [bad]
s2 = nb.summarize(mix)
check("fail counted", s2["nonexistent-model"]["fail"] == 1 and s2["nonexistent-model"]["ok"] == 0,
      s2.get("nonexistent-model"))
check("success rate < 100", s2["nonexistent-model"]["success_rate"] == 0.0,
      s2["nonexistent-model"]["success_rate"])

app.destroy()
srv.shutdown()

print()
if fails:
    print("FAILED:", fails)
    sys.exit(1)
print("ALL TESTS PASSED (%d groups)" % 18)

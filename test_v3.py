# -*- coding: utf-8 -*-
"""回归测试 v3：持久化 / 恢复 / 覆盖 / 模拟用户 / 秒单位 / 排序"""
import os
import sys
import time
import json
import tempfile
import shutil
import multiprocessing as mp


def main():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import nvidia_bench as nb
    from mock_server import serve

    _tmp = tempfile.mkdtemp(prefix="nvidia_bench_v3_")
    nb.CONFIG_DIR = _tmp
    nb.CONFIG_FILE = os.path.join(_tmp, "config.json")
    srv = serve(19151)
    time.sleep(0.5)

    fails = []

    def check(name, cond, extra=""):
        print(("  PASS  " if cond else "  FAIL  ") + name + ("  " + str(extra) if extra else ""))
        if not cond:
            fails.append(name)

    def pump(app, seconds, stop_when=None):
        t0 = time.time()
        while time.time() - t0 < seconds:
            app.update()
            if stop_when and stop_when():
                return True
            time.sleep(0.01)
        return False

    BASE = "http://127.0.0.1:19151/v1"
    KEY = "sk-test"

    print("=== A. GUI 加载与配置保存 ===")
    app = nb.BenchApp()
    app.v_base.set(BASE)
    app.v_auto_v1.set(True)
    app.v_key.set(KEY)
    app.update()

    app.models = ["model-a", "model-b", "model-c"]
    app.checked = {"model-a", "model-c"}
    app.render_models()
    app.v_users.set("50")
    app.v_per_user.set("50")
    app.update()

    users, per_user, n_models, per_model, total = app.planned_requests()
    check("用户数=50", users == 50, users)
    check("每用户对话数=50", per_user == 50, per_user)
    check("选中模型数=2", n_models == 2, n_models)
    check("每模型请求数=2500", per_model == 2500, per_model)
    check("总请求数=5000", total == 5000, total)
    lbl = app.lbl_calc.cget("text")
    check("标签显示总请求数", "5000" in lbl and "2500" in lbl, lbl)

    app.save_config()
    check("config.json 已生成", os.path.exists(nb.CONFIG_FILE))
    with open(nb.CONFIG_FILE, encoding="utf-8") as f:
        saved = json.load(f)
    check("保存了地址", saved["base"] == BASE, saved.get("base"))
    check("保存了 key", saved["key"] == KEY)
    check("保存了用户数", saved["users"] == "50", saved.get("users"))
    check("保存了模型列表", saved["models"] == ["model-a", "model-b", "model-c"], saved.get("models"))
    check("保存了勾选状态", set(saved["checked"]) == {"model-a", "model-c"}, saved.get("checked"))

    print("=== B. 重启后恢复 ===")
    app.destroy()
    app2 = nb.BenchApp()
    app2.update()
    check("恢复了模型列表", app2.models == ["model-a", "model-b", "model-c"], app2.models)
    check("恢复了勾选状态", app2.checked == {"model-a", "model-c"}, app2.checked)
    check("恢复了地址", app2.v_base.get() == BASE)
    check("恢复了 key", app2.v_key.get() == KEY)
    check("恢复了用户数", app2.v_users.get() == "50")
    check("表格已渲染恢复的模型", len(app2.tree_model.get_children()) == 3,
          len(app2.tree_model.get_children()))

    print("=== C. 同步覆盖旧模型 ===")
    app2.on_sync()
    ok = pump(app2, 15, stop_when=lambda: "已同步" in app2.lbl_status.cget("text"))
    check("同步到新模型", ok, app2.lbl_status.cget("text"))
    check("旧模型已被覆盖", len(app2.models) == 5, len(app2.models))
    check("勾选被清掉(旧模型不存在)", app2.checked == set(), app2.checked)
    with open(nb.CONFIG_FILE, encoding="utf-8") as f:
        saved2 = json.load(f)
    check("同步后已保存新模型", len(saved2["models"]) == 5, len(saved2.get("models", [])))

    print("=== D. 模拟用户：5 用户 x 4 次 ===")
    app2.checked = {app2.models[0]}
    app2.render_models()
    app2.v_users.set("5")
    app2.v_per_user.set("4")
    app2.v_timeout.set("30")
    app2.v_maxtok.set("16")
    app2.v_stream.set(True)
    app2.update()
    users, per_user, n_models, per_model, total = app2.planned_requests()
    check("计划: 5用户 x 4次 = 20次", total == 20 and per_model == 20, (per_model, total))
    app2.on_start()
    ok2 = pump(app2, 60, stop_when=lambda: not app2.running and len(app2.records) >= 20)
    check("跑完 20 个请求", ok2 and len(app2.records) == 20, len(app2.records))
    check("明细 20 行", len(app2.tree_detail.get_children()) == 20,
          len(app2.tree_detail.get_children()))
    check("汇总 1 行", len(app2.tree_sum.get_children()) == 1)
    check("序号连续", [r["idx"] for r in app2.records] == list(range(1, 21)),
          [r["idx"] for r in app2.records][:5])

    print("=== E. 表格显示单位为秒 ===")
    row0 = app2.tree_detail.get_children()[0]
    ttft = app2.tree_detail.set(row0, "ttft")
    total_v = app2.tree_detail.set(row0, "total")
    check("首字延迟显示为秒", "." in ttft and not ttft.endswith("ms"), ttft)
    check("总耗时显示为秒", "." in total_v and not total_v.endswith("ms"), total_v)
    check("首字延迟 < 总耗时", float(ttft) < float(total_v), (ttft, total_v))
    sum_row = app2.tree_sum.get_children()[0]
    avg = app2.tree_sum.set(sum_row, "avg")
    check("汇总平均耗时为秒", "." in avg, avg)

    print("=== F. 排序仍按真实数值（秒） ===")
    app2.apply_sort(app2.tree_detail, "total", True)
    vals = [float(app2.tree_detail.set(i, "total")) for i in app2.tree_detail.get_children()]
    check("明细降序", vals == sorted(vals, reverse=True), vals[:4])
    app2.apply_sort(app2.tree_detail, "total", False)
    vals = [float(app2.tree_detail.set(i, "total")) for i in app2.tree_detail.get_children()]
    check("明细升序", vals == sorted(vals), vals[:4])

    try:
        app.destroy()
    except Exception:
        pass
    srv.shutdown()
    shutil.rmtree(_tmp, ignore_errors=True)
    print()
    if fails:
        print("FAILED:", fails)
        sys.exit(1)
    print("ALL V3 TESTS PASSED")


if __name__ == "__main__":
    mp.freeze_support()
    main()

# -*- coding: utf-8 -*-
"""请求重放器 UI（Burp Suite Replayer 式）。

三个子页：
  1. 单次重放 —— 手改 payload，发一次，看原始响应
  2. 多模型对比 —— 一份 payload 打多个模型，横向比状态码
  3. 字段探测 —— 逐字段开关，定位哪个字段导致 400/422

UI 挂在 model_bench 的 Notebook 里，作为一个独立标签页。
"""
import json
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

try:
    import replayer as RP
except Exception:
    RP = None

# _T / set_lang 都在 model_bench 模块级。
# replayer_ui 被 model_bench 导入，不能在顶层反向 import（会循环），
# 所以在这里惰性拿一次模块对象。
import sys as _sys


def _mb():
    """取 model_bench 模块（惰性，避免循环 import）。"""
    return _sys.modules.get("model_bench")


def _tr(text):
    """翻译：优先用 model_bench 的 _T，拿到不到就返回原文。"""
    m = _mb()
    if m is not None:
        try:
            return m._T(text)
        except Exception:
            pass
    return text


class ReplayerPanel(ttk.Frame):
    """重放器面板。"""

    def __init__(self, master, app):
        ttk.Frame.__init__(self, master)
        self.app = app
        self._q = app._q            # 复用主窗口的消息队列
        self._run_id = 0
        self._stop = threading.Event()

        self._build()

    # ------------------------------------------------------------------ #
    #  构建
    # ------------------------------------------------------------------ #
    def _build(self):
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True)
        self.nb = nb
        nb.add(self._build_single(), text=_tr("单次重放"))
        nb.add(self._build_compare(), text=_tr("多模型对比"))
        nb.add(self._build_probe(), text=_tr("字段探测"))

    # ---------------- 公共：payload 编辑器 ----------------
    def _payload_editor(self, parent, height=6):
        """Payload 编辑器。

        height 保持小值 —— 面板的 reqheight 会撑大主窗口的 Notebook，
        进而把主界面底部的「测试设置」区挤没。宁可让用户拖大，
        也不能让主窗口布局崩掉。
        """
        box = ttk.Frame(parent)
        bar = ttk.Frame(box)
        bar.pack(fill="x", pady=(0, 3))
        ttk.Label(bar, text=_tr("Payload (JSON):")).pack(side="left")
        ttk.Button(bar, text=_tr("格式化"),
                   command=lambda: self._fmt_payload(box)).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text=_tr("重置"),
                   command=lambda: self._reset_payload(box)).pack(side="left", padx=3)
        txt = tk.Text(box, height=height, font=("Consolas", 9), wrap="none",
                      undo=True)
        txt.pack(fill="both", expand=True)
        return box, txt

    def _fmt_payload(self, box):
        txt = self._find_text(box)
        obj, err = RP.parse_payload(txt.get("1.0", "end"))
        if err:
            messagebox.showwarning(_tr("提示"), err, parent=self)
            return
        txt.delete("1.0", "end")
        txt.insert("1.0", json.dumps(obj, indent=2, ensure_ascii=False))

    def _reset_payload(self, box):
        txt = self._find_text(box)
        txt.delete("1.0", "end")
        txt.insert("1.0", json.dumps(RP.DEFAULT_PAYLOAD, indent=2, ensure_ascii=False))

    def _find_text(self, box):
        for w in box.winfo_children():
            if isinstance(w, tk.Text):
                return w
        return None

    def _default_payload_text(self, model=""):
        p = dict(RP.DEFAULT_PAYLOAD)
        p["model"] = model or ""
        return json.dumps(p, indent=2, ensure_ascii=False)

    # ---------------- 子页 1：单次重放 ----------------
    def _build_single(self):
        f = ttk.Frame(self, padding=8)

        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text=_tr("模型:")).pack(side="left")
        self.v_model = tk.StringVar()
        self.cb_model = ttk.Combobox(top, textvariable=self.v_model, width=44,
                                     state="readonly")
        self.cb_model.pack(side="left", padx=(4, 0))
        ttk.Button(top, text=_tr("刷新模型"),
                   command=self._reload_models).pack(side="left", padx=6)
        ttk.Label(top, text=_tr("路径:")).pack(side="left", padx=(8, 0))
        self.v_path = tk.StringVar(value="/chat/completions")
        ttk.Entry(top, textvariable=self.v_path, width=20).pack(side="left", padx=(4, 0))

        pbox, self.txt_payload = self._payload_editor(f, height=5)
        pbox.pack(fill="both", expand=True, pady=(6, 0))

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=6)
        self.btn_send = ttk.Button(btns, text=_tr("发送请求"),
                                   command=self.on_send)
        self.btn_send.pack(side="left")
        self.btn_stop = ttk.Button(btns, text=_tr("停止"), state="disabled",
                                   command=self.on_stop)
        self.btn_stop.pack(side="left", padx=4)
        self.lbl_status = ttk.Label(btns, text="")
        self.lbl_status.pack(side="left", padx=8)

        out = ttk.LabelFrame(f, text=_tr("原始响应"))
        out.pack(fill="both", expand=True)
        self.txt_resp = tk.Text(out, height=8, font=("Consolas", 9), wrap="none")
        vsb = ttk.Scrollbar(out, orient="vertical", command=self.txt_resp.yview)
        hsb = ttk.Scrollbar(out, orient="horizontal", command=self.txt_resp.xview)
        self.txt_resp.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.txt_resp.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        out.rowconfigure(0, weight=1)
        out.columnconfigure(0, weight=1)

        self.txt_payload.insert("1.0", self._default_payload_text())
        return f

    # ---------------- 子页 2：多模型对比 ----------------
    def _build_compare(self):
        f = ttk.Frame(self, padding=8)

        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text=_tr("模型(每行一个，或用空格/逗号分隔):")).pack(side="left")
        self.v_models = tk.Text(top, height=2, font=("Consolas", 9), width=80)
        self.v_models.pack(side="left", fill="x", expand=True, padx=(4, 0))
        ttk.Button(top, text=_tr("用已勾选模型"),
                   command=self._use_checked_models).pack(side="left", padx=6)

        pbox, self.txt_payload2 = self._payload_editor(f, height=4)
        pbox.pack(fill="both", expand=True, pady=(6, 0))

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=6)
        self.btn_cmp = ttk.Button(btns, text=_tr("批量对比"),
                                  command=self.on_compare)
        self.btn_cmp.pack(side="left")
        self.btn_stop2 = ttk.Button(btns, text=_tr("停止"), state="disabled",
                                    command=self.on_stop)
        self.btn_stop2.pack(side="left", padx=4)
        self.lbl_status2 = ttk.Label(btns, text="")
        self.lbl_status2.pack(side="left", padx=8)

        cols = ("idx", "model", "status", "ms", "body")
        # 注意：treeview 必须直接挂在 inner 里（用 grid），
        # 不能挂在用 pack 的 f 里 —— 同一父容器混用 pack/grid 会报错。
        inner = ttk.Frame(f)
        inner.pack(fill="both", expand=True)
        self.tree_cmp = ttk.Treeview(inner, columns=cols, show="headings", height=6)
        heads = {"idx": "#", "model": _tr("模型"), "status": _tr("状态码"),
                 "ms": _tr("耗时(秒)"), "body": _tr("响应")}
        widths = {"idx": 46, "model": 260, "status": 76, "ms": 90, "body": 480}
        for c in cols:
            self.tree_cmp.heading(c, text=heads[c])
            self.tree_cmp.column(c, width=widths[c], minwidth=40, stretch=True,
                                 anchor="w" if c in ("model", "body") else "center")
        self.tree_cmp.tag_configure("ok", foreground="#1a7f37")
        self.tree_cmp.tag_configure("bad", foreground="#c0392b")
        self.tree_cmp.tag_configure("err", foreground="#c0392b")
        vsb = ttk.Scrollbar(inner, orient="vertical", command=self.tree_cmp.yview)
        hsb = ttk.Scrollbar(inner, orient="horizontal", command=self.tree_cmp.xview)
        self.tree_cmp.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree_cmp.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        inner.rowconfigure(0, weight=1)
        inner.columnconfigure(0, weight=1)
        self.tree_cmp.bind("<Double-1>", self.on_cmp_dbl)

        self.txt_payload2.insert("1.0", self._default_payload_text())
        return f

    # ---------------- 子页 3：字段探测 ----------------
    def _build_probe(self):
        f = ttk.Frame(self, padding=8)

        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text=_tr("模型:")).pack(side="left")
        self.v_probe_model = tk.StringVar()
        self.cb_probe_model = ttk.Combobox(top, textvariable=self.v_probe_model,
                                           width=44, state="readonly")
        self.cb_probe_model.pack(side="left", padx=(4, 0))
        ttk.Button(top, text=_tr("刷新模型"),
                   command=self._reload_models).pack(side="left", padx=6)
        ttk.Label(top, text=_tr("超时(秒):")).pack(side="left", padx=(8, 0))
        self.v_probe_timeout = tk.StringVar(value="30")
        ttk.Entry(top, textvariable=self.v_probe_timeout, width=6).pack(side="left", padx=(4, 0))

        # 字段候选区
        cand = ttk.LabelFrame(f, text=_tr("候选字段（勾选要测试的字段）"))
        cand.pack(fill="x", pady=(6, 0))
        # 默认候选字段：每行 "字段名 = JSON值"
        _lines = []
        for k, v in RP.FIELD_PRESETS:
            if v is None:
                continue
            _lines.append("%s = %s" % (k, json.dumps(v, ensure_ascii=False)))
        txt_cand = tk.Text(cand, height=4, font=("Consolas", 9), wrap="none")
        txt_cand.pack(side="left", fill="both", expand=True, padx=6, pady=6)
        txt_cand.insert("1.0", "\n".join(_lines))
        self.txt_cand = txt_cand
        vs = ttk.Scrollbar(cand, orient="vertical", command=txt_cand.yview)
        vs.pack(side="right", fill="y", pady=6)
        txt_cand.configure(yscrollcommand=vs.set)
        ttk.Label(cand, text=_tr("格式: 字段名 = 值\n（值为 JSON 字面量）"),
                  foreground="#666").pack(side="left", padx=4)

        pbox, self.txt_payload3 = self._payload_editor(f, height=3)
        pbox.pack(fill="x", pady=(6, 0))

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=6)
        self.btn_probe = ttk.Button(btns, text=_tr("开始探测"),
                                    command=self.on_probe)
        self.btn_probe.pack(side="left")
        self.btn_stop3 = ttk.Button(btns, text=_tr("停止"), state="disabled",
                                    command=self.on_stop)
        self.btn_stop3.pack(side="left", padx=4)
        self.lbl_status3 = ttk.Label(btns, text="")
        self.lbl_status3.pack(side="left", padx=8)

        cols = ("field", "value", "status", "verdict", "body")
        # 同上：treeview 直接挂 inner
        inner = ttk.Frame(f)
        inner.pack(fill="both", expand=True)
        self.tree_probe = ttk.Treeview(inner, columns=cols, show="headings", height=5)
        heads = {"field": _tr("字段"), "value": _tr("值"),
                 "status": _tr("状态码"), "verdict": _tr("判定"),
                 "body": _tr("响应")}
        widths = {"field": 180, "value": 200, "status": 76, "verdict": 90, "body": 420}
        for c in cols:
            self.tree_probe.heading(c, text=heads[c])
            self.tree_probe.column(c, width=widths[c], minwidth=40, stretch=True,
                                   anchor="w" if c in ("field", "value", "body") else "center")
        self.tree_probe.tag_configure("bad", foreground="#c0392b")
        self.tree_probe.tag_configure("ok", foreground="#1a7f37")
        self.tree_probe.tag_configure("changed", foreground="#b8860b")
        vsb = ttk.Scrollbar(inner, orient="vertical", command=self.tree_probe.yview)
        hsb = ttk.Scrollbar(inner, orient="horizontal", command=self.tree_probe.xview)
        self.tree_probe.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree_probe.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        inner.rowconfigure(0, weight=1)
        inner.columnconfigure(0, weight=1)
        self.tree_probe.bind("<Double-1>", self.on_probe_dbl)

        self.txt_payload3.insert("1.0", self._default_payload_text())
        return f

    # ------------------------------------------------------------------ #
    #  辅助
    # ------------------------------------------------------------------ #
    def _reload_models(self):
        """刷新模型列表到两个下拉框。"""
        models = list(self.app.models)
        vals = models or []
        self.cb_model["values"] = vals
        self.cb_probe_model["values"] = vals
        if vals:
            if not self.v_model.get():
                self.v_model.set(vals[0])
            if not self.v_probe_model.get():
                self.v_probe_model.set(vals[0])

    def _use_checked_models(self):
        models = sorted(self.app.checked)
        if not models:
            messagebox.showinfo(_tr("提示"),
                                _tr("左侧没有勾选模型"), parent=self)
            return
        self.v_models.delete("1.0", "end")
        self.v_models.insert("1.0", "\n".join(models))

    def _get_models(self):
        raw = self.v_models.get("1.0", "end")
        models = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            for m in line.replace(",", " ").split():
                if m and m not in models:
                    models.append(m)
        return models

    def _url(self):
        base = self.app.base_url()
        path = self.v_path.get().strip() or "/chat/completions"
        return base.rstrip("/") + "/" + path.lstrip("/")

    def _opener(self):
        """复用主窗口的代理配置。"""
        try:
            return self.app._proxy_opener_for_replay()
        except Exception:
            return None

    def _ctx(self):
        try:
            return self.app._ssl_context_for_replay()
        except Exception:
            return None

    def _ignore_ssl(self):
        try:
            return self.app.IGNORE_SSL
        except Exception:
            return False

    def _api_key(self):
        try:
            return self.app.v_key.get()
        except Exception:
            return ""

    # ------------------------------------------------------------------ #
    #  单次重放
    # ------------------------------------------------------------------ #
    def on_send(self):
        if RP is None:
            messagebox.showerror(_tr("错误"), "replayer module missing", parent=self)
            return
        payload, err = RP.parse_payload(self.txt_payload.get("1.0", "end"))
        if err:
            messagebox.showwarning(_tr("提示"), err, parent=self)
            return
        model = self.v_model.get().strip()
        if model:
            payload["model"] = model
        url = self._url()
        key = self._api_key()
        timeout = 60

        self.txt_resp.delete("1.0", "end")
        self.btn_send.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.lbl_status.configure(text=_tr("发送中..."))
        self._stop.clear()
        rid = self._run_id = self._run_id + 1

        def work():
            resp = RP.send_raw(url, key, payload, timeout=timeout,
                               opener=self._opener(),
                               ignore_ssl=self._ignore_ssl(),
                               ssl_context=self._ctx())
            self._q.put(("replay_resp", rid, resp))

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ #
    #  多模型对比
    # ------------------------------------------------------------------ #
    def on_compare(self):
        if RP is None:
            return
        models = self._get_models()
        if not models:
            messagebox.showwarning(_tr("提示"),
                                    _tr("请填写至少一个模型"), parent=self)
            return
        base, err = RP.parse_payload(self.txt_payload2.get("1.0", "end"))
        if err:
            messagebox.showwarning(_tr("提示"), err, parent=self)
            return
        url = self._url()
        key = self._api_key()
        self.tree_cmp.delete(*self.tree_cmp.get_children())
        self.btn_cmp.configure(state="disabled")
        self.btn_stop2.configure(state="normal")
        self.lbl_status2.configure(text=_tr("对比中..."))
        self._stop.clear()
        rid = self._run_id = self._run_id + 1

        def work():
            for i, m in enumerate(models):
                if self._stop.is_set():
                    break
                payload = RP.build_payload(base, m)
                resp = RP.send_raw(url, key, payload, timeout=60,
                                   opener=self._opener(),
                                   ignore_ssl=self._ignore_ssl(),
                                   ssl_context=self._ctx())
                self._q.put(("replay_cmp", rid, i, m, resp))

        threading.Thread(target=work, daemon=True).start()

    def on_cmp_dbl(self, event):
        sel = self.tree_cmp.selection()
        if not sel:
            return
        row = sel[0]
        body = self.tree_cmp.set(row, "body")
        self._show_response(body)

    # ------------------------------------------------------------------ #
    #  字段探测
    # ------------------------------------------------------------------ #
    def _parse_candidates(self):
        out = []
        for line in self.txt_cand.get("1.0", "end").splitlines():
            line = line.strip()
            if not line or "=" not in line:
                continue
            name, val = line.split("=", 1)
            name = name.strip()
            val = val.strip()
            if not name:
                continue
            try:
                value = json.loads(val) if val else None
            except Exception:
                value = val
            out.append((name, value))
        return out

    def on_probe(self):
        if RP is None:
            return
        model = self.v_probe_model.get().strip()
        if not model:
            messagebox.showwarning(_tr("提示"),
                                    _tr("请选择模型"), parent=self)
            return
        base, err = RP.parse_payload(self.txt_payload3.get("1.0", "end"))
        if err:
            messagebox.showwarning(_tr("提示"), err, parent=self)
            return
        cands = self._parse_candidates()
        if not cands:
            messagebox.showwarning(_tr("提示"),
                                    _tr("没有候选字段"), parent=self)
            return
        try:
            timeout = int(self.v_probe_timeout.get() or 30)
        except Exception:
            timeout = 30
        url = self._url()
        key = self._api_key()

        self.tree_probe.delete(*self.tree_probe.get_children())
        self.btn_probe.configure(state="disabled")
        self.btn_stop3.configure(state="normal")
        self.lbl_status3.configure(text=_tr("探测中..."))
        self._stop.clear()
        rid = self._run_id = self._run_id + 1

        def work():
            probe = RP.FieldProbe(url, key, model, base, timeout=timeout,
                                  opener=self._opener(),
                                  ignore_ssl=self._ignore_ssl(),
                                  ssl_context=self._ctx())

            def on_result(idx, total, item, resp):
                self._q.put(("replay_probe", rid, item, idx, total))

            out = probe.run(cands, on_result=on_result,
                            should_stop=lambda: self._stop.is_set())
            self._q.put(("replay_probe_done", rid, out))

        threading.Thread(target=work, daemon=True).start()

    def on_probe_dbl(self, event):
        sel = self.tree_probe.selection()
        if not sel:
            return
        self._show_response(self.tree_probe.set(sel[0], "body"))

    # ------------------------------------------------------------------ #
    #  停止 / 弹窗
    # ------------------------------------------------------------------ #
    def on_stop(self):
        self._stop.set()
        self.lbl_status.configure(text=_tr("已停止"))
        self.lbl_status2.configure(text=_tr("已停止"))
        self.lbl_status3.configure(text=_tr("已停止"))
        self.btn_send.configure(state="normal")
        self.btn_cmp.configure(state="normal")
        self.btn_probe.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self.btn_stop2.configure(state="disabled")
        self.btn_stop3.configure(state="disabled")

    def _show_response(self, text):
        win = tk.Toplevel(self)
        win.title(_tr("原始响应"))
        win.geometry("900x560")
        try:
            win.transient(self.winfo_toplevel())
        except Exception:
            pass
        txt = tk.Text(win, font=("Consolas", 9), wrap="none")
        vsb = ttk.Scrollbar(win, orient="vertical", command=txt.yview)
        hsb = ttk.Scrollbar(win, orient="horizontal", command=txt.xview)
        txt.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        txt.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        win.rowconfigure(0, weight=1)
        win.columnconfigure(0, weight=1)
        txt.insert("1.0", text or "")
        # 居中
        try:
            win.update_idletasks()
            w, h = 900, 560
            x = self.winfo_rootx() + (self.winfo_width() - w) // 2
            y = self.winfo_rooty() + (self.winfo_height() - h) // 2
            win.geometry("%dx%d+%d+%d" % (w, h, x, y))
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    #  消息处理（由主窗口 _handle_msg 转发）
    # ------------------------------------------------------------------ #
    def handle_msg(self, kind, *args):
        if kind == "replay_resp":
            # args = (rid, resp)
            rid, resp = args
            if rid != self._run_id:
                return
            self.txt_resp.delete("1.0", "end")
            self.txt_resp.insert("1.0", RP.format_response(resp))
            st = resp.get("status")
            if resp.get("error"):
                self.lbl_status.configure(text=_tr("失败: %s") % resp["error"])
            else:
                self.lbl_status.configure(text=_tr("HTTP %s  %.1f 秒") %
                                          (st, resp.get("elapsed_ms", 0) / 1000.0))
            self.btn_send.configure(state="normal")
            self.btn_stop.configure(state="disabled")

        elif kind == "replay_cmp":
            # args = (rid, idx, model, resp)
            rid, i, model, resp = args
            if rid != self._run_id:
                return
            st = resp.get("status")
            body = resp.get("body") or ""
            tag = "ok" if (st is not None and st < 400) else "bad"
            if resp.get("error"):
                body = resp["error"]
            short = body.replace("\n", " ")
            if len(short) > 400:
                short = short[:400] + "..."
            self.tree_cmp.insert("", "end", values=(
                i + 1, model, st if st is not None else "-",
                "%.1f" % (resp.get("elapsed_ms", 0) / 1000.0), short), tags=(tag,))
            self.lbl_status2.configure(text=_tr("已完成 %d 个") % (i + 1))

        elif kind == "replay_probe":
            # args = (rid, item, idx, total)
            rid, item, idx, total = args
            if rid != self._run_id:
                return
            verdict = {"ok": _tr("正常"), "bad": _tr("异常"),
                       "error": _tr("连接错误"),
                       "changed": _tr("状态变化"),
                       "same": _tr("同基准")}.get(item["verdict"], item["verdict"])
            body = item.get("body") or item.get("error") or ""
            body = body.replace("\n", " ")
            if len(body) > 300:
                body = body[:300] + "..."
            val = json.dumps(item["value"], ensure_ascii=False)
            if item["verdict"] in ("bad", "error"):
                tag = "bad"
            elif item["verdict"] == "changed":
                tag = "changed"
            else:
                tag = "ok"
            self.tree_probe.insert("", "end", values=(
                item["field"], val, item["status"] if item["status"] is not None else "-",
                verdict, body), tags=(tag,))
            self.lbl_status3.configure(text=_tr("探测 %d/%d") % (idx, total))

        elif kind == "replay_probe_done":
            # args = (rid, out)
            rid, out = args
            if rid != self._run_id:
                return
            bad = out.get("bad_fields") or []
            changed = out.get("changed_fields") or []
            self.btn_probe.configure(state="normal")
            self.btn_stop3.configure(state="disabled")
            if bad:
                self.lbl_status3.configure(
                    text=_tr("完成。异常字段: %s") % ", ".join(bad))
            elif changed:
                self.lbl_status3.configure(
                    text=_tr("完成。状态变化的字段: %s（基准 HTTP %s 非正常，仅作参考）")
                    % (", ".join(changed), out.get("base_status")))
            else:
                self.lbl_status3.configure(
                    text=_tr("完成。未发现异常字段（基准 HTTP %s）")
                    % out.get("base_status"))


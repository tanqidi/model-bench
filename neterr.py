# -*- coding: utf-8 -*-
"""网络层错误的可读化。

区分两类错误，处理方式不同：

- **服务端已经回了话**（4xx / 5xx）：原样显示服务端返回的内容。
  用户要的就是原始响应，不加任何修饰文案。

- **压根没连上服务器**（DNS 解析失败 / 连接被拒 / 超时 / 证书校验失败）：
  这里把 Python 的原生异常翻译成人能看懂的话。
  不翻译的话用户只会看到 ``<urlopen error [Errno 11001] getaddrinfo failed>``，
  完全不知道是地址写错了还是网络断了。

翻译文案放在 i18n_zh.json / i18n_en.json（键是中文原文），
和界面其它文字共用同一套翻译表。

本模块不 import model_bench —— model_bench 和 replayer 都要用它，
反向 import 会造成循环依赖。
"""
import json
import os
import socket
import ssl
import sys
import urllib.error

_TABLES = {}


def _embedded(lang):
    """从 PyInstaller 包内读取内嵌的翻译表（打包时的兜底副本）。"""
    try:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            path = os.path.join(meipass, "i18n_%s.json" % lang)
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception:
        pass
    return None


def _load_tables():
    """载入 i18n_zh.json / i18n_en.json：文档目录优先，内嵌副本兜底。

    和 model_bench / replayer 保持一致 —— 一切以「文档\\model-bench」为准；
    文档目录没有就用打包进 EXE 的内嵌副本。
    """
    global _TABLES
    _TABLES = {}
    # 文档目录（延迟导入，避免和 model_bench 产生循环依赖）
    doc_dir = None
    try:
        import model_bench as _mb
        doc_dir = os.path.join(_mb._documents_dir(), "model-bench")
    except Exception:
        pass
    for lang in ("zh", "en"):
        table = None
        if doc_dir:
            path = os.path.join(doc_dir, "i18n_%s.json" % lang)
            try:
                if os.path.exists(path):
                    with open(path, "r", encoding="utf-8-sig") as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        table = data
            except Exception:
                table = None
        if table is None:
            table = _embedded(lang)
        if table is None:
            # 第三层兜底：脚本自身所在目录（仅源码运行时生效）
            try:
                src_dir = os.path.dirname(os.path.abspath(__file__))
                path = os.path.join(src_dir, "i18n_%s.json" % lang)
                if os.path.exists(path):
                    with open(path, "r", encoding="utf-8-sig") as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        table = data
            except Exception:
                table = None
        if table is not None:
            _TABLES[lang] = table


_load_tables()


def _t(text, lang):
    """按语言取文案。lang 不是 en 时直接返回中文原文。"""
    if not text:
        return text
    if lang != "en":
        return text
    return (_TABLES.get("en") or {}).get(text, text)


# --------------------------------------------------------------------------- #
# 分类
# --------------------------------------------------------------------------- #

def _host_of(url):
    """从 URL 里抠出 host[:port]，失败就原样返回。"""
    if not url:
        return ""
    try:
        rest = url.split("://", 1)[-1]
        rest = rest.split("/", 1)[0]
        rest = rest.split("?", 1)[0]
        return rest
    except Exception:
        return ""


def _unwrap(exc):
    """URLError 把底层异常包在 .reason 里，取出真正的那个。"""
    reason = getattr(exc, "reason", None)
    if isinstance(reason, BaseException):
        return reason
    return exc


def classify(exc, url=""):
    """把异常归类。

    返回 (kind, detail)：
        kind   —— 稳定的英文标识，同时是翻译表里的中文文案键
        detail —— 语言中立的补充信息（host、errno、原始异常）

    注意：HTTPError 表示服务端已经回了话（4xx/5xx），
    不属于网络层故障，应该走 http_error_text() 原样呈现响应体。
    """
    inner = _unwrap(exc)
    raw = str(exc)
    host = _host_of(url)

    # 服务端已经回了话 —— 不是网络故障
    if isinstance(exc, urllib.error.HTTPError):
        return ("服务端返回了错误", raw)

    # DNS 解析失败：socket.gaierror / [Errno 11001] / [Errno -2]
    # 注意：SSL 错误里有时也会提到域名（如 "hostname mismatch"），
    # 所以先判 gaierror 类型，再判字符串，最后才轮到 SSL。
    if isinstance(inner, socket.gaierror) or "getaddrinfo" in raw \
            or "Name or service not known" in raw \
            or "nodename nor servname" in raw \
            or "Temporary failure in name resolution" in raw \
            or "no address associated with hostname" in raw:
        return ("域名解析失败，请检查地址是否正确",
                "%s (Errno %s)" % (host, _errno_of(inner, 11001)))

    # 证书校验失败
    if isinstance(inner, ssl.SSLCertVerificationError):
        return ("SSL 证书校验失败，请检查地址是否正确，或关闭证书校验",
                "%s: %s" % (host, getattr(inner, "verify_message", "") or raw))
    if isinstance(inner, ssl.SSLError):
        # SSL 握手阶段的 EOF / unexpected EOF 通常是「地址根本不是那个服务」
        # 或者中间有代理拦截 —— 但如果异常里提到域名解析，仍按 DNS 处理
        low = raw.lower()
        if "name resolution" in low or "getaddrinfo" in low \
                or "name or service not known" in low:
            return ("域名解析失败，请检查地址是否正确",
                    "%s (Errno %s)" % (host, _errno_of(inner, 11001)))
        if "unexpected_eof" in low or "unexpected eof" in low:
            return ("连接被中断，请检查地址和端口是否正确",
                    "%s: %s" % (host, raw))
        return ("SSL 连接失败，请检查地址是否正确",
                "%s: %s" % (host, raw))

    # 连接被拒绝：ConnectionRefusedError / [Errno 10061]
    if isinstance(inner, ConnectionRefusedError) or "Connection refused" in raw \
            or _errno_of(inner, None) == 10061:
        return ("连接被拒绝，请检查地址和端口是否正确",
                "%s (Errno %s)" % (host, _errno_of(inner, 10061)))

    # 连接被重置
    if isinstance(inner, ConnectionResetError) or "Connection reset" in raw:
        return ("连接被重置，可能是服务端中断了连接",
                "%s" % host)

    # 其它 URLError（先判，超时放到最后）
    if isinstance(exc, urllib.error.URLError):
        # timeout 要最后判，否则会误伤别的错误
        if isinstance(inner, (socket.timeout, TimeoutError)) \
                or "timed out" in raw.lower():
            return ("连接超时，请检查网络、代理设置或对方服务是否繁忙",
                    "%s" % host)
        return ("请求失败，请检查地址是否正确",
                "%s: %s" % (host, raw))

    # 超时（没包在 URLError 里的）
    if isinstance(inner, (socket.timeout, TimeoutError)) \
            or "timed out" in raw.lower():
        return ("连接超时，请检查网络、代理设置或对方服务是否繁忙",
                "%s" % host)

    return ("请求失败", raw)


def _errno_of(exc, default=None):
    for attr in ("errno", "winerror"):
        v = getattr(exc, attr, None)
        if isinstance(v, int):
            return v
    return default


# --------------------------------------------------------------------------- #
# 对外接口
# --------------------------------------------------------------------------- #

def describe(exc, url="", lang="zh"):
    """把异常描述成给用户看的文本。

    返回 dict：
        zh    中文说明（不含 detail）
        en    英文说明（不含 detail）
        detail 补充信息（语言中立）
        raw   原始异常文本
        kind  分类标识
    """
    kind, detail = classify(exc, url)
    return {
        "kind": kind,
        "zh": kind,
        "en": _t(kind, "en"),
        "detail": detail,
        "raw": str(exc),
    }


def message(exc, url="", lang="zh"):
    """一句话描述（带 detail），用于状态栏这类地方。"""
    d = describe(exc, url, lang)
    head = d["en"] if lang == "en" else d["zh"]
    if d["detail"]:
        return "%s\n%s" % (head, d["detail"])
    return head


def http_error_text(code, body, lang="zh"):
    """服务端已经回了 4xx/5xx：原样呈现响应体，不加修饰。

    只在响应体为空时补一行状态码，避免出现空白对话框。
    """
    body = (body or "").strip()
    if body:
        return "HTTP %s\n%s" % (code, body)
    return "HTTP %s" % code

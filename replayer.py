# -*- coding: utf-8 -*-
"""请求重放器核心逻辑（Burp Suite Replayer 式）。

用途：
- 用同一份 payload 请求多个模型，横向对比状态码
- 逐个字段开关，定位哪个字段会让网关返回 400 / 422
- 原始响应（状态码 + 响应头 + 响应体）直接呈现，不做任何加工

设计上与 model_bench 解耦：本模块只负责「构造请求 -> 发出去 -> 收原始响应」，
UI 挂在 model_bench 的 Notebook 里。
"""
import json
import time
import urllib.error
import urllib.request

# 网络层错误可读化（可选依赖，缺了不影响主功能）
try:
    import neterr as NE
except Exception:
    NE = None

# --------------------------------------------------------------------------- #
# 原始请求发送
# --------------------------------------------------------------------------- #

def _headers(api_key, stream=False, extra=None):
    h = {"Content-Type": "application/json"}
    key = (api_key or "").strip()
    if key:
        h["Authorization"] = "Bearer " + key
    if stream:
        h["Accept"] = "text/event-stream"
    if extra:
        h.update(extra)
    return h


def send_raw(url, api_key, payload, timeout=60, stream=False,
             extra_headers=None, opener=None, ignore_ssl=False,
             ssl_context=None, lang="zh"):
    """发一个请求，返回原始响应。

    返回 dict:
        status      HTTP 状态码（网络异常时为 None）
        headers     响应头 dict
        body        响应体文本（原始，不做任何截断/改写）
        raw_body    响应体 bytes
        elapsed_ms  耗时（毫秒）
        error       异常原文（网络层错误时）
        request_body 实际发出的请求体（bytes，便于核对）
    """
    data = None
    if payload is not None:
        if isinstance(payload, (bytes, bytearray)):
            data = bytes(payload)
        elif isinstance(payload, str):
            data = payload.encode("utf-8", "replace")
        else:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data,
                                 headers=_headers(api_key, stream, extra_headers),
                                 method="POST")
    t0 = time.perf_counter()
    try:
        if opener is not None:
            resp_ctx = opener.open(req, timeout=timeout)
        elif ignore_ssl and ssl_context is not None:
            op = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=ssl_context))
            resp_ctx = op.open(req, timeout=timeout)
        else:
            resp_ctx = urllib.request.urlopen(req, timeout=timeout)
        with resp_ctx as resp:
            raw = resp.read()
            status = resp.status
            headers = dict(resp.headers)
    except urllib.error.HTTPError as e:
        # 4xx/5xx：HTTPError 本身就是响应，body 要读出来
        try:
            raw = e.read()
        except Exception:
            raw = b""
        try:
            headers = dict(e.headers) if e.headers else {}
        except Exception:
            headers = {}
        return {
            "status": e.code, "headers": headers,
            "body": raw.decode("utf-8", "replace"), "raw_body": raw,
            "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
            "error": None, "request_body": data,
        }
    except Exception as e:
        # 网络层故障：把 getaddrinfo failed 之类翻译成人话
        if NE is not None:
            try:
                err = NE.message(e, url, lang)
            except Exception:
                err = str(e)
        else:
            err = str(e)
        return {
            "status": None, "headers": {},
            "body": "", "raw_body": b"",
            "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
            "error": err, "request_body": data,
        }
    return {
        "status": status, "headers": headers,
        "body": raw.decode("utf-8", "replace"), "raw_body": raw,
        "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
        "error": None, "request_body": data,
    }


def pretty_body(text):
    """把 JSON 响应体美化；不是 JSON 就原样返回。"""
    if not text:
        return text
    try:
        obj = json.loads(text)
    except Exception:
        return text
    try:
        return json.dumps(obj, indent=2, ensure_ascii=False)
    except Exception:
        return text


def format_response(resp):
    """把原始响应整理成可读文本（状态码 + 头 + body）。

    body 部分保持原样（只是 JSON 缩进美化），不加任何解释性文字。
    """
    lines = []
    if resp.get("error"):
        lines.append(str(resp["error"]))
        return "\n".join(lines)
    st = resp.get("status")
    lines.append("HTTP %s" % st)
    for k, v in (resp.get("headers") or {}).items():
        lines.append("%s: %s" % (k, v))
    lines.append("")
    lines.append(pretty_body(resp.get("body") or ""))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Payload 构造
# --------------------------------------------------------------------------- #

DEFAULT_PAYLOAD = {
    "model": "",
    "messages": [{"role": "user", "content": "用一句话介绍你自己。"}],
    "max_tokens": 256,
    "stream": False,
}


def convert_payload_format(payload, target):
    """把 payload 从一种 API 格式转成另一种。

    Chat Completions -> Responses API:
        messages   -> input
        max_tokens -> max_output_tokens
    Responses API   -> Chat Completions:
        input      -> messages
        max_output_tokens -> max_tokens

    只转换这两个「格式必需」的字段，用户自己写的其它字段一律保留 ——
    重放器的核心价值就是能自由编辑 payload，不能乱动。
    """
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    if target == "responses":
        if "messages" in out and "input" not in out:
            out["input"] = out.pop("messages")
        if "max_tokens" in out and "max_output_tokens" not in out:
            out["max_output_tokens"] = out.pop("max_tokens")
    else:
        if "input" in out and "messages" not in out:
            out["messages"] = out.pop("input")
        if "max_output_tokens" in out and "max_tokens" not in out:
            out["max_tokens"] = out.pop("max_output_tokens")
    return out


def payload_format_of(payload):
    """猜一个 payload 当前是哪种格式。"""
    if not isinstance(payload, dict):
        return "chat"
    if "input" in payload and "messages" not in payload:
        return "responses"
    return "chat"


def parse_payload(text):
    """解析用户输入的 JSON 文本。

    返回 (payload_dict, error_str)
    - 合法 JSON 对象 -> (obj, None)
    - 非法 -> (None, 原始错误信息)
    """
    if text is None:
        return None, "empty"
    s = text.strip()
    if not s:
        return None, "empty"
    try:
        obj = json.loads(s)
    except Exception as e:
        return None, str(e)
    if not isinstance(obj, dict):
        return None, "not an object"
    return obj, None


def build_payload(template, model=None, extra=None):
    """基于模板构造最终 payload。

    template 里的 "model" 字段会被实际模型名覆盖（除非 model 为空）。
    extra 里是额外的顶层字段（用于字段开关实验）。
    """
    payload = json.loads(json.dumps(template))   # 深拷贝
    if model:
        payload["model"] = model
    if extra:
        payload.update(extra)
    return payload


def top_level_fields(payload):
    """列出 payload 的顶层字段名（保持原顺序）。"""
    if not isinstance(payload, dict):
        return []
    return list(payload.keys())


def probe_field(base_payload, field, value, model=None):
    """构造一个「加入某字段」的 payload。"""
    extra = {field: value}
    return build_payload(base_payload, model, extra)


# --------------------------------------------------------------------------- #
# 字段开关实验：定位哪个字段会导致 400 / 422
# --------------------------------------------------------------------------- #

class FieldProbe:
    """逐字段开关实验。

    做法：
      1. 先用「最小 payload」（只留 model + messages）跑一次，拿基准状态码
      2. 每次只往基准 payload 里加一个字段，跑一次
      3. 对比状态码：基准 OK、加了字段变 4xx/5xx -> 该字段有问题

    这样能精确定位「哪个字段让网关炸」，而不是靠猜。
    """

    def __init__(self, url, api_key, model, base_payload, timeout=60,
                 opener=None, ignore_ssl=False, ssl_context=None, lang="zh"):
        self.url = url
        self.api_key = api_key
        self.model = model
        self.base_payload = base_payload
        self.timeout = timeout
        self.opener = opener
        self.ignore_ssl = ignore_ssl
        self.ssl_context = ssl_context
        self.lang = lang

    def _send(self, payload):
        return send_raw(self.url, self.api_key, payload, timeout=self.timeout,
                        opener=self.opener, ignore_ssl=self.ignore_ssl,
                        ssl_context=self.ssl_context, lang=self.lang)

    def run(self, candidates, on_result=None, should_stop=None):
        """跑一轮字段探测。

        candidates: list[(字段名, 字段值)]
        on_result: 回调 (index, total, field, value, response)
        should_stop: 回调 -> True 则提前结束

        返回 dict:
            base        基准响应
            results     list of {field, value, status, body, elapsed_ms, verdict}
            bad_fields  判定为「导致异常」的字段名列表
        """
        # 基准：只保留 model 和 messages
        minimal = {"model": self.model}
        if "messages" in self.base_payload:
            minimal["messages"] = self.base_payload["messages"]
        base_resp = self._send(minimal)
        base_status = base_resp.get("status")
        base_ok = (base_status is not None and base_status < 400)

        results = []
        bad_fields = []
        changed_fields = []
        total = len(candidates)
        for idx, (field, value) in enumerate(candidates):
            if should_stop is not None and should_stop():
                break
            payload = build_payload(self.base_payload, self.model, {field: value})
            resp = self._send(payload)
            st = resp.get("status")
            if st is None:
                verdict = "error"
            elif base_ok:
                # 基准正常：加了字段变 4xx/5xx -> 该字段有问题
                if st < 400:
                    verdict = "ok"
                else:
                    verdict = "bad"
                    bad_fields.append(field)
            else:
                # 基准本身就是坏的（比如模型上游挂了），
                # 这时不能把所有字段都算成异常 —— 改为看状态码有没有变化。
                if st != base_status:
                    verdict = "changed"
                    changed_fields.append(field)
                else:
                    verdict = "same"
            item = {
                "field": field, "value": value, "status": st,
                "body": resp.get("body") or "", "elapsed_ms": resp.get("elapsed_ms", 0),
                "verdict": verdict, "base_status": base_status,
                "error": resp.get("error"),
            }
            results.append(item)
            if on_result:
                try:
                    on_result(idx + 1, total, item, resp)
                except Exception:
                    pass
        return {"base": base_resp, "base_status": base_status,
                "results": results, "bad_fields": bad_fields,
                "changed_fields": changed_fields,
                "base_ok": base_ok}


# --------------------------------------------------------------------------- #
# 预设字段（常见的 OpenAI 兼容扩展参数）
# --------------------------------------------------------------------------- #

FIELD_PRESETS = [
    ("max_tokens", 256),
    ("max_completion_tokens", 256),
    ("temperature", 0.7),
    ("top_p", 1.0),
    ("top_k", 40),
    ("n", 1),
    ("seed", 42),
    ("stop", ["\n"]),
    ("presence_penalty", 0),
    ("frequency_penalty", 0),
    ("reasoning_effort", "max"),
    ("logit_bias", {"1234": -100}),
    ("logprobs", True),
    ("top_logprobs", 5),
    ("response_format", {"type": "json_object"}),
    ("tools", [{"type": "function", "function": {
        "name": "get_time", "description": "get current time",
        "parameters": {"type": "object", "properties": {}}}}]),
    ("tool_choice", "auto"),
    ("parallel_tool_calls", True),
    ("stream_options", {"include_usage": True}),
    ("user", "test-user"),
    ("metadata", {"trace": "1"}),
    ("store", True),
    ("service_tier", "auto"),
    ("safety_identifier", "abc123"),
    ("prompt_cache_key", "cache-key-1"),
    ("modalities", ["text"]),
    ("audio", {"voice": "alloy", "format": "wav"}),
    ("prediction", {"type": "content", "content": "hello"}),
]

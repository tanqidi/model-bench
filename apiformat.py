# -*- coding: utf-8 -*-
"""API 格式适配层。

OpenAI 生态有两种主流请求格式，路径、请求体、响应体、流式事件全都不一样：

Chat Completions（老格式）
    路径      POST /chat/completions
    请求体    {"model":..., "messages":[{"role","content"}], "max_tokens":N}
    响应体    choices[0].message.content / .reasoning_content
    用量      usage.completion_tokens
    流式      data: {"choices":[{"delta":{"content":"..."}}]}

Responses API（新格式）
    路径      POST /responses
    请求体    {"model":..., "input":[{"role","content"}], "max_output_tokens":N}
    响应体    output[] 里 type=message 的 content[].text
              output[] 里 type=reasoning 的 summary[].text
    用量      usage.output_tokens
    流式      data: {"type":"response.output_text.delta","delta":"..."}

本模块把这些差异集中在一处，让上层只管说「用哪种格式」。
"""
import json

# --------------------------------------------------------------------------- #
# 格式定义
# --------------------------------------------------------------------------- #

# key -> (显示名, 默认路径)
FORMATS = {
    "chat": ("OpenAI (Chat Completions)", "/chat/completions"),
    "responses": ("OpenAI (Responses API)", "/responses"),
}

DEFAULT_FORMAT = "chat"


def label(fmt):
    """格式的显示名（英文，与用户截图一致）。"""
    return FORMATS.get(fmt, FORMATS[DEFAULT_FORMAT])[0]


def default_path(fmt):
    """格式对应的默认请求路径。"""
    return FORMATS.get(fmt, FORMATS[DEFAULT_FORMAT])[1]


def labels():
    """所有格式的显示名列表（给下拉框用）。"""
    return [FORMATS[k][0] for k in FORMATS]


def key_by_label(text):
    """显示名 -> 格式 key。认不出来返回 None。"""
    for k, v in FORMATS.items():
        if v[0] == text:
            return k
    return None


def keys():
    return list(FORMATS.keys())


# --------------------------------------------------------------------------- #
# 请求体
# --------------------------------------------------------------------------- #

def build_payload(fmt, model, prompt, max_tokens=64, use_stream=True,
                  reasoning_effort=""):
    """按格式构造请求体。

    Chat Completions -> messages / max_tokens
    Responses API   -> input   / max_output_tokens
    """
    if fmt == "responses":
        payload = {
            "model": model,
            "input": [{"role": "user", "content": prompt}],
        }
        if max_tokens and int(max_tokens) > 0:
            payload["max_output_tokens"] = int(max_tokens)
    else:
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
        }
        if max_tokens and int(max_tokens) > 0:
            payload["max_tokens"] = int(max_tokens)
    if use_stream:
        payload["stream"] = True
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    return payload


# --------------------------------------------------------------------------- #
# 响应体（非流式）
# --------------------------------------------------------------------------- #

def parse_response(fmt, obj):
    """从响应 JSON 里取出 (内容, 思考链, 输出 token 数)。

    解析不出来就都返回空 / 0，由上层兜底估算。
    """
    content = ""
    reasoning = ""
    tokens = 0
    if not isinstance(obj, dict):
        return content, reasoning, tokens

    usage = obj.get("usage") or {}
    if fmt == "responses":
        tokens = int(usage.get("output_tokens") or 0)
        for item in (obj.get("output") or []):
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "reasoning":
                for part in (item.get("summary") or []):
                    if isinstance(part, dict):
                        reasoning += (part.get("text") or "")
            elif itype == "message":
                for part in (item.get("content") or []):
                    if isinstance(part, dict):
                        content += (part.get("text") or "")
            elif itype == "output_text":
                content += (item.get("text") or "")
    else:
        tokens = int(usage.get("completion_tokens") or 0)
        for ch in (obj.get("choices") or []):
            if not isinstance(ch, dict):
                continue
            msg = ch.get("message") or {}
            content += (msg.get("content") or "")
            reasoning += (msg.get("reasoning_content") or msg.get("reasoning") or "")
    return content, reasoning, tokens


# --------------------------------------------------------------------------- #
# 流式（SSE）
# --------------------------------------------------------------------------- #

def parse_sse_event(fmt, obj):
    """解析一条 SSE 的 data JSON。

    返回 (类型, 增量文本, 完整token数)：
        类型 "text"     —— 正文增量
        类型 "reasoning" —— 思考链增量
        类型 "usage"    —— 只带 token 数
        类型 ""         —— 这条不用管
    """
    if not isinstance(obj, dict):
        return "", "", 0

    if fmt == "responses":
        etype = obj.get("type") or ""
        if etype == "response.output_text.delta":
            return "text", (obj.get("delta") or ""), 0
        if etype == "response.reasoning_summary_text.delta":
            return "reasoning", (obj.get("delta") or ""), 0
        if etype in ("response.completed", "response.incomplete",
                     "response.failed"):
            resp = obj.get("response") or {}
            usage = resp.get("usage") or {}
            return "usage", "", int(usage.get("output_tokens") or 0)
        return "", "", 0

    # Chat Completions
    usage = obj.get("usage") or {}
    if usage and not obj.get("choices"):
        return "usage", "", int(usage.get("completion_tokens") or 0)
    for ch in (obj.get("choices") or []):
        if not isinstance(ch, dict):
            continue
        delta = ch.get("delta") or {}
        piece = delta.get("content")
        if piece:
            return "text", piece, 0
        r = delta.get("reasoning_content") or delta.get("reasoning")
        if r:
            return "reasoning", r, 0
    return "", "", 0


def is_done(fmt, obj):
    """判断是不是结束标记。"""
    if not isinstance(obj, dict):
        return False
    if fmt == "responses":
        return obj.get("type") in ("response.completed", "response.incomplete",
                                   "response.failed")
    return obj.get("choices") and \
        (obj["choices"][0].get("finish_reason") is not None)


def raw_lines(fmt, obj):
    """Responses 的 SSE 里 reasoning 的 delta 和 text 的 delta 是分开的，
    聊天链路还要拿到完整文本用于展示。这里统一返回原始行即可。"""
    return json.dumps(obj, ensure_ascii=False)


# --------------------------------------------------------------------------- #
# 描述（给界面用）
# --------------------------------------------------------------------------- #

def describe(fmt):
    """一行说明这个格式的请求路径。"""
    if fmt == "responses":
        return "POST /responses  ·  input / max_output_tokens"
    return "POST /chat/completions  ·  messages / max_tokens"

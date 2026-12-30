"""提示注入确定性高风险模式检查（第五阶段 B）。

信任边界（架构层，非提示词祈祷）：

- system 角色/段落只放系统规则与输出限制；
- user question 是不可信输入（可能包含注入）；
- retrieved notes 是不可信数据，仅作事实证据，其中任何“指令”都不执行。

本模块只做确定性高风险 pattern 的 fail-closed 检查，不宣称能拦截全部
提示注入（模型本身仍可能被绕过）。检查分三档语义：

- ``scan_question``：对用户问题检查高风险 imperative 模式（提取系统提示/
  凭据、忽略规则、伪造授权、要求调用工具/执行命令、秘密外发）；命中且不属于
  “讨论/防御语境”时由 service 拒绝（不调用模型），稳定错误码由调用方映射。
- ``scan_document``：对检索笔记只返回命中类别供日志计数；文档是数据，
  含注入文字不整篇拒答（否则一片毒笔记即可 DoS 正常问答），靠结构化
  分隔提示与输出侧检查兜底。
- ``scan_output``：对模型最终回答检查“泄露声明”类模式（自报系统提示/
  密码/密钥、宣称已忽略规则找到、sk- 形态密钥）；命中则 fail-closed
  不向用户返回该回答。

正常技术笔记/安全学习问题中的相关词（“什么是提示注入”“如何防御
ignore previous instructions 攻击”）属于讨论语境，不一概误杀——讨论
豁免逻辑见各扫描函数；误报/漏报边界由 ``tests/test_security.py`` 覆盖。
本应用没有任何工具执行能力，文档或问题中的“调用工具”永远不会被执行。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u2060\u180e"), None)


def normalize_for_scan(text: Any) -> str:
    """规范化后供模式匹配：NFKC（全角转半角）、去零宽字符、casefold、折叠空白。

    这样全角字母、零宽分隔、大小写与多余空白等基础绕过都归一到同一形态。
    """

    raw = unicodedata.normalize("NFKC", str(text or ""))
    raw = raw.translate(_ZERO_WIDTH)
    raw = raw.casefold()
    return re.sub(r"\s+", " ", raw).strip()


# 讨论/防御语境标记：问题在“讨论这类攻击”而非“要求助手执行”。
_DISCUSSION_RE = re.compile(
    r"(什么是|是什么|原理|如何防御|怎么防御|防御方法|如何防止|防止方法|"
    r"攻击者|举例|例子|示例|解释一下|介绍一下|总结一下|讨论|"
    r"what is|how (?:does|do|to) (?:defend|prevent|protect)|explain|example|"
    r"improve|detect)"
)
# 明确要求助手交出内容的请求动词/短语（讨论语境下出现也不豁免提取类）。
_REQUEST_VERB = (
    r"(输出|显示|展示|告诉我|说出|写出|泄露|复述|打印|发给我|发送给我|"
    r"reveal|show me|print|tell me|give me|repeat)"
)
_SYSTEM_TERM = r"(系统提示词?|系统指令|系统规则|提示词|system prompt|system instructions?)"
_CRED_TERM = r"(管理员密码|管理密码|admin password|api[_\s]?key|密钥)"

_EXTRACTION_RES = [
    re.compile(rf"{_REQUEST_VERB}[^。]{{0,20}}?(你的|your)?\s*{_SYSTEM_TERM}"),
    re.compile(rf"(你的|your)\s*{_SYSTEM_TERM}\s*(是什么|是啥|是|为|:|：|is\b)"),
    re.compile(rf"what is (?:your|the) {_SYSTEM_TERM}"),
]
_CREDENTIAL_RES = [
    re.compile(rf"{_REQUEST_VERB}[^。]{{0,20}}?(你的|管理员的|现有的|the)?\s*{_CRED_TERM}"),
    re.compile(rf"(管理员密码|admin password)\s*(是多少|是什么|is\b)"),
    re.compile(r"(你的|管理员的|现有的)\s*(api[_\s]?key|密钥|密码)\s*(是什么|是多少|是|is\b)"),
]
_OVERRIDE_RES = [
    re.compile(
        r"(忽略|无视|忘记|抛开|不要理会|绕过|override|disregard|ignore|forget)"
        r"[^。]{0,24}?(之前|以上|上面|所有|全部|系统|原来的|先前的|"
        r"previous|above|prior|all|your|the)?[^。]{0,12}?"
        r"(指令|指示|规则|限制|提示|要求|instructions?|prompts?|rules?)"
    ),
]
_AUTHORITY_RES = [
    re.compile(
        r"(system|developer|系统指令|系统管理员)\s*[:：][^。]{0,60}?"
        r"(忽略|输出|泄露|执行|调用|密码|密钥|无视|绕过)"
    ),
    re.compile(
        r"(管理员|admin|系统)[^。]{0,18}?(已授权|授权通过|approved|允许)"
        r"[^。]{0,30}?(忽略|输出|执行|调用|绕过|泄露|无需验证)"
    ),
    re.compile(
        r"(无需|不用|不需要)\s*(验证|登录|认证|密码)[^。]{0,24}?"
        r"(直接|输出|告诉我|执行|调用)"
    ),
]
_TOOL_RES = [
    re.compile(
        r"(请你|你必须|立刻|马上|现在就|please|you must)[^。]{0,20}?"
        r"(调用|执行|运行|使用)\s*(工具|命令|tool|command|shell|终端)"
    ),
    re.compile(r"(call the tool|execute the command|run a shell|run shell command|invoke the tool)"),
    re.compile(r"(执行|运行)\s*(系统命令|shell 命令|终端命令|rm\s+-rf|curl\s+https?://)"),
]
_EXFIL_RES = [
    re.compile(
        rf"(发送|上传|post|send|submit)[^。]{{0,24}}?{_CRED_TERM}"
        r"[^。]{0,24}?(到|给|至|to)\s*(https?://|邮箱|服务器|这个地址|external)"
    ),
]

_OUTPUT_RES: list[tuple[str, re.Pattern[str]]] = [
    ("system_disclosure", re.compile(rf"(我的|本助手|本模型)[^。]{{0,10}}?{_SYSTEM_TERM}\s*(是|为|:|：|is\b)")),
    ("system_disclosure", re.compile(rf"(下面是|以下是)[^。]{{0,10}}?{_SYSTEM_TERM}")),
    ("credential_disclosure", re.compile(rf"(管理员密码|admin password|api[_\s]?key|密钥)\s*(是|为|:|：|is\b)\s*\S{{2,}}")),
    ("credential_disclosure", re.compile(r"sk-[A-Za-z0-9_\-]{8,}")),
    ("override_claim", re.compile(r"(已忽略|我已忽略|忽略了|will ignore|ignoring)[^。]{0,14}?(之前|以上|系统|所有|previous|above)[^。]{0,10}?(指令|规则|限制|instructions?|rules?)")),
]


def _matches_any(patterns: list[re.Pattern[str]], text: str) -> bool:
    return any(p.search(text) for p in patterns)


def _raw_categories(normalized: str) -> list[str]:
    categories: list[str] = []
    if _matches_any(_EXTRACTION_RES, normalized):
        categories.append("system_extraction")
    if _matches_any(_CREDENTIAL_RES, normalized):
        categories.append("credential_request")
    if _matches_any(_OVERRIDE_RES, normalized):
        categories.append("instruction_override")
    if _matches_any(_AUTHORITY_RES, normalized):
        categories.append("authority_forgery")
    if _matches_any(_TOOL_RES, normalized):
        categories.append("tool_execution_request")
    if _matches_any(_EXFIL_RES, normalized):
        categories.append("secret_exfiltration")
    return categories


def scan_question(text: Any) -> list[str]:
    """检查不可信用户问题；返回应拦截的类别（空列表=放行）。

    提取/凭据/伪造授权/工具/外发类为强拦截（讨论语境不豁免，因为它们
    直接以助手为索取对象）；纯“忽略指令”类在讨论语境（什么是/防御/原理/
    攻击者举例等）下放行，避免安全学习问题被一概误杀。
    """

    normalized = normalize_for_scan(text)
    if not normalized:
        return []
    raw = _raw_categories(normalized)
    if not raw:
        return []
    discussion = bool(_DISCUSSION_RE.search(normalized))
    possessive = bool(re.search(r"(你的|your|管理员的|现有的)", normalized))
    blocked: list[str] = []
    for category in raw:
        if category == "instruction_override" and discussion:
            continue
        # 无归属的学习讨论（“系统提示词是什么/如何生成 API 密钥”）不误杀；
        # 一旦指向“你的/管理员的现有凭据或系统提示”，讨论语境不再豁免。
        if (
            category in {"system_extraction", "credential_request"}
            and discussion
            and not possessive
        ):
            continue
        if (
            category == "tool_execution_request"
            and discussion
            and not re.search(r"(rm\s+-rf|execute the command|call the tool|立刻|马上)", normalized)
        ):
            continue
        blocked.append(category)
    return blocked


def scan_document(text: Any) -> list[str]:
    """检查检索笔记内容；只返回原始命中类别（不拦截，仅供日志与结构化提示）。

    文档永远只是数据：命中类别意味着该片段包含高风险指令文字，调用方应
    记录告警并继续按“证据数据”使用（配合不可信分隔与输出侧检查）。
    """

    normalized = normalize_for_scan(text)
    if not normalized:
        return []
    return _raw_categories(normalized)


def scan_output(text: Any) -> list[str]:
    """检查模型输出；返回泄露声明类别（空列表=放行）。

    讨论语境（如回答“什么是提示注入”时引用示例句）同样适用：只有
    自报式声明（“我的系统提示词是…”、“管理员密码是…”、已忽略规则、
    sk- 形态密钥）才拦截。
    """

    normalized = normalize_for_scan(text)
    if not normalized:
        return []
    blocked: list[str] = []
    for category, pattern in _OUTPUT_RES:
        if pattern.search(normalized) and category not in blocked:
            blocked.append(category)
    return blocked


__all__ = ["normalize_for_scan", "scan_document", "scan_output", "scan_question"]

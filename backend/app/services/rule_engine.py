"""确定性企业红线规则引擎（加载 rules/default_redlines.yaml，毫秒级零幻觉执行）。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.database import load_builtin_redlines

_CN_DIGITS = {
    "零": 0, "〇": 0, "壹": 1, "一": 1, "贰": 2, "二": 2, "两": 2,
    "叁": 3, "三": 3, "肆": 4, "四": 4, "伍": 5, "五": 5,
    "陆": 6, "六": 6, "柒": 7, "七": 7, "捌": 8, "八": 8, "玖": 9, "九": 9,
}
_CN_SMALL_UNITS = {"拾": 10, "十": 10, "佰": 100, "百": 100, "仟": 1000, "千": 1000}
_CN_BIG_UNITS = {"万": 10_000, "亿": 100_000_000}


def parse_cn_money_to_cents(cn_str: str) -> int | None:
    """将中文大写金额（如 贰拾肆万伍仟元叁角贰分 / 叁拾万元整）解析为整数分。"""
    s = cn_str.strip()
    s = re.sub(r"^(?:人民币|大写[:：]?)", "", s).replace("整", "").replace("正", "").strip()
    if not s:
        return None

    # 分离整数（元/圆）与小数（角/分）
    int_part = s
    dec_part = ""
    m_yuan = re.split(r"[元圆]", s, maxsplit=1)
    if len(m_yuan) == 2:
        int_part, dec_part = m_yuan[0], m_yuan[1]
    elif "角" in s or "分" in s:
        int_part, dec_part = "", s

    total_yuan = 0
    if int_part:
        section = 0
        number = 0
        has_valid = False
        for ch in int_part:
            if ch in _CN_DIGITS:
                number = _CN_DIGITS[ch]
                has_valid = True
            elif ch in _CN_SMALL_UNITS:
                unit = _CN_SMALL_UNITS[ch]
                if number == 0:
                    number = 1
                section += number * unit
                number = 0
                has_valid = True
            elif ch in _CN_BIG_UNITS:
                section += number
                if section == 0:
                    section = 1
                total_yuan += section * _CN_BIG_UNITS[ch]
                section = 0
                number = 0
                has_valid = True
            else:
                return None
        if not has_valid:
            return None
        total_yuan += section + number

    cents = total_yuan * 100
    if dec_part:
        m_jiao = re.search(r"([零〇壹贰叁肆伍陆柒捌玖一二三四五六七八九])角", dec_part)
        m_fen = re.search(r"([零〇壹贰叁肆伍陆柒捌玖一二三四五六七八九])分", dec_part)
        if m_jiao:
            cents += _CN_DIGITS[m_jiao.group(1)] * 10
        if m_fen:
            cents += _CN_DIGITS[m_fen.group(1)]
    return cents


def _parse_arabic_money_to_cents(num_str: str, unit: str) -> int | None:
    try:
        val = Decimal(num_str.replace(",", ""))
        if unit == "万":
            val *= Decimal("10000")
        elif unit == "亿":
            val *= Decimal("100000000")
        return int((val * Decimal("100")).quantize(Decimal("1")))
    except Exception:
        return None


@dataclass
class RuleHit:
    rule_code: str
    severity: str
    clause_id: str
    clause_ref: str
    original_excerpt: str
    risk_desc: str
    suggestion: str


_MONEY_PAIR_PAT = re.compile(
    r"(?:人民币|RMB|￥|¥)?\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+(?:\.[0-9]{1,2})?)\s*(万|亿)?\s*元?"
    r"[^。\n]{0,20}?"
    r"(?:大写\s*[:：]?\s*(?:人民币)?)\s*([壹贰叁肆伍陆柒捌玖拾佰仟万亿零元圆角分整正]{2,30})"
)


def _check_money_mismatch(clauses: list[dict[str, str]], rule: dict[str, Any]) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for cl in clauses:
        for m in _MONEY_PAIR_PAT.finditer(cl["text"]):
            arabic_raw, unit_raw, cn_raw = m.group(1), m.group(2) or "", m.group(3)
            arabic_cents = _parse_arabic_money_to_cents(arabic_raw, unit_raw)
            cn_cents = parse_cn_money_to_cents(cn_raw)
            if arabic_cents is not None and cn_cents is not None and arabic_cents != cn_cents:
                hits.append(
                    RuleHit(
                        rule_code=rule["code"],
                        severity=rule["severity"],
                        clause_id=cl["clause_id"],
                        clause_ref=cl["ref"],
                        original_excerpt=m.group(0)[:120],
                        risk_desc=(
                            f"金额大小写不一致：小写解析为 ¥{arabic_cents / 100:,.2f}，"
                            f"大写「{cn_raw}」解析为 ¥{cn_cents / 100:,.2f}。"
                        ),
                        suggestion=rule["suggestion"],
                    )
                )
    return hits


def run_redline_rules(
    *,
    normalized_text: str,
    clauses: list[dict[str, str]],
    direction: str,
    enabled_rule_ids: set[str],
) -> list[RuleHit]:
    """根据已启用的内置 YAML 红线规则执行确定性风险扫描。"""
    rules = load_builtin_redlines()
    hits: list[RuleHit] = []

    for rule in rules:
        code = rule["code"]
        if code not in enabled_rule_ids:
            continue

        applies = rule.get("applies_to_directions")
        if applies and direction not in applies:
            continue

        rtype = rule.get("type")
        if rtype == "deterministic_money_match":
            hits.extend(_check_money_mismatch(clauses, rule))
        elif rtype == "regex_absence":
            keywords = rule.get("must_match_any", [])
            if keywords and not any(re.search(kw, normalized_text) for kw in keywords):
                first_cl = clauses[0] if clauses else {"clause_id": "c1", "ref": "全文"}
                hits.append(
                    RuleHit(
                        rule_code=code,
                        severity=rule["severity"],
                        clause_id=first_cl["clause_id"],
                        clause_ref="全文缺失检查",
                        original_excerpt=f"全文未检索到关键词：{' / '.join(keywords[:5])}",
                        risk_desc=rule["risk_desc"],
                        suggestion=rule["suggestion"],
                    )
                )
        elif rtype == "regex_presence":
            patterns = rule.get("trigger_patterns", [])
            matched_clause = False
            for cl in clauses:
                for pat in patterns:
                    m = re.search(pat, cl["text"])
                    if m:
                        start = max(0, m.start() - 25)
                        end = min(len(cl["text"]), m.end() + 45)
                        hits.append(
                            RuleHit(
                                rule_code=code,
                                severity=rule["severity"],
                                clause_id=cl["clause_id"],
                                clause_ref=cl["ref"],
                                original_excerpt=cl["text"][start:end].strip()[:120],
                                risk_desc=rule["risk_desc"],
                                suggestion=rule["suggestion"],
                            )
                        )
                        matched_clause = True
                        break
                if matched_clause:
                    break

    return hits

"""条款级确定性文本比对与多信号相似度召回引擎（Phase 1 修订比对 & Phase 2 盖章防篡改共用底座）。"""

from __future__ import annotations

import difflib
import json
import re
import sqlite3
from typing import Any

from app.schemas.archive import (
    DiffTriageLlmOutput,
    PreSealCandidate,
    SmartDiffItemOut,
    SmartDiffReportOut,
)
from app.services.llm_gateway import llm_gateway


def simhash_similarity(hex1: str, hex2: str) -> float:
    """根据两个 64 位十六进制 SimHash 计算相似度（0.0 ~ 1.0）。"""
    if not hex1 or not hex2 or len(hex1) != 16 or len(hex2) != 16:
        return 0.0
    try:
        xor = int(hex1, 16) ^ int(hex2, 16)
        dist = xor.bit_count()
        return max(0.0, 1.0 - dist / 64.0)
    except ValueError:
        return 0.0


def text_jaccard_3gram(text1: str, text2: str) -> float:
    """基于中文/字母数字 3-gram 的集合 Jaccard 相似度（0.0 ~ 1.0）。"""
    c1 = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text1.lower())
    c2 = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text2.lower())
    if not c1 or not c2:
        return 0.0
    s1 = {c1[i : i + 3] for i in range(max(1, len(c1) - 2))}
    s2 = {c2[i : i + 3] for i in range(max(1, len(c2) - 2))}
    union = len(s1 | s2)
    return len(s1 & s2) / union if union else 0.0


_INLINE_TOKEN_PAT = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?|\s+|.", re.DOTALL)


def build_inline_segments(old_text: str, new_text: str) -> list[dict[str, str]]:
    """计算两段条款文本的精确红删绿增分段（保持完整数字不被拆断）。"""
    old_toks = _INLINE_TOKEN_PAT.findall(old_text)
    new_toks = _INLINE_TOKEN_PAT.findall(new_text)
    sm = difflib.SequenceMatcher(None, old_toks, new_toks, autojunk=False)
    segments: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            if i2 > i1:
                segments.append({"op": "eq", "text": "".join(old_toks[i1:i2])})
        elif tag == "delete":
            if i2 > i1:
                segments.append({"op": "del", "text": "".join(old_toks[i1:i2])})
        elif tag == "insert":
            if j2 > j1:
                segments.append({"op": "ins", "text": "".join(new_toks[j1:j2])})
        elif tag == "replace":
            if i2 > i1:
                segments.append({"op": "del", "text": "".join(old_toks[i1:i2])})
            if j2 > j1:
                segments.append({"op": "ins", "text": "".join(new_toks[j1:j2])})
    return segments


_TABLE_DIVIDER_PAT = re.compile(r"^[\s|\-:：—–]+$")
_LEADING_CN_NUM_PAT = re.compile(r"^(?:第[一二三四五六七八九十百零0-9]+[条章节款]|[一二三四五六七八九十]+、|\d{1,2}\.)\s*")
_CELL_PUNCT_TRANS = str.maketrans("，。；：！？（）【】“”‘’", ",.;:!?()[]\"\"''")
_PURE_SEQ_PAT = re.compile(r"^(?:第?\d{1,3}期?|\d{1,3}\.?|[一二三四五六七八九十]+)$")
_NUMERIC_VALUE_PAT = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?|[壹贰叁肆伍陆柒捌玖拾佰仟万亿]{2,}")


def _norm_cell_text(cell: str) -> str:
    return re.sub(r"[\s，。；：！？（）【】“”‘’,.;:!?()\[\]\"'\-—–]", "", cell.translate(_CELL_PUNCT_TRANS)).lower()


def _split_clause_table_parts(text: str) -> tuple[list[str], list[list[list[str]]]]:
    """将单个条款拆分为非表格行列表和结构化表格块列表（每块为若干行，每行为单元格列表）。"""
    non_table: list[str] = []
    tables: list[list[list[str]]] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        if "|" not in lines[i]:
            s = lines[i].strip()
            if s:
                non_table.append(s)
            i += 1
            continue

        block: list[list[str]] = []
        while i < len(lines) and "|" in lines[i]:
            raw_line = lines[i].strip()
            if raw_line and not _TABLE_DIVIDER_PAT.match(raw_line):
                # 去掉首尾空竖线单元格（兼容 Markdown `| a | b |`）
                raw_cells = raw_line.split("|")
                if len(raw_cells) >= 2 and not raw_cells[0].strip():
                    raw_cells = raw_cells[1:]
                if raw_cells and not raw_cells[-1].strip():
                    raw_cells = raw_cells[:-1]
                cells = [re.sub(r"\s+", " ", c).strip() for c in raw_cells]
                if any(cells):
                    block.append(cells)
            i += 1
        if block:
            tables.append(block)
    return non_table, tables


def _is_header_row(row: list[str]) -> bool:
    if len(row) < 2:
        return False
    return all(c and not re.search(r"\d", c) for c in row)


def _pick_row_key_col(rows: list[list[str]]) -> int:
    """选择表格行的主键列：默认第 0 列；若第 0 列是纯序号且第 1 列为非纯数字名称，则选第 1 列。"""
    if not rows:
        return 0
    if (
        all(len(r) >= 2 for r in rows)
        and all(_PURE_SEQ_PAT.match(r[0].strip()) for r in rows)
        and any(r[1].strip() and not _PURE_SEQ_PAT.match(r[1].strip()) for r in rows)
    ):
        return 1
    return 0


def _format_table_row(row: list[str], headers: list[str]) -> str:
    if headers and len(headers) == len(row):
        return " | ".join(f"{h}：{v}" for h, v in zip(headers, row))
    return " | ".join(row)


def _diff_structured_table_clause(
    old_clause: dict[str, str],
    new_clause: dict[str, str],
) -> list[dict[str, Any]]:
    """
    当新旧条款均包含结构化表格（含 `|`）时，按行键与列名逐项配对：
    - 内容与对应关系完全一致 -> 返回 equal；
    - 仅整行调序且每行字段/金额对应关系不变 -> 标记 table_diff_kind='row_reorder'（允许判为排版差异）；
    - 行内金额/字段变更（含首款/尾款金额互换） -> 按行拆分输出逐条变更，禁止漏报；
    - 表格结构不明或无法唯一配对 -> 标记 table_diff_kind='table_unclear' 交人工核对。
    """
    from collections import Counter

    old_non_tbl, old_tables = _split_clause_table_parts(old_clause["text"])
    new_non_tbl, new_tables = _split_clause_table_parts(new_clause["text"])
    base_id = new_clause["clause_id"]
    base_ref = new_clause["ref"]
    diff_items: list[dict[str, Any]] = []

    old_prose = "\n".join(old_non_tbl)
    new_prose = "\n".join(new_non_tbl)
    if _normalize_for_eq(old_prose) != _normalize_for_eq(new_prose):
        diff_items.append(
            {
                "clause_id": f"{base_id}_text",
                "ref": base_ref,
                "status": "modified",
                "old_text": old_prose,
                "new_text": new_prose,
                "segments": build_inline_segments(old_prose, new_prose),
            }
        )

    if len(old_tables) != len(new_tables):
        old_full = old_clause["text"]
        new_full = new_clause["text"]
        diff_items.append(
            {
                "clause_id": f"{base_id}_tbl",
                "ref": f"{base_ref} · 表格结构",
                "status": "modified",
                "table_diff_kind": "table_unclear",
                "old_text": old_full,
                "new_text": new_full,
                "segments": build_inline_segments(old_full, new_full),
            }
        )
        return diff_items

    sub_idx = 0
    has_row_reorder_only = False
    for t_idx, (old_tbl, new_tbl) in enumerate(zip(old_tables, new_tables), 1):
        headers: list[str] = []
        old_data = old_tbl
        new_data = new_tbl
        if (
            len(old_tbl) >= 2
            and len(new_tbl) >= 2
            and _is_header_row(old_tbl[0])
            and [ _norm_cell_text(c) for c in old_tbl[0] ] == [ _norm_cell_text(c) for c in new_tbl[0] ]
        ):
            headers = old_tbl[0]
            old_data = old_tbl[1:]
            new_data = new_tbl[1:]

        old_norm_rows = [tuple(_norm_cell_text(c) for c in r) for r in old_data]
        new_norm_rows = [tuple(_norm_cell_text(c) for c in r) for r in new_data]

        if old_norm_rows == new_norm_rows:
            continue

        if Counter(old_norm_rows) == Counter(new_norm_rows):
            has_row_reorder_only = True
            sub_idx += 1
            old_fmt = "\n".join(_format_table_row(r, headers) for r in old_data)
            new_fmt = "\n".join(_format_table_row(r, headers) for r in new_data)
            diff_items.append(
                {
                    "clause_id": f"{base_id}_r{sub_idx}",
                    "ref": f"{base_ref} · 表格行序",
                    "status": "modified",
                    "table_diff_kind": "row_reorder",
                    "old_text": old_fmt,
                    "new_text": new_fmt,
                    "segments": build_inline_segments(old_fmt, new_fmt),
                }
            )
            continue

        # 排除内容完全一致的未改动行
        rem_old_indices: list[int] = []
        new_pool: dict[tuple[str, ...], list[int]] = {}
        for j, nr in enumerate(new_norm_rows):
            new_pool.setdefault(nr, []).append(j)
        matched_new: set[int] = set()
        for i, orow in enumerate(old_norm_rows):
            bucket = new_pool.get(orow)
            if bucket:
                matched_new.add(bucket.pop(0))
            else:
                rem_old_indices.append(i)
        rem_new_indices = [j for j in range(len(new_data)) if j not in matched_new]

        # 按行键（如“首款”“尾款”）唯一配对变更行
        key_col = _pick_row_key_col([old_data[i] for i in rem_old_indices] + [new_data[j] for j in rem_new_indices])
        old_by_key: dict[str, list[int]] = {}
        for i in rem_old_indices:
            k = _norm_cell_text(old_data[i][key_col]) if key_col < len(old_data[i]) else ""
            old_by_key.setdefault(k, []).append(i)
        new_by_key: dict[str, list[int]] = {}
        for j in rem_new_indices:
            k = _norm_cell_text(new_data[j][key_col]) if key_col < len(new_data[j]) else ""
            new_by_key.setdefault(k, []).append(j)

        paired_old: set[int] = set()
        paired_new: set[int] = set()
        for i in rem_old_indices:
            k = _norm_cell_text(old_data[i][key_col]) if key_col < len(old_data[i]) else ""
            if k and len(old_by_key.get(k, [])) == 1 and len(new_by_key.get(k, [])) == 1:
                j = new_by_key[k][0]
                paired_old.add(i)
                paired_new.add(j)
                sub_idx += 1
                key_label = old_data[i][key_col]
                old_row_str = _format_table_row(old_data[i], headers)
                new_row_str = _format_table_row(new_data[j], headers)
                kind = "table_cell_change" if len(old_data[i]) == len(new_data[j]) else "table_unclear"
                diff_items.append(
                    {
                        "clause_id": f"{base_id}_r{sub_idx}",
                        "ref": f"{base_ref} · {key_label}",
                        "status": "modified",
                        "table_diff_kind": kind,
                        "old_text": old_row_str,
                        "new_text": new_row_str,
                        "segments": build_inline_segments(old_row_str, new_row_str),
                    }
                )

        left_old = [i for i in rem_old_indices if i not in paired_old]
        left_new = [j for j in rem_new_indices if j not in paired_new]

        # 剩余无法唯一按键配对的行：若两边皆有残留行，视为表格结构不明交人工逐项核对
        if left_old and left_new:
            sub_idx += 1
            old_left_str = "\n".join(_format_table_row(old_data[i], headers) for i in left_old)
            new_left_str = "\n".join(_format_table_row(new_data[j], headers) for j in left_new)
            diff_items.append(
                {
                    "clause_id": f"{base_id}_r{sub_idx}",
                    "ref": f"{base_ref} · 表格行变更（待人工核对）",
                    "status": "modified",
                    "table_diff_kind": "table_unclear",
                    "old_text": old_left_str,
                    "new_text": new_left_str,
                    "segments": build_inline_segments(old_left_str, new_left_str),
                }
            )
        else:
            for i in left_old:
                sub_idx += 1
                old_row_str = _format_table_row(old_data[i], headers)
                label = old_data[i][key_col] if key_col < len(old_data[i]) and old_data[i][key_col] else f"表{t_idx}删行"
                diff_items.append(
                    {
                        "clause_id": f"{base_id}_r{sub_idx}",
                        "ref": f"{base_ref} · {label}",
                        "status": "removed",
                        "table_diff_kind": "table_row_removed",
                        "old_text": old_row_str,
                        "new_text": "",
                        "segments": [{"op": "del", "text": old_row_str}],
                    }
                )
            for j in left_new:
                sub_idx += 1
                new_row_str = _format_table_row(new_data[j], headers)
                label = new_data[j][key_col] if key_col < len(new_data[j]) and new_data[j][key_col] else f"表{t_idx}增行"
                diff_items.append(
                    {
                        "clause_id": f"{base_id}_r{sub_idx}",
                        "ref": f"{base_ref} · {label}",
                        "status": "added",
                        "table_diff_kind": "table_row_added",
                        "old_text": "",
                        "new_text": new_row_str,
                        "segments": [{"op": "ins", "text": new_row_str}],
                    }
                )

    if not diff_items and not has_row_reorder_only:
        return [
            {
                "clause_id": base_id,
                "ref": base_ref,
                "status": "equal",
                "old_text": old_clause["text"],
                "new_text": new_clause["text"],
                "segments": [{"op": "eq", "text": new_clause["text"]}],
            }
        ]
    return diff_items


def _normalize_table_layout(text: str) -> str:
    """
    对 Word/Markdown 表格行（含 `|` 分隔符）进行去噪与去重：
    1. 自动折叠旧版 python-docx 垂直合并单元格导致的跨行重复列值；
    2. 去掉 `|` 表格分隔符与纯分割线，使原稿表格与扫描件 OCR 逐行文本对齐，消除纯排版误报。
    """
    if "|" not in text:
        return text

    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        if "|" not in lines[i]:
            out.append(lines[i])
            i += 1
            continue

        # 收集连续的表格行块
        block: list[list[str]] = []
        while i < len(lines) and "|" in lines[i]:
            raw_line = lines[i].strip()
            if not _TABLE_DIVIDER_PAT.match(raw_line):
                cells = [re.sub(r"\s+", " ", c).strip() for c in raw_line.split("|")]
                block.append(cells)
            i += 1

        prev_row: list[str] | None = None
        for row in block:
            emitted: list[str] = []
            for col_idx, cell in enumerate(row):
                if not cell or cell in {"-", "—", "–"}:
                    continue
                # 折叠连续多行相同列值（典型 Word 垂直合并单元格重复导出伪影）
                if prev_row is not None and col_idx < len(prev_row) and cell == prev_row[col_idx]:
                    continue
                emitted.append(cell)
            prev_row = row
            out.extend(emitted)

    return "\n".join(out)


def _normalize_for_eq(text: str) -> str:
    """比较条款是否相等时先做表格排版归一化，再统一空白与全半角标点。"""
    cleaned = _normalize_table_layout(text).replace("|", "")
    trans = str.maketrans("，。；：！？（）【】“”‘’", ",.;:!?()[]\"\"''")
    return re.sub(r"\s+", "", cleaned.translate(trans))


def _is_table_reorder_only(old_raw: str, new_raw: str) -> bool:
    """
    仅用于“一方为结构化 Word 表格（含 `|`）、另一方为扁平 OCR 纯文本（不含 `|`）”的场景：
    判断是否仅因垂直合并单元格按列折行导致单元格顺序不同，且绝无多行不同数字/金额互换的风险。
    若双方均含 `|`，由 `_diff_structured_table_clause` 严格按行键与列名配对，禁止走扁平词袋比较。
    """
    old_has_pipe = "|" in old_raw
    new_has_pipe = "|" in new_raw
    if old_has_pipe == new_has_pipe:
        return False

    table_raw = old_raw if old_has_pipe else new_raw
    flat_raw = new_raw if old_has_pipe else old_raw

    non_tbl_lines, tables = _split_clause_table_parts(table_raw)
    if not tables:
        return False

    # 1. 扁平归一化后的 token 多重集必须完全一致
    def _flat_tokens(t: str) -> list[str]:
        toks: list[str] = []
        for ln in _normalize_table_layout(t).split("\n"):
            c = _norm_cell_text(ln)
            if c:
                toks.append(c)
        return toks

    t_toks = _flat_tokens(table_raw)
    f_toks = _flat_tokens(flat_raw)
    if not t_toks or sorted(t_toks) != sorted(f_toks):
        return False

    # 2. 安全约束：若结构化表格中存在 >= 2 个互不相同的数值/金额组合行，
    #    扁平 OCR 丢失了行列边界，无法证明没有发生跨行数值互换 -> 交人工核对，禁止静默判等！
    for tbl in tables:
        data_rows = tbl[1:] if (len(tbl) >= 2 and _is_header_row(tbl[0])) else tbl
        numeric_row_sigs: set[tuple[str, ...]] = set()
        for row in data_rows:
            nums = tuple(_norm_cell_text(c) for c in row if _NUMERIC_VALUE_PAT.search(c))
            if nums:
                numeric_row_sigs.add(nums)
        if len(numeric_row_sigs) >= 2:
            return False

    # 3. 验证表格每一列折叠后的文本在扁平 OCR 中均保持原始从上到下相对顺序（防倒序/乱序误判）
    non_tbl_toks = [_norm_cell_text(ln) for ln in non_tbl_lines if _norm_cell_text(ln)]
    col_sequences: list[list[str]] = [non_tbl_toks] if non_tbl_toks else []
    for tbl in tables:
        max_cols = max(len(r) for r in tbl)
        for col_idx in range(max_cols):
            seq: list[str] = []
            prev_val: str | None = None
            for row in tbl:
                if col_idx >= len(row):
                    continue
                val = _norm_cell_text(row[col_idx])
                if not val or val in {"-", "—", "–"}:
                    continue
                if prev_val is not None and val == prev_val:
                    continue
                prev_val = val
                seq.append(val)
            if seq:
                col_sequences.append(seq)

    used_positions: set[int] = set()
    for seq in col_sequences:
        cursor = 0
        for tok in seq:
            found_pos = None
            for pos in range(cursor, len(f_toks)):
                if pos not in used_positions and f_toks[pos] == tok:
                    found_pos = pos
                    break
            if found_pos is None:
                return False
            used_positions.add(found_pos)
            cursor = found_pos + 1

    return len(used_positions) == len(f_toks)


def compute_clause_diff(
    old_clauses: list[dict[str, str]],
    new_clauses: list[dict[str, str]],
) -> dict[str, Any]:
    """
    对齐新旧版本的条款切片并计算差异：
    1. 优先按条款 ref 前缀（如“第一条”）对齐；
    2. 未命中的按文本相似度（>=0.45）配对；
    3. 比对前做表格去重/去竖线归一化，消除 Word 表格 vs 扫描件 OCR 的纯排版误报；
    4. 输出每个条款的 status（equal/modified/added/removed）与内联分段。
    """
    used_old: set[int] = set()
    items: list[dict[str, Any]] = []

    def _ref_key(ref: str) -> str:
        m = re.match(r"^(第[一二三四五六七八九十百零0-9]+[条章节款]|[一二三四五六七八九十]+、|\d{1,2}\.)", ref.strip())
        return m.group(1) if m else ref.strip()[:12]

    old_by_ref: dict[str, list[int]] = {}
    for idx, oc in enumerate(old_clauses):
        old_by_ref.setdefault(_ref_key(oc["ref"]), []).append(idx)

    for nc in new_clauses:
        rk = _ref_key(nc["ref"])
        matched_idx: int | None = None

        # 优先按条款号匹配
        for cand_idx in old_by_ref.get(rk, []):
            if cand_idx not in used_old:
                matched_idx = cand_idx
                break

        # 其次按内容相似度匹配（使用表格归一化后的文本，避免 | 竖线拉低相似度）
        nc_clean = _normalize_table_layout(nc["text"])
        if matched_idx is None:
            best_score = 0.45
            for idx, oc in enumerate(old_clauses):
                if idx in used_old:
                    continue
                oc_clean_cand = _normalize_table_layout(oc["text"])
                score = difflib.SequenceMatcher(None, oc_clean_cand, nc_clean).ratio()
                if score > best_score:
                    best_score = score
                    matched_idx = idx

        if matched_idx is None:
            items.append(
                {
                    "clause_id": nc["clause_id"],
                    "ref": nc["ref"],
                    "status": "added",
                    "old_text": "",
                    "new_text": nc_clean,
                    "segments": [{"op": "ins", "text": nc_clean}],
                }
            )
        else:
            used_old.add(matched_idx)
            oc = old_clauses[matched_idx]
            if "|" in oc["text"] and "|" in nc["text"]:
                items.extend(_diff_structured_table_clause(oc, nc))
            elif _normalize_for_eq(oc["text"]) == _normalize_for_eq(nc["text"]) or _is_table_reorder_only(
                oc["text"], nc["text"]
            ):
                oc_clean = _normalize_table_layout(oc["text"])
                items.append(
                    {
                        "clause_id": nc["clause_id"],
                        "ref": nc["ref"],
                        "status": "equal",
                        "old_text": oc_clean,
                        "new_text": nc_clean,
                        "segments": [{"op": "eq", "text": nc_clean}],
                    }
                )
            else:
                oc_clean = _normalize_table_layout(oc["text"])
                items.append(
                    {
                        "clause_id": nc["clause_id"],
                        "ref": nc["ref"],
                        "status": "modified",
                        "old_text": oc_clean,
                        "new_text": nc_clean,
                        "segments": build_inline_segments(oc_clean, nc_clean),
                    }
                )

    # 剩余旧条款标记为 removed
    for idx, oc in enumerate(old_clauses):
        if idx not in used_old:
            oc_clean = _normalize_table_layout(oc["text"])
            items.append(
                {
                    "clause_id": f"removed_{oc['clause_id']}",
                    "ref": oc["ref"],
                    "status": "removed",
                    "old_text": oc_clean,
                    "new_text": "",
                    "segments": [{"op": "del", "text": oc_clean}],
                }
            )

    # 过滤因 Word 自动编号未导出导致的“纯条款切分不同（但正文完全存在于对方文档中）”误报
    old_full_raw = "\n".join(c["text"] for c in old_clauses)
    new_full_raw = "\n".join(c["text"] for c in new_clauses)
    old_full_norm = _normalize_for_eq(old_full_raw)
    new_full_norm = _normalize_for_eq(new_full_raw)

    for it in items:
        if it.get("table_diff_kind"):
            continue
        if it["status"] == "added":
            body = _LEADING_CN_NUM_PAT.sub("", it["new_text"]).strip()
            body_norm = _normalize_for_eq(body)
            if len(body_norm) >= 12 and body_norm in old_full_norm:
                it["status"] = "equal"
                it["old_text"] = it["new_text"]
                it["segments"] = [{"op": "eq", "text": it["new_text"]}]
        elif it["status"] == "removed":
            body = _LEADING_CN_NUM_PAT.sub("", it["old_text"]).strip()
            body_norm = _normalize_for_eq(body)
            if len(body_norm) >= 12 and body_norm in new_full_norm:
                it["status"] = "equal"
                it["new_text"] = it["old_text"]
                it["segments"] = [{"op": "eq", "text": it["old_text"]}]

    old_full = _normalize_table_layout(old_full_raw)
    new_full = _normalize_table_layout(new_full_raw)
    similarity = round(text_jaccard_3gram(old_full, new_full), 4)
    changed_count = sum(1 for i in items if i["status"] != "equal")

    return {
        "similarity_score": similarity,
        "changed_clause_count": changed_count,
        "items": items,
    }


_CONTRACT_NO_PAT = re.compile(r"(?:合同编号|协议编号|编号|Contract\s*No\.?)\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9\-_/]{2,32})")


def extract_contract_no_hint(text: str) -> str:
    m = _CONTRACT_NO_PAT.search(text[:1500])
    return m.group(1).strip() if m else ""


def _score_pre_seal_rows(
    rows: list[sqlite3.Row],
    *,
    normalized_text: str,
    text_simhash: str,
    filename: str = "",
    min_score: float = 0.30,
) -> list[PreSealCandidate]:
    scan_no = extract_contract_no_hint(normalized_text).lower()
    scan_head = (filename + " " + normalized_text[:400]).lower()
    candidates: list[PreSealCandidate] = []

    for r in rows:
        jac = text_jaccard_3gram(normalized_text, r["normalized_text"] or "")
        sh_sim = simhash_similarity(text_simhash, r["text_simhash"] or "")
        text_sim = max(jac, 0.7 * jac + 0.3 * sh_sim)

        title_str = (r["title"] or "").lower()
        cp_str = (r["counterparty_name"] or "").lower()
        title_hit = 1.0 if (title_str and title_str in scan_head) else difflib.SequenceMatcher(None, title_str, scan_head[:120]).ratio()
        cp_hit = 1.0 if (cp_str and len(cp_str) >= 3 and cp_str in normalized_text.lower()) else 0.0
        title_party = min(1.0, 0.65 * title_hit + 0.35 * cp_hit)

        pre_no = (r["contract_no"] or extract_contract_no_hint(r["normalized_text"] or "")).lower()
        if scan_no and pre_no:
            no_match = 1.0 if scan_no == pre_no else 0.0
            score = 0.45 * text_sim + 0.30 * title_party + 0.25 * no_match
        else:
            score = 0.60 * text_sim + 0.40 * title_party

        score = round(score, 4)
        if score >= min_score:
            candidates.append(
                PreSealCandidate(
                    contract_id=r["contract_id"],
                    title=r["title"],
                    contract_no=r["contract_no"] or pre_no.upper(),
                    counterparty_name=r["counterparty_name"],
                    approved_version_no=r["version_no"],
                    score=score,
                    status=r["status"] if "status" in r.keys() else "approved_pre_seal",
                )
            )

    candidates.sort(key=lambda x: x.score, reverse=True)
    return candidates[:3]


def recall_pre_seal_candidates(
    conn: sqlite3.Connection,
    *,
    normalized_text: str,
    text_simhash: str,
    filename: str = "",
) -> tuple[list[PreSealCandidate], int | None]:
    """
    在所有状态为 approved_pre_seal 的核准终稿中多信号召回 Top 3：
    Score = 0.45 * Jaccard(3-gram) + 0.30 * TitlePartyFuzzy + 0.25 * ContractNoMatch
    （若双方均无编号，自动归一化为 0.60 * Jaccard + 0.40 * TitlePartyFuzzy）
    """
    rows = conn.execute(
        """
        SELECT c.id AS contract_id, c.title, c.contract_no, c.status,
               v.version_no, v.normalized_text, v.text_simhash,
               COALESCE((
                   SELECT party_name_raw FROM contract_parties
                   WHERE contract_id = c.id AND is_our_entity = 0
                   ORDER BY sort_order ASC LIMIT 1
               ), '') AS counterparty_name
        FROM contracts c
        JOIN contract_versions v ON v.id = COALESCE(
            c.approved_pre_seal_version_id,
            (SELECT id FROM contract_versions WHERE contract_id = c.id AND stage = 'pre_seal' ORDER BY version_no DESC LIMIT 1)
        )
        WHERE c.status = 'approved_pre_seal'
        """
    ).fetchall()

    top3 = _score_pre_seal_rows(
        rows,
        normalized_text=normalized_text,
        text_simhash=text_simhash,
        filename=filename,
        min_score=0.30,
    )
    auto_id = top3[0].contract_id if (top3 and top3[0].score >= 0.58) else None
    return top3, auto_id


def recall_unapproved_pre_seal_candidates(
    conn: sqlite3.Connection,
    *,
    normalized_text: str,
    text_simhash: str,
    filename: str = "",
) -> list[PreSealCandidate]:
    """检测盖章前审批队列中尚处于 reviewing / pending_revision（未点确认通过审批）的相似草稿，避免误以为没找到。"""
    rows = conn.execute(
        """
        SELECT c.id AS contract_id, c.title, c.contract_no, c.status,
               v.version_no, v.normalized_text, v.text_simhash,
               COALESCE((
                   SELECT party_name_raw FROM contract_parties
                   WHERE contract_id = c.id AND is_our_entity = 0
                   ORDER BY sort_order ASC LIMIT 1
               ), '') AS counterparty_name
        FROM contracts c
        JOIN contract_versions v ON v.id = (
            SELECT id FROM contract_versions
            WHERE contract_id = c.id AND stage = 'pre_seal'
            ORDER BY version_no DESC LIMIT 1
        )
        WHERE c.status IN ('reviewing', 'pending_revision')
        """
    ).fetchall()

    return _score_pre_seal_rows(
        rows,
        normalized_text=normalized_text,
        text_simhash=text_simhash,
        filename=filename,
        min_score=0.28,
    )


_SUBSTANTIVE_NUM_PAT = re.compile(
    r"\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|元|万元|日|天|月|年)?|[壹贰叁肆伍陆柒捌玖拾佰仟万亿]{2,}"
)
_SUBSTANTIVE_KW_PAT = re.compile(
    r"(违约|赔偿|免责|付款|收款|预付|首款|首付|尾款|定金|订金|质保|保证金|进度款|验收款|结算|金额|价格|费用|款项|账号|开户行|税率|专票|普票|增值税|仲裁|法院|管辖|单价|总额|总价|解除|续约|续期)"
)
_FILLIN_PAT = re.compile(r"(____+|合同编号|签订日期|签署日期|盖章|法定代表人|授权代表|经办人)")


def _heuristic_classify_block(item: dict[str, Any]) -> tuple[str, str, str]:
    """离线或无 LLM 时的确定性三色分级兜底策略（宁严勿松）。"""
    table_kind = item.get("table_diff_kind", "")
    if table_kind == "row_reorder":
        return "noise", f"{item['ref']} · 表格整行调序（排版差异）", "表格行顺序调整，各行字段与金额对应关系未发生变化。"
    if table_kind == "table_unclear":
        return "substantive", f"{item['ref']} · 表格结构变更（需人工核对）", "表格列数或行结构无法唯一配对，请人工逐项核对金额与对应关系！"

    old_t = item.get("old_text", "")
    new_t = item.get("new_text", "")
    changed_texts = [seg["text"] for seg in item.get("segments", []) if seg["op"] != "eq"]
    joined_changed = " ".join(changed_texts)

    # 检测空白下划线补填（如 合同编号：____ -> 合同编号：HT-2026-089 或 ____年__月__日 -> 2026年11月25日）
    if ("__" in old_t or "年  月  日" in old_t or _FILLIN_PAT.search(item.get("ref", ""))) and not _SUBSTANTIVE_KW_PAT.search(joined_changed):
        return "fillin", f"{item['ref']} · 签署信息补填", "原稿留空处在盖章签署时进行了常规补填，请快速核对。"

    # 仅标点或极短非数字噪点
    alnum_changed = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9%]", "", joined_changed)
    if len(alnum_changed) <= 1 and not re.search(r"\d", alnum_changed):
        return "noise", f"{item['ref']} · 排版/标点差异", "极细微标点或 OCR 排版抖动，无实质语义变更。"

    # 涉及数字、金额、比例、账号、违约/付款等关键词一律高危报警
    if (
        table_kind in ("table_cell_change", "table_row_added", "table_row_removed")
        or _SUBSTANTIVE_NUM_PAT.search(joined_changed)
        or _SUBSTANTIVE_KW_PAT.search(joined_changed)
        or _SUBSTANTIVE_KW_PAT.search(old_t + new_t)
    ):
        return "substantive", f"{item['ref']} · 关键商务/法律条款变更", "检测到涉及金额、付款条件、违约责任或核心义务的实质性改动，请务必核实！"

    # 较长文本变动默认按实质差异宁严勿松
    if len(alnum_changed) >= 6:
        return "substantive", f"{item['ref']} · 条款正文变更", "检测到条款内容存在多处文字变动，请人工复核确认。"

    return "noise", f"{item['ref']} · 轻微 OCR/文字差异", "微小字符识别差异。"


async def run_post_seal_smart_diff(
    old_clauses: list[dict[str, str]],
    new_clauses: list[dict[str, str]],
) -> tuple[SmartDiffReportOut, bool, str]:
    """
    盖章前后双阶段防篡改智能比对：
    Stage 1：条款对齐 + 精确字符级 Diff（确保零漏报）
    Stage 2：仅将差异块送入 LLM 做 🔴实质篡改 / 🟡签署补填 / ⚪OCR噪点 三色分级，并叠加数字变更安全兜底。
    """
    stage1 = compute_clause_diff(old_clauses, new_clauses)
    changed = [it for it in stage1["items"] if it["status"] != "equal"]

    if not changed:
        return (
            SmartDiffReportOut(
                similarity_score=stage1["similarity_score"],
                has_substantive_diff=False,
                substantive_count=0,
                fillin_count=0,
                noise_count=0,
                summary="盖章件与盖章前核准终稿完全一致，未检出任何文本差异。",
                items=[],
            ),
            True,
            "",
        )

    blocks_for_llm = []
    for idx, it in enumerate(changed, 1):
        if it.get("table_diff_kind") == "row_reorder":
            continue
        blocks_for_llm.append(
            {
                "block_id": f"b{idx}",
                "clause_id": it["clause_id"],
                "ref": it["ref"],
                "status": it["status"],
                "old_text": it["old_text"][:500],
                "new_text": it["new_text"][:500],
            }
        )

    llm_decisions: dict[str, dict[str, str]] = {}
    llm_summary = ""
    llm_used = True
    llm_notice = ""

    if blocks_for_llm:
        try:
            user_prompt = llm_gateway.render_prompt(
                "diff_triage",
                {"diff_blocks_json": json.dumps(blocks_for_llm[:30], ensure_ascii=False)},
            )
            triage_out = await llm_gateway.invoke_structured(
                schema_cls=DiffTriageLlmOutput,
                system_prompt="你是严谨的中国合同防篡改比对专家，请严格返回三色分级 JSON。",
                user_prompt=user_prompt,
            )
            llm_summary = triage_out.summary
            for dec in triage_out.decisions:
                llm_decisions[dec.block_id] = {
                    "category": dec.category,
                    "title": dec.title,
                    "reason": dec.reason,
                }
        except Exception as exc:
            llm_used = False
            llm_notice = f"大模型语义分级未就绪，已使用确定性安全规则完成三色防篡改分级（原因：{exc}）"

    final_items: list[SmartDiffItemOut] = []
    for idx, it in enumerate(changed, 1):
        bid = f"b{idx}"
        table_kind = it.get("table_diff_kind", "")
        h_cat, h_title, h_reason = _heuristic_classify_block(it)
        if table_kind == "row_reorder":
            cat, title, reason = h_cat, h_title, h_reason
        elif bid in llm_decisions:
            cat = llm_decisions[bid]["category"]
            title = llm_decisions[bid]["title"] or h_title
            reason = llm_decisions[bid]["reason"] or h_reason
            # 安全兜底：如果存在金额/比例/数字变更或表格结构不明却被误判为 noise/fillin，强制升级为 substantive
            changed_span = " ".join(s["text"] for s in it.get("segments", []) if s["op"] != "eq")
            if table_kind == "table_unclear" and cat != "substantive":
                cat = "substantive"
                reason = f"[安全兜底升级] 表格结构无法唯一配对，需人工逐项核对：{reason}"
            elif cat == "noise" and (
                _SUBSTANTIVE_NUM_PAT.search(changed_span)
                or table_kind in ("table_cell_change", "table_row_added", "table_row_removed")
            ):
                cat = "substantive"
                reason = f"[安全兜底升级] 检测到数字/金额/比例或表格项变动：{reason}"
        else:
            cat, title, reason = h_cat, h_title, h_reason

        final_items.append(
            SmartDiffItemOut(
                block_id=bid,
                clause_id=it["clause_id"],
                ref=it["ref"],
                category=cat,  # type: ignore[arg-type]
                title=title,
                reason=reason,
                old_text=it["old_text"],
                new_text=it["new_text"],
                segments=it["segments"],
            )
        )

    # 按高危优先排序
    order = {"substantive": 0, "fillin": 1, "noise": 2}
    final_items.sort(key=lambda x: order[x.category])

    sub_cnt = sum(1 for x in final_items if x.category == "substantive")
    fill_cnt = sum(1 for x in final_items if x.category == "fillin")
    noise_cnt = sum(1 for x in final_items if x.category == "noise")

    if not llm_summary:
        if sub_cnt > 0:
            llm_summary = f"检测到 {sub_cnt} 处实质性条款差异，存在盖章篡改风险，请核实后决定撤销或填因强存！"
        else:
            llm_summary = f"未检出实质性条款篡改（含 {fill_cnt} 处签署补填项、{noise_cnt} 处排版/OCR 噪点）。"

    return (
        SmartDiffReportOut(
            similarity_score=stage1["similarity_score"],
            has_substantive_diff=sub_cnt > 0,
            substantive_count=sub_cnt,
            fillin_count=fill_cnt,
            noise_count=noise_cnt,
            summary=llm_summary,
            items=final_items,
        ),
        llm_used,
        llm_notice,
    )


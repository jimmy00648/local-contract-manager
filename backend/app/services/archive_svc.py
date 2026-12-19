"""Phase 2 合同归档核心服务：盖章扫描件比对暂存、AI 结构化要素抽取、客商归一化、补充协议重算与 FTS5 入库。"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.config import ensure_data_dirs, get_files_dir
from app.database import db_session, write_audit_log
from app.schemas.archive import (
    ArchiveCommitRequest,
    ArchivedContractDetail,
    ArchivedContractSummary,
    ArchiveExtractFormResponse,
    ArchiveInspectResponse,
    ArchivePartyInput,
    ArchiveScheduleInput,
    ContractExtractionLlmOutput,
    MainContractOption,
    PreSealCandidate,
    SmartDiffReportOut,
)
from app.services.diff_engine import (
    extract_contract_no_hint,
    recall_pre_seal_candidates,
    recall_unapproved_pre_seal_candidates,
    run_post_seal_smart_diff,
)
from app.services.llm_gateway import llm_gateway
from app.services.parser import ProgressCallback, document_parser

# 静默后台预抽取任务池：按 staging_id 去重，避免重复调用本地大模型
_PREFETCH_TASKS: dict[str, asyncio.Task[Any]] = {}


def get_prefetch_status(staging_id: str, st: dict[str, Any] | None = None) -> str:
    if st is not None and isinstance(st.get("pre_extracted_form"), dict):
        return "ready"
    task = _PREFETCH_TASKS.get(staging_id)
    if task is not None and not task.done():
        return "running"
    if st is not None and st.get("prefetch_failed"):
        return "failed"
    return "idle"


def cancel_staging_prefetch(staging_id: str) -> None:
    task = _PREFETCH_TASKS.pop(staging_id, None)
    if task is not None and not task.done():
        task.cancel()


def cancel_all_prefetch_tasks() -> None:
    for sid in list(_PREFETCH_TASKS.keys()):
        cancel_staging_prefetch(sid)


def normalize_company_name(name: str) -> str:
    """客商名称归一化（去空白、统一括号），用于自动查重合并。"""
    trans = str.maketrans("（）", "()")
    s = name.strip().translate(trans)
    s = re.sub(r"\s+", "", s)
    return s.lower()


def _yuan_to_cents(val: Decimal | float | int | str) -> int:
    try:
        dec = Decimal(str(val).replace(",", "").strip())
        return int((dec * Decimal("100")).quantize(Decimal("1")))
    except Exception:
        return 0


def _staging_path(staging_id: str) -> Path:
    if not re.match(r"^[a-f0-9\-]{8,40}$", staging_id):
        raise ValueError("非法的归档暂存编号")
    ensure_data_dirs()
    return get_files_dir() / "staging" / f"{staging_id}.json"


def _save_staging(staging_id: str, data: dict[str, Any]) -> None:
    p = _staging_path(staging_id)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_staging(staging_id: str) -> dict[str, Any]:
    p = _staging_path(staging_id)
    if not p.exists():
        raise KeyError("归档会话已过期或不存在，请重新上传盖章扫描件")
    return json.loads(p.read_text(encoding="utf-8"))


def _delete_staging(staging_id: str) -> None:
    p = _staging_path(staging_id)
    if p.exists():
        p.unlink()


def _save_post_seal_file(content: bytes, sha256: str, filename: str) -> str:
    ensure_data_dirs()
    month_dir = datetime.now(timezone.utc).strftime("%Y%m")
    safe_name = re.sub(r"[^\w\u4e00-\u9fff.\-]", "_", Path(filename).name)[:100]
    rel_path = Path("post_seal") / month_dir / f"{sha256[:12]}_{safe_name}"
    abs_path = get_files_dir() / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    if not abs_path.exists():
        abs_path.write_bytes(content)
    return rel_path.as_posix()


def _get_pre_seal_version_for_contract(
    conn: sqlite3.Connection, contract_id: int
) -> tuple[sqlite3.Row, sqlite3.Row]:
    c = conn.execute("SELECT * FROM contracts WHERE id = ?", (contract_id,)).fetchone()
    if not c:
        raise KeyError("指定的盖章前合同不存在")
    v = conn.execute(
        """
        SELECT * FROM contract_versions
        WHERE id = COALESCE(
            ?,
            (SELECT id FROM contract_versions WHERE contract_id = ? AND stage = 'pre_seal' ORDER BY version_no DESC LIMIT 1)
        )
        """,
        (c["approved_pre_seal_version_id"], contract_id),
    ).fetchone()
    if not v:
        raise ValueError("该合同缺少盖章前文本快照")
    return c, v


async def inspect_stamped_contract(
    *,
    content: bytes | None = None,
    filename: str = "",
    files: list[tuple[bytes, str]] | None = None,
    manual_pre_seal_contract_id: int | None = None,
    progress_cb: ProgressCallback | None = None,
) -> ArchiveInspectResponse:
    file_list = files if files else ([(content, filename)] if content is not None else [])
    parsed, bundled_bytes, bundled_name = await document_parser.parse_files(
        file_list, progress_cb=progress_cb, progress_start=10, progress_end=56
    )
    rel_path = _save_post_seal_file(bundled_bytes, parsed.file_sha256, bundled_name)

    if progress_cb:
        progress_cb(62, "正在检索匹配的盖章前核准终稿...")

    with db_session() as conn:
        candidates, auto_id = recall_pre_seal_candidates(
            conn,
            normalized_text=parsed.normalized_text,
            text_simhash=parsed.text_simhash,
            filename=bundled_name,
        )
        unapproved_candidates = recall_unapproved_pre_seal_candidates(
            conn,
            normalized_text=parsed.normalized_text,
            text_simhash=parsed.text_simhash,
            filename=bundled_name,
        )
        matched_id = manual_pre_seal_contract_id if manual_pre_seal_contract_id is not None else auto_id

        matched_title = ""
        matched_pre_ver_id: int | None = None
        old_clauses: list[dict[str, str]] | None = None

        if matched_id is not None:
            c_row, v_row = _get_pre_seal_version_for_contract(conn, matched_id)
            matched_title = c_row["title"]
            matched_pre_ver_id = int(v_row["id"])
            old_clauses = json.loads(v_row["clauses_json"] or "[]")
            if not any(cand.contract_id == matched_id for cand in candidates):
                candidates.insert(
                    0,
                    PreSealCandidate(
                        contract_id=matched_id,
                        title=matched_title,
                        contract_no=c_row["contract_no"] or "",
                        counterparty_name="",
                        approved_version_no=int(v_row["version_no"]),
                        score=1.0,
                        status=c_row["status"],
                    ),
                )

    diff_report: SmartDiffReportOut | None = None
    llm_used = True
    llm_notice = ""
    if old_clauses is not None:
        if progress_cb:
            progress_cb(72, "正在执行双阶段防篡改智能比对与大模型差异分级...")
        diff_report, llm_used, llm_notice = await run_post_seal_smart_diff(old_clauses, parsed.clauses)

    staging_id = uuid.uuid4().hex
    staging_data = {
        "staging_id": staging_id,
        "filename": parsed.filename,
        "file_path": rel_path,
        "file_ext": parsed.file_ext,
        "file_size_bytes": parsed.file_size_bytes,
        "file_sha256": parsed.file_sha256,
        "parser_engine": parsed.parser_engine,
        "page_count": parsed.page_count,
        "seal_detected": parsed.seal_detected,
        "raw_text": parsed.raw_text,
        "normalized_text": parsed.normalized_text,
        "clauses": parsed.clauses,
        "text_simhash": parsed.text_simhash,
        "matched_contract_id": matched_id,
        "matched_contract_title": matched_title,
        "matched_pre_version_id": matched_pre_ver_id,
        "candidates": [c.model_dump() for c in candidates],
        "unapproved_candidates": [c.model_dump() for c in unapproved_candidates],
        "diff_report": diff_report.model_dump() if diff_report else None,
        "override_diff": False,
        "override_reason": "",
    }
    _save_staging(staging_id, staging_data)
    prefetch_status = start_staging_prefetch(staging_id)

    return ArchiveInspectResponse(
        staging_id=staging_id,
        filename=parsed.filename,
        parser_engine=parsed.parser_engine,
        page_count=parsed.page_count,
        seal_detected=parsed.seal_detected,
        matched_contract_id=matched_id,
        matched_contract_title=matched_title,
        matched_candidates=candidates,
        unapproved_candidates=unapproved_candidates,
        ocr_char_count=len(parsed.normalized_text),
        ocr_text_preview=parsed.normalized_text[:2000],
        prefetch_status=prefetch_status,  # type: ignore[arg-type]
        diff_report=diff_report,
        llm_used=llm_used,
        llm_notice=llm_notice,
    )


def get_staging_inspect(staging_id: str, *, trigger_prefetch: bool = False) -> ArchiveInspectResponse:
    """读取已有归档暂存会话并实时刷新待审/已审候选列表、OCR 文本预览与静默预抽取状态（兼容历史后台任务）。"""
    st = _load_staging(staging_id)
    norm_text = st.get("normalized_text", "")
    with db_session() as conn:
        candidates, _ = recall_pre_seal_candidates(
            conn,
            normalized_text=norm_text,
            text_simhash=st.get("text_simhash", ""),
            filename=st.get("filename", ""),
        )
        unapproved_candidates = recall_unapproved_pre_seal_candidates(
            conn,
            normalized_text=norm_text,
            text_simhash=st.get("text_simhash", ""),
            filename=st.get("filename", ""),
        )
    prefetch_status = get_prefetch_status(staging_id, st)
    if trigger_prefetch and prefetch_status == "idle":
        prefetch_status = start_staging_prefetch(staging_id)

    diff_raw = st.get("diff_report")
    return ArchiveInspectResponse(
        staging_id=staging_id,
        filename=st["filename"],
        parser_engine=st["parser_engine"],
        page_count=st["page_count"],
        seal_detected=st.get("seal_detected"),
        matched_contract_id=st.get("matched_contract_id"),
        matched_contract_title=st.get("matched_contract_title", ""),
        matched_candidates=candidates or [PreSealCandidate(**c) for c in st.get("candidates", [])],
        unapproved_candidates=unapproved_candidates,
        ocr_char_count=len(norm_text),
        ocr_text_preview=norm_text[:2000],
        prefetch_status=prefetch_status,  # type: ignore[arg-type]
        diff_report=SmartDiffReportOut(**diff_raw) if diff_raw else None,
        llm_used=True,
        llm_notice="",
    )


async def rematch_staging(
    staging_id: str, pre_seal_contract_id: int | None
) -> ArchiveInspectResponse:
    st = _load_staging(staging_id)
    diff_report: SmartDiffReportOut | None = None
    matched_title = ""
    matched_pre_ver_id: int | None = None
    llm_used = True
    llm_notice = ""
    norm_text = st.get("normalized_text", "")

    with db_session() as conn:
        unapproved_candidates = recall_unapproved_pre_seal_candidates(
            conn,
            normalized_text=norm_text,
            text_simhash=st.get("text_simhash", ""),
            filename=st.get("filename", ""),
        )
        if pre_seal_contract_id is not None:
            c_row, v_row = _get_pre_seal_version_for_contract(conn, pre_seal_contract_id)
            matched_title = c_row["title"]
            matched_pre_ver_id = int(v_row["id"])
            old_clauses = json.loads(v_row["clauses_json"] or "[]")
        else:
            old_clauses = None

    if old_clauses is not None:
        diff_report, llm_used, llm_notice = await run_post_seal_smart_diff(old_clauses, st["clauses"])

    # 重新加载以防静默预抽取在比对期间刚刚写入缓存
    try:
        latest_st = _load_staging(staging_id)
        if isinstance(latest_st.get("pre_extracted_form"), dict):
            st["pre_extracted_form"] = latest_st["pre_extracted_form"]
    except KeyError:
        pass

    st["matched_contract_id"] = pre_seal_contract_id
    st["matched_contract_title"] = matched_title
    st["matched_pre_version_id"] = matched_pre_ver_id
    st["unapproved_candidates"] = [c.model_dump() for c in unapproved_candidates]
    st["diff_report"] = diff_report.model_dump() if diff_report else None
    st["override_diff"] = False
    st["override_reason"] = ""
    _save_staging(staging_id, st)

    prefetch_status = get_prefetch_status(staging_id, st)
    if prefetch_status == "idle":
        prefetch_status = start_staging_prefetch(staging_id)

    return ArchiveInspectResponse(
        staging_id=staging_id,
        filename=st["filename"],
        parser_engine=st["parser_engine"],
        page_count=st["page_count"],
        seal_detected=st["seal_detected"],
        matched_contract_id=pre_seal_contract_id,
        matched_contract_title=matched_title,
        matched_candidates=[PreSealCandidate(**c) for c in st.get("candidates", [])],
        unapproved_candidates=unapproved_candidates,
        ocr_char_count=len(norm_text),
        ocr_text_preview=norm_text[:2000],
        prefetch_status=prefetch_status,  # type: ignore[arg-type]
        diff_report=diff_report,
        llm_used=llm_used,
        llm_notice=llm_notice,
    )


def cancel_staging(staging_id: str, note: str = "") -> dict[str, Any]:
    cancel_staging_prefetch(staging_id)
    st = _load_staging(staging_id)
    diff = st.get("diff_report") or {}
    has_sub = bool(diff.get("has_substantive_diff", False))
    with db_session() as conn:
        write_audit_log(
            conn,
            action="archive.cancel_tampered" if has_sub else "archive.cancel",
            entity_type="contract",
            entity_id=str(st.get("matched_contract_id") or staging_id),
            summary=(
                f"撤销存在实质篡改的盖章件归档：{st['filename']}"
                if has_sub
                else f"取消合同归档：{st['filename']}"
            ),
            detail={"filename": st["filename"], "note": note, "substantive_count": diff.get("substantive_count", 0)},
        )
    _delete_staging(staging_id)
    return {"ok": True, "tamper_blocked": has_sub}


_SIGN_NORM_TRANS = str.maketrans("−－＋", "--+")
_NUM_WITH_SIGN_PAT = r"([+\-])?\s*([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)\s*(万)?\s*元"
_FROM_TO_AMT_PAT = re.compile(
    r"(?:由|从)[^0-9+\-。\n;；]{0,16}(?:人民币|RMB|￥|¥)?\s*"
    + _NUM_WITH_SIGN_PAT
    + r"[^。\n;；]{0,20}(调整为|变更为|改为|降至|降为|减至|减为|增至|增为|调至|调为)[^0-9+\-。\n;；]{0,16}(?:人民币|RMB|￥|¥)?\s*"
    + _NUM_WITH_SIGN_PAT
)
_DECREASE_AMT_PAT = re.compile(
    r"(减少|扣减|调减|核减|减免|降低|冲减|减收|减付|扣除|下调)"
    r"(?:原?合同|采购|销售|服务|项目|协议|总|本次)?(?:金额|价款|费用|款项|总额|总价)?"
    r"[^0-9+\-。\n;；]{0,16}"
    + _NUM_WITH_SIGN_PAT
)
_INCREASE_AMT_PAT = re.compile(
    r"(增加|调增|追加|新增|增补|上调|加收|增收|增付)"
    r"(?:原?合同|采购|销售|服务|项目|协议|总|本次)?(?:金额|价款|费用|款项|总额|总价)?"
    r"[^0-9+\-。\n;；]{0,16}"
    + _NUM_WITH_SIGN_PAT
)
_NEUTRAL_CHANGE_AMT_PAT = re.compile(
    r"(?:变更|调整|修改)(?:合同|采购|销售|服务|项目|协议|总)?(?:金额|价款|费用|款项|总额|总价)"
    r"[^0-9+\-。\n;；]{0,16}"
    + _NUM_WITH_SIGN_PAT
)


def _parse_signed_amount_groups(sign_str: str | None, num_str: str, unit_str: str | None) -> tuple[str, int]:
    """返回 (显式符号 '+'/'-'/'', 绝对值分)。"""
    val = abs(Decimal(num_str.replace(",", "")))
    if unit_str == "万":
        val *= Decimal("10000")
    return (sign_str or ""), _yuan_to_cents(val)


def _extract_supplement_amount_info(text: str) -> tuple[int, str, bool, str]:
    """
    针对补充协议/变更协议分别提取增减方向和绝对金额，再生成有符号变更额（分）：
    返回 (signed_amount_cents, direction, has_conflict, conflict_reason)
    - “减少 2 万元”与“减少 −2 万元”均识别为 -2,000,000 分（不双重取反）
    - “增加 2 万元”识别为 +2,000,000 分
    - 语义矛盾（如“增加 -2 万元”、“减少 +2 万元”、同时出现调增与调减、或仅写变更金额无方向）标记 conflict=True
    """
    norm = text.translate(_SIGN_NORM_TRANS)

    # 1. 优先识别“由 X 元调整为/降至/增至 Y 元”
    m_ft = _FROM_TO_AMT_PAT.search(norm)
    if m_ft:
        _, from_cents = _parse_signed_amount_groups(m_ft.group(1), m_ft.group(2), m_ft.group(3))
        verb = m_ft.group(4)
        _, to_cents = _parse_signed_amount_groups(m_ft.group(5), m_ft.group(6), m_ft.group(7))
        delta = to_cents - from_cents
        if verb in ("降至", "降为", "减至", "减为") and delta > 0:
            return delta, "conflict", True, f"条款写明「{verb}」，但变更后金额高于原金额，请人工确认增减方向"
        if verb in ("增至", "增为") and delta < 0:
            return delta, "conflict", True, f"条款写明「{verb}」，但变更后金额低于原金额，请人工确认增减方向"
        if delta < 0:
            return delta, "decrease", False, ""
        if delta > 0:
            return delta, "increase", False, ""
        return 0, "none", False, ""

    # 2. 分别检索显式调减与显式调增
    dec_matches = list(_DECREASE_AMT_PAT.finditer(norm))
    inc_matches = list(_INCREASE_AMT_PAT.finditer(norm))

    if dec_matches and inc_matches:
        # 同时命中调增与调减（例如“增加/减少金额：20,000元”或多项增减并存），要求人工明确方向
        first = dec_matches[0] if dec_matches[0].start() <= inc_matches[0].start() else inc_matches[0]
        _, abs_cents = _parse_signed_amount_groups(first.group(2), first.group(3), first.group(4))
        return abs_cents, "conflict", True, "补充协议同时包含调增与调减表述，请人工确认净变更方向与金额"

    if dec_matches:
        m = dec_matches[0]
        kw = m.group(1)
        explicit_sign, abs_cents = _parse_signed_amount_groups(m.group(2), m.group(3), m.group(4))
        if explicit_sign == "+":
            return (
                -abs_cents,
                "conflict",
                True,
                f"条款写明「{kw}」，但金额带有正号「+」，存在语义矛盾，请人工选择变更方向",
            )
        return -abs_cents, ("decrease" if abs_cents > 0 else "none"), False, ""

    if inc_matches:
        m = inc_matches[0]
        kw = m.group(1)
        explicit_sign, abs_cents = _parse_signed_amount_groups(m.group(2), m.group(3), m.group(4))
        if explicit_sign == "-":
            return (
                abs_cents,
                "conflict",
                True,
                f"条款写明「{kw}」，但金额带有负号「-」，存在语义矛盾，请人工选择变更方向",
            )
        return abs_cents, ("increase" if abs_cents > 0 else "none"), False, ""

    # 3. 中性词“变更金额 / 调整金额”
    m_neu = _NEUTRAL_CHANGE_AMT_PAT.search(norm)
    if m_neu:
        explicit_sign, abs_cents = _parse_signed_amount_groups(m_neu.group(1), m_neu.group(2), m_neu.group(3))
        if explicit_sign == "-":
            return -abs_cents, ("decrease" if abs_cents > 0 else "none"), False, ""
        if explicit_sign == "+":
            return abs_cents, ("increase" if abs_cents > 0 else "none"), False, ""
        if abs_cents > 0:
            return (
                abs_cents,
                "conflict",
                True,
                "条款仅写明「变更/调整金额」且未标注正负号或增减词，请人工确认调增或调减方向",
            )
        return 0, "none", False, ""

    return 0, "none", False, ""


def _heuristic_extract_fields(
    st: dict[str, Any],
    our_entities: list[dict[str, Any]],
    main_contracts: list[MainContractOption],
    pre_seal_meta: dict[str, Any] | None,
) -> dict[str, Any]:
    """无 LLM 时的确定性正则兜底抽取，保证表单始终预填可用。"""
    text = st["normalized_text"]
    contract_no = extract_contract_no_hint(text)
    title = (pre_seal_meta or {}).get("title") or Path(st["filename"]).stem
    for line in text.split("\n")[:5]:
        s = line.strip()
        if 4 <= len(s) <= 60 and any(k in s for k in ("合同", "协议", "补充协议", "变更协议")):
            title = s
            break

    is_supplement = any(k in (title + text[:300]) for k in ("补充协议", "变更协议", "增补协议"))
    is_framework = any(k in text[:1500] for k in ("框架协议", "框架采购", "无固定总金额", "按实际订单结算"))

    # 匹配我方主体
    matched_ent = None
    for ent in our_entities:
        if ent["name"] in text:
            matched_ent = ent
            break
    if not matched_ent and pre_seal_meta and pre_seal_meta.get("our_entity_id"):
        matched_ent = next((e for e in our_entities if e["id"] == pre_seal_meta["our_entity_id"]), None)
    if not matched_ent and our_entities:
        matched_ent = our_entities[0]

    # 抽取甲方/乙方/丙方名称
    parties: list[ArchivePartyInput] = []
    for role in ("甲方", "乙方", "丙方"):
        m = re.search(rf"{role}(?:（[^）]*）|\([^)]*\))?\s*[:：]\s*([^\n，。,;；]{{2,50}})", text)
        if m:
            pname = m.group(1).strip()
            is_ours = bool(matched_ent and (matched_ent["name"] in pname or pname in matched_ent["name"]))
            parties.append(
                ArchivePartyInput(
                    party_role=role,
                    party_name_raw=pname,
                    is_our_entity=is_ours,
                    our_entity_id=matched_ent["id"] if is_ours and matched_ent else None,
                )
            )

    if not parties and matched_ent:
        parties.append(
            ArchivePartyInput(
                party_role="我方主体",
                party_name_raw=matched_ent["name"],
                is_our_entity=True,
                our_entity_id=matched_ent["id"],
            )
        )
        cp_name = (pre_seal_meta or {}).get("counterparty_name") or "待填写相对方企业名称"
        parties.append(ArchivePartyInput(party_role="相对方", party_name_raw=cp_name, is_our_entity=False))

    # 抽取银行账号填入首个非我方主体
    m_bank = re.search(r"(?:账号|账户|银行账号)\s*[:：]?\s*([0-9][0-9 \-]{13,26}[0-9])", text)
    if m_bank:
        for p in parties:
            if not p.is_our_entity:
                p.bank_account = m_bank.group(1).strip()
                p.is_designated_payee = True
                break

    # 抽取金额（补充协议分别识别增减方向与绝对金额，主合同按总价关键词提取）
    amount_cents = 0
    amount_change_direction: str | None = None
    amount_direction_conflict = False
    amount_direction_conflict_reason = ""
    if not is_framework:
        if is_supplement:
            (
                amount_cents,
                amount_change_direction,
                amount_direction_conflict,
                amount_direction_conflict_reason,
            ) = _extract_supplement_amount_info(text)
        else:
            m_amt = re.search(
                r"(?:总价|总额|总金额|合同金额|费用)[^0-9\-−－]{0,16}([+\-−－]?[0-9]{1,3}(?:,[0-9]{3})+|[+\-−－]?[0-9]+(?:\.[0-9]{1,2})?)\s*(万)?\s*元",
                text,
            )
            if m_amt:
                val = Decimal(m_amt.group(1).translate(_SIGN_NORM_TRANS).replace(",", ""))
                if m_amt.group(2) == "万":
                    val *= Decimal("10000")
                amount_cents = _yuan_to_cents(val)

    # 抽取日期
    dates = re.findall(r"(20\d{2})[-年/.](\d{1,2})[-月/.](\d{1,2})日?", text)
    norm_dates = [f"{y}-{int(m):02d}-{int(d):02d}" for y, m, d in dates]

    direction = (pre_seal_meta or {}).get("direction") or ("receivable" if "销售" in title else "payable")
    parent_id = None
    if is_supplement and main_contracts:
        for mc in main_contracts:
            if (mc.contract_no and mc.contract_no in text) or (mc.title[:8] in text):
                parent_id = mc.id
                break

    return {
        "contract_no": contract_no,
        "title": title,
        "our_entity_id": matched_ent["id"] if matched_ent else None,
        "contract_category": "supplement" if is_supplement else "main",
        "parent_contract_id": parent_id,
        "direction": direction,
        "is_multiparty": len(parties) >= 3,
        "pricing_mode": "framework_open" if is_framework else "fixed_amount",
        "currency": "CNY",
        "tax_rate_percent": None,
        "original_amount_cents": amount_cents,
        "amount_change_direction": amount_change_direction,
        "amount_direction_conflict": amount_direction_conflict,
        "amount_direction_conflict_reason": amount_direction_conflict_reason,
        "subject_matter": title,
        "sign_date": norm_dates[0] if norm_dates else None,
        "effective_date": norm_dates[0] if norm_dates else None,
        "expiry_date": norm_dates[1] if len(norm_dates) > 1 else None,
        "warranty_end_date": None,
        "parties": parties,
        "schedules": [],
    }


def _load_extraction_context(
    st: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[MainContractOption], dict[str, Any] | None]:
    with db_session() as conn:
        ent_rows = conn.execute(
            "SELECT id, name, short_name, tax_id FROM our_entities WHERE is_active = 1 ORDER BY is_default DESC, id ASC"
        ).fetchall()
        our_entities = [dict(r) for r in ent_rows]

        mc_rows = conn.execute(
            """
            SELECT id, contract_no, title, effective_amount_cents, direction
            FROM contracts
            WHERE contract_category = 'main' AND status IN ('archived', 'closed')
            ORDER BY id DESC LIMIT 100
            """
        ).fetchall()
        main_options = [
            MainContractOption(
                id=r["id"],
                contract_no=r["contract_no"] or "",
                title=r["title"],
                effective_amount_cents=int(r["effective_amount_cents"]),
                direction=r["direction"],
            )
            for r in mc_rows
        ]

        pre_seal_meta: dict[str, Any] | None = None
        if st.get("matched_contract_id"):
            mc = conn.execute("SELECT * FROM contracts WHERE id = ?", (st["matched_contract_id"],)).fetchone()
            if mc:
                cp = conn.execute(
                    "SELECT party_name_raw FROM contract_parties WHERE contract_id = ? AND is_our_entity = 0 LIMIT 1",
                    (mc["id"],),
                ).fetchone()
                pre_seal_meta = {
                    "title": mc["title"],
                    "our_entity_id": mc["our_entity_id"],
                    "direction": mc["direction"],
                    "counterparty_name": cp["party_name_raw"] if cp else "",
                }
    return our_entities, main_options, pre_seal_meta


def _serialize_extracted_data(data: dict[str, Any]) -> dict[str, Any]:
    out = dict(data)
    out["parties"] = [p.model_dump() if isinstance(p, ArchivePartyInput) else p for p in data.get("parties", [])]
    out["schedules"] = [
        s.model_dump() if isinstance(s, ArchiveScheduleInput) else s for s in data.get("schedules", [])
    ]
    return out


def _deserialize_extracted_data(raw: dict[str, Any]) -> dict[str, Any]:
    out = dict(raw)
    out["parties"] = [
        p if isinstance(p, ArchivePartyInput) else ArchivePartyInput(**p) for p in raw.get("parties", [])
    ]
    out["schedules"] = [
        s if isinstance(s, ArchiveScheduleInput) else ArchiveScheduleInput(**s) for s in raw.get("schedules", [])
    ]
    return out


async def _compute_extraction_core(
    st: dict[str, Any],
    *,
    skip_ai: bool = False,
    progress_cb: ProgressCallback | None = None,
) -> tuple[dict[str, Any], list[MainContractOption], bool, str]:
    our_entities, main_options, pre_seal_meta = _load_extraction_context(st)
    fallback = _heuristic_extract_fields(st, our_entities, main_options, pre_seal_meta)

    if skip_ai:
        return (
            fallback,
            main_options,
            False,
            "已使用本地规则秒速预填基础要素（跳过大模型等待），请核对金额与收付款节点后正式入账。",
        )

    llm_used = True
    llm_notice = ""
    if progress_cb:
        progress_cb(48, "正在调用大模型抽取多方主体、收付方向、标的物与收付款节点...")
    try:
        user_prompt = llm_gateway.render_prompt(
            "archive_extract",
            {
                "our_entities_json": json.dumps(our_entities, ensure_ascii=False),
                "existing_main_contracts_json": json.dumps(
                    [m.model_dump() for m in main_options[:30]], ensure_ascii=False
                ),
                "contract_text": st["normalized_text"][:12000],
            },
        )
        ext = await llm_gateway.invoke_structured(
            schema_cls=ContractExtractionLlmOutput,
            system_prompt="你是严谨的中国企业财务与合同台账信息抽取助手，请严格返回合法 JSON。",
            user_prompt=user_prompt,
        )

        our_entity_id = fallback["our_entity_id"]
        parties_out: list[ArchivePartyInput] = []
        for p in ext.parties:
            eid = p.matched_our_entity_id
            is_ours = p.is_our_entity
            if not eid:
                for ent in our_entities:
                    if normalize_company_name(ent["name"]) == normalize_company_name(p.party_name):
                        eid = ent["id"]
                        is_ours = True
                        break
            if is_ours and eid:
                our_entity_id = eid
            parties_out.append(
                ArchivePartyInput(
                    party_role=p.party_role or "签约方",
                    party_name_raw=p.party_name.strip(),
                    is_our_entity=is_ours,
                    our_entity_id=eid if is_ours else None,
                    bank_name=p.bank_name.strip(),
                    bank_account=p.bank_account.strip(),
                    is_designated_payee=p.is_designated_payee,
                )
            )

        parent_id = fallback["parent_contract_id"]
        if ext.contract_category == "supplement" and ext.suspected_parent_contract_no_or_title:
            hint = ext.suspected_parent_contract_no_or_title.lower()
            for mc in main_options:
                if (mc.contract_no and mc.contract_no.lower() in hint) or (mc.title.lower() in hint) or (hint in mc.title.lower()):
                    parent_id = mc.id
                    break

        schedules_out = [
            ArchiveScheduleInput(
                seq_no=s.seq_no or idx,
                milestone_name=s.milestone_name,
                ratio_percent=s.ratio_percent,
                planned_amount_cents=_yuan_to_cents(s.planned_amount_yuan),
                due_date=s.due_date,
                trigger_condition=s.trigger_condition,
            )
            for idx, s in enumerate(ext.schedules, 1)
        ]

        ext_amount_cents = 0 if ext.pricing_mode == "framework_open" else _yuan_to_cents(ext.amount_yuan)
        ext_dir: str | None = None
        ext_conflict = False
        ext_conflict_reason = ""
        if ext.contract_category == "supplement" and ext.pricing_mode != "framework_open":
            det_cents, det_dir, det_conflict, det_reason = _extract_supplement_amount_info(st["normalized_text"])
            if det_conflict:
                ext_dir = "conflict"
                ext_conflict = True
                ext_conflict_reason = det_reason
            elif det_dir == "decrease" and ext_amount_cents > 0 and abs(ext_amount_cents) == abs(det_cents):
                # 兜底纠偏：正文明确调减而模型漏掉负号时自动更正为负数
                ext_amount_cents = -abs(ext_amount_cents)
                ext_dir = "decrease"
            elif det_dir == "decrease" and ext_amount_cents > 0:
                ext_dir = "conflict"
                ext_conflict = True
                ext_conflict_reason = "正文提示调减金额，但大模型抽取为正值，请人工确认增减方向"
            elif det_dir == "increase" and ext_amount_cents < 0:
                ext_dir = "conflict"
                ext_conflict = True
                ext_conflict_reason = "正文提示调增金额，但大模型抽取为负值，请人工确认增减方向"
            elif ext_amount_cents < 0:
                ext_dir = "decrease"
            elif ext_amount_cents > 0:
                ext_dir = "increase"
            else:
                ext_dir = "none"

        data = {
            "contract_no": ext.contract_no or fallback["contract_no"],
            "title": ext.title or fallback["title"],
            "our_entity_id": our_entity_id,
            "contract_category": ext.contract_category,
            "parent_contract_id": parent_id if ext.contract_category == "supplement" else None,
            "direction": ext.direction,
            "is_multiparty": ext.is_multiparty or len(parties_out) >= 3,
            "pricing_mode": ext.pricing_mode,
            "currency": ext.currency or "CNY",
            "tax_rate_percent": ext.tax_rate_percent,
            "original_amount_cents": ext_amount_cents,
            "amount_change_direction": ext_dir,
            "amount_direction_conflict": ext_conflict,
            "amount_direction_conflict_reason": ext_conflict_reason,
            "subject_matter": ext.subject_matter or ext.title or fallback["subject_matter"],
            "sign_date": ext.sign_date or fallback["sign_date"],
            "effective_date": ext.effective_date or fallback["effective_date"],
            "expiry_date": ext.expiry_date or fallback["expiry_date"],
            "warranty_end_date": ext.warranty_end_date,
            "parties": parties_out or fallback["parties"],
            "schedules": schedules_out,
        }
    except Exception as exc:
        llm_used = False
        llm_notice = f"大模型要素抽取未就绪，已用本地规则预填基础信息，请核对补充（原因：{exc}）"
        data = fallback

    return data, main_options, llm_used, llm_notice


def start_staging_prefetch(staging_id: str) -> str:
    """
    在用户浏览 Step 2 差异报告的空档，静默于后台预抽取结构化台账要素并缓存至 staging.json；
    这样用户点击「确认强存 / 下一步」时可 0 秒瞬间打开 Step 3 表单，彻底消灭二次等待。
    """
    try:
        st = _load_staging(staging_id)
    except (KeyError, ValueError):
        return "idle"

    cur = get_prefetch_status(staging_id, st)
    if cur in ("ready", "running"):
        return cur

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return "idle"

    async def _worker() -> None:
        try:
            st_cur = _load_staging(staging_id)
            data, _, llm_used, llm_notice = await _compute_extraction_core(st_cur, skip_ai=False)
            # 若用户在预抽取期间已撤销或完成归档，则不回写已删除文件
            if not _staging_path(staging_id).exists():
                return
            st_latest = _load_staging(staging_id)
            if llm_used:
                st_latest["pre_extracted_form"] = {
                    "data": _serialize_extracted_data(data),
                    "llm_used": True,
                    "llm_notice": llm_notice,
                }
                st_latest["prefetch_failed"] = False
            else:
                st_latest["prefetch_failed"] = True
            _save_staging(staging_id, st_latest)
        except asyncio.CancelledError:
            raise
        except Exception:
            try:
                if _staging_path(staging_id).exists():
                    st_latest = _load_staging(staging_id)
                    st_latest["prefetch_failed"] = True
                    _save_staging(staging_id, st_latest)
            except Exception:
                pass
        finally:
            _PREFETCH_TASKS.pop(staging_id, None)

    task = loop.create_task(_worker())
    _PREFETCH_TASKS[staging_id] = task
    return "running"


async def extract_staging_fields(
    staging_id: str,
    *,
    override_diff: bool = False,
    override_reason: str = "",
    skip_ai: bool = False,
    progress_cb: ProgressCallback | None = None,
) -> ArchiveExtractFormResponse:
    if progress_cb:
        progress_cb(20, "正在校验归档暂存状态并准备上下文...")
    st = _load_staging(staging_id)
    diff = st.get("diff_report")

    if diff and diff.get("has_substantive_diff"):
        if not override_diff or not override_reason.strip():
            raise ValueError("检测到实质性盖章差异，必须勾选强制保存并填写说明原因才能继续归档")
        st["override_diff"] = True
        st["override_reason"] = override_reason.strip()
        _save_staging(staging_id, st)

    # 1. 免等 AI 快速预填直通模式（< 50ms）
    if skip_ai:
        if progress_cb:
            progress_cb(85, "已启用本地规则秒速预填基础要素...")
        data, main_options, llm_used, llm_notice = await _compute_extraction_core(st, skip_ai=True)
        return ArchiveExtractFormResponse(
            staging_id=staging_id,
            has_pre_seal_approval=bool(st.get("matched_contract_id")),
            archived_with_diff_override=bool(st.get("override_diff", False)),
            diff_override_reason=st.get("override_reason", ""),
            seal_detected=st.get("seal_detected"),
            llm_used=llm_used,
            llm_notice=llm_notice,
            main_contract_options=main_options,
            **data,
        )

    # 2. 若后台静默预抽取正在进行中，直接复用同一个推理任务，避免重复请求本地大模型
    inflight = _PREFETCH_TASKS.get(staging_id)
    if inflight is not None and not inflight.done():
        if progress_cb:
            progress_cb(55, "正在等待后台静默预抽取收尾（不重复调用大模型）...")
        try:
            await asyncio.shield(inflight)
        except Exception:
            pass
        st = _load_staging(staging_id)

    # 3. 命中后台静默预抽取缓存（仅信任成功调用 LLM 的缓存） -> 0 秒秒开表单
    cached = st.get("pre_extracted_form")
    if isinstance(cached, dict) and cached.get("llm_used") and isinstance(cached.get("data"), dict):
        if progress_cb:
            progress_cb(95, "已命中后台静默预抽取缓存，立即打开核对表单...")
        _, main_options, _ = _load_extraction_context(st)
        data = _deserialize_extracted_data(cached["data"])
        return ArchiveExtractFormResponse(
            staging_id=staging_id,
            has_pre_seal_approval=bool(st.get("matched_contract_id")),
            archived_with_diff_override=bool(st.get("override_diff", False)),
            diff_override_reason=st.get("override_reason", ""),
            seal_detected=st.get("seal_detected"),
            llm_used=bool(cached.get("llm_used", True)),
            llm_notice=str(cached.get("llm_notice", "")),
            main_contract_options=main_options,
            **data,
        )

    # 4. 兜底：实时执行大模型抽取，仅在 LLM 成功时写回缓存
    data, main_options, llm_used, llm_notice = await _compute_extraction_core(
        st, skip_ai=False, progress_cb=progress_cb
    )
    if llm_used:
        st["pre_extracted_form"] = {
            "data": _serialize_extracted_data(data),
            "llm_used": True,
            "llm_notice": llm_notice,
        }
        st["prefetch_failed"] = False
        _save_staging(staging_id, st)

    return ArchiveExtractFormResponse(
        staging_id=staging_id,
        has_pre_seal_approval=bool(st.get("matched_contract_id")),
        archived_with_diff_override=bool(st.get("override_diff", False)),
        diff_override_reason=st.get("override_reason", ""),
        seal_detected=st.get("seal_detected"),
        llm_used=llm_used,
        llm_notice=llm_notice,
        main_contract_options=main_options,
        **data,
    )


def _upsert_counterparty(
    conn: sqlite3.Connection,
    *,
    name: str,
    bank_name: str = "",
    bank_account: str = "",
) -> int:
    norm = normalize_company_name(name)
    row = conn.execute(
        "SELECT id, default_bank_name, default_bank_account FROM counterparties WHERE normalized_name = ?",
        (norm,),
    ).fetchone()
    if row:
        cp_id = int(row["id"])
        if bank_account and not row["default_bank_account"]:
            conn.execute(
                """
                UPDATE counterparties
                SET default_bank_name = ?, default_bank_account = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                WHERE id = ?
                """,
                (bank_name, bank_account, cp_id),
            )
        return cp_id

    cur = conn.execute(
        """
        INSERT INTO counterparties (name, normalized_name, default_bank_name, default_bank_account)
        VALUES (?, ?, ?, ?)
        """,
        (name.strip(), norm, bank_name.strip(), bank_account.strip()),
    )
    return int(cur.lastrowid)


def recalculate_master_effective_amount(conn: sqlite3.Connection, master_contract_id: int) -> int:
    """在事务内重算主合同含所有已归档补充协议后的最新生效总额（单位：分）。"""
    conn.execute(
        """
        UPDATE contracts
        SET effective_amount_cents = original_amount_cents + COALESCE((
            SELECT SUM(s.original_amount_cents)
            FROM contracts s
            WHERE s.parent_contract_id = contracts.id
              AND s.contract_category = 'supplement'
              AND s.status IN ('archived', 'closed')
        ), 0),
        updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        WHERE id = ?
        """,
        (master_contract_id,),
    )
    row = conn.execute(
        "SELECT effective_amount_cents FROM contracts WHERE id = ?", (master_contract_id,)
    ).fetchone()
    return int(row["effective_amount_cents"]) if row else 0


def _refresh_fts(conn: sqlite3.Connection, contract_id: int, full_text: str) -> None:
    c = conn.execute("SELECT * FROM contracts WHERE id = ?", (contract_id,)).fetchone()
    if not c:
        return
    p_rows = conn.execute(
        "SELECT party_name_raw FROM contract_parties WHERE contract_id = ?", (contract_id,)
    ).fetchall()
    party_names = " ".join(r["party_name_raw"] for r in p_rows)
    conn.execute("DELETE FROM contracts_fts WHERE contract_id = ?", (contract_id,))
    conn.execute(
        """
        INSERT INTO contracts_fts (contract_id, contract_no, title, party_names, subject_matter, full_text)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            contract_id,
            c["contract_no"] or "",
            c["title"] or "",
            party_names,
            c["subject_matter"] or "",
            full_text[:20000],
        ),
    )


def commit_archive(staging_id: str, payload: ArchiveCommitRequest) -> ArchivedContractDetail:
    cancel_staging_prefetch(staging_id)
    st = _load_staging(staging_id)
    diff = st.get("diff_report")
    if diff and diff.get("has_substantive_diff") and not st.get("override_diff"):
        raise ValueError("存在未确认放行的实质性盖章差异，请先填写强制保存原因")

    if payload.contract_category == "supplement" and not payload.parent_contract_id:
        raise ValueError("归档补充协议时必须指定挂载的主合同")

    amount_cents = 0 if payload.pricing_mode == "framework_open" else int(payload.original_amount_cents)
    matched_cid = st.get("matched_contract_id")
    has_pre_seal = bool(matched_cid)

    with db_session() as conn:
        if payload.contract_category == "supplement":
            master = conn.execute(
                "SELECT id, contract_category, status FROM contracts WHERE id = ?",
                (payload.parent_contract_id,),
            ).fetchone()
            if not master or master["contract_category"] != "main":
                raise ValueError("挂载的主合同不存在或不是主合同")

        # 1. 更新已有盖章前审批合同 或 新建归档合同
        if matched_cid and payload.contract_category == "main":
            contract_id = int(matched_cid)
            prev_row = conn.execute(
                "SELECT status, has_pre_seal_approval FROM contracts WHERE id = ?",
                (contract_id,),
            ).fetchone()
            was_formally_approved = bool(
                prev_row and (prev_row["status"] == "approved_pre_seal" or prev_row["has_pre_seal_approval"])
            )
            conn.execute(
                """
                UPDATE contracts
                SET contract_no = ?, title = ?, our_entity_id = ?,
                    contract_category = 'main', parent_contract_id = NULL,
                    status = 'archived', direction = ?, is_multiparty = ?,
                    pricing_mode = ?, currency = ?, tax_rate_percent = ?,
                    original_amount_cents = ?, effective_amount_cents = ?,
                    subject_matter = ?, sign_date = ?, effective_date = ?,
                    expiry_date = ?, warranty_end_date = ?,
                    has_pre_seal_approval = ?,
                    archived_with_diff_override = ?, diff_override_reason = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                WHERE id = ?
                """,
                (
                    payload.contract_no.strip(),
                    payload.title.strip(),
                    payload.our_entity_id,
                    payload.direction,
                    1 if (payload.is_multiparty or len(payload.parties) >= 3) else 0,
                    payload.pricing_mode,
                    payload.currency,
                    payload.tax_rate_percent,
                    amount_cents,
                    amount_cents,
                    payload.subject_matter.strip(),
                    payload.sign_date,
                    payload.effective_date,
                    payload.expiry_date,
                    payload.warranty_end_date,
                    1 if was_formally_approved else 0,
                    1 if st.get("override_diff") else 0,
                    st.get("override_reason", ""),
                    contract_id,
                ),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO contracts (
                    contract_no, title, our_entity_id, contract_category, parent_contract_id,
                    status, direction, is_multiparty, pricing_mode, currency, tax_rate_percent,
                    original_amount_cents, effective_amount_cents, subject_matter,
                    sign_date, effective_date, expiry_date, warranty_end_date,
                    has_pre_seal_approval, archived_with_diff_override, diff_override_reason
                ) VALUES (?, ?, ?, ?, ?, 'archived', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.contract_no.strip(),
                    payload.title.strip(),
                    payload.our_entity_id,
                    payload.contract_category,
                    payload.parent_contract_id if payload.contract_category == "supplement" else None,
                    payload.direction,
                    1 if (payload.is_multiparty or len(payload.parties) >= 3) else 0,
                    payload.pricing_mode,
                    payload.currency,
                    payload.tax_rate_percent,
                    amount_cents,
                    amount_cents,
                    payload.subject_matter.strip(),
                    payload.sign_date,
                    payload.effective_date,
                    payload.expiry_date,
                    payload.warranty_end_date,
                    1 if has_pre_seal else 0,
                    1 if st.get("override_diff") else 0,
                    st.get("override_reason", ""),
                ),
            )
            contract_id = int(cur.lastrowid)

        # 2. 保存盖章后正式版本记录
        max_ver_row = conn.execute(
            "SELECT COALESCE(MAX(version_no), 0) AS mx FROM contract_versions WHERE contract_id = ? AND stage = 'post_seal'",
            (contract_id,),
        ).fetchone()
        next_post_ver = int(max_ver_row["mx"]) + 1
        ver_cur = conn.execute(
            """
            INSERT INTO contract_versions (
                contract_id, version_no, stage, original_filename, file_path, file_ext,
                file_size_bytes, file_sha256, parser_engine, page_count, seal_detected,
                raw_text, normalized_text, clauses_json, text_simhash
            ) VALUES (?, ?, 'post_seal', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                contract_id,
                next_post_ver,
                st["filename"],
                st["file_path"],
                st["file_ext"],
                st["file_size_bytes"],
                st["file_sha256"],
                st["parser_engine"],
                st["page_count"],
                1 if st.get("seal_detected") else (0 if st.get("seal_detected") is False else None),
                st["raw_text"],
                st["normalized_text"],
                json.dumps(st["clauses"], ensure_ascii=False),
                st["text_simhash"],
            ),
        )
        post_ver_id = int(ver_cur.lastrowid)
        conn.execute("UPDATE contracts SET archived_version_id = ? WHERE id = ?", (post_ver_id, contract_id))

        # 3. 如有关联前置审批，保存盖章前后比对报告
        if st.get("matched_pre_version_id") and diff:
            conn.execute(
                """
                INSERT INTO diff_reports (
                    contract_id, source_version_id, target_version_id, diff_type,
                    similarity_score, substantive_count, fillin_count, noise_count,
                    diff_items_json, user_decision, override_reason
                ) VALUES (?, ?, ?, 'pre_vs_post_seal', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    contract_id,
                    st["matched_pre_version_id"],
                    post_ver_id,
                    float(diff.get("similarity_score", 0.0)),
                    int(diff.get("substantive_count", 0)),
                    int(diff.get("fillin_count", 0)),
                    int(diff.get("noise_count", 0)),
                    json.dumps(diff.get("items", []), ensure_ascii=False),
                    "force_saved" if st.get("override_diff") else "passed",
                    st.get("override_reason", ""),
                ),
            )

        # 4. 写入多方签约主体（并归一化入库 counterparties）
        conn.execute("DELETE FROM contract_parties WHERE contract_id = ?", (contract_id,))
        for idx, p in enumerate(payload.parties, 1):
            cp_id = None
            if not p.is_our_entity:
                cp_id = _upsert_counterparty(
                    conn,
                    name=p.party_name_raw,
                    bank_name=p.bank_name,
                    bank_account=p.bank_account,
                )
            conn.execute(
                """
                INSERT INTO contract_parties (
                    contract_id, party_role, is_our_entity, our_entity_id, counterparty_id,
                    party_name_raw, bank_name, bank_account, is_designated_payee, sort_order
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    contract_id,
                    p.party_role.strip(),
                    1 if p.is_our_entity else 0,
                    p.our_entity_id if p.is_our_entity else None,
                    cp_id,
                    p.party_name_raw.strip(),
                    p.bank_name.strip(),
                    p.bank_account.strip(),
                    1 if p.is_designated_payee else 0,
                    idx,
                ),
            )

        # 5. 写入收付款时间节点计划表
        conn.execute("DELETE FROM payment_schedules WHERE contract_id = ?", (contract_id,))
        for idx, s in enumerate(payload.schedules, 1):
            conn.execute(
                """
                INSERT INTO payment_schedules (
                    contract_id, seq_no, milestone_name, ratio_percent,
                    planned_amount_cents, due_date, trigger_condition, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'unpaid')
                """,
                (
                    contract_id,
                    s.seq_no or idx,
                    s.milestone_name.strip(),
                    s.ratio_percent,
                    int(s.planned_amount_cents),
                    s.due_date or None,
                    s.trigger_condition.strip(),
                ),
            )

        # 6. 若为补充协议，自动重算主合同生效总额
        new_master_eff = None
        if payload.contract_category == "supplement" and payload.parent_contract_id:
            new_master_eff = recalculate_master_effective_amount(conn, payload.parent_contract_id)
        elif payload.contract_category == "main":
            recalculate_master_effective_amount(conn, contract_id)

        # 7. 更新全文索引与审计日志
        _refresh_fts(conn, contract_id, st["normalized_text"])
        write_audit_log(
            conn,
            action="archive.force_save_commit" if st.get("override_diff") else "archive.commit",
            entity_type="contract",
            entity_id=contract_id,
            summary=(
                f"正式归档{'补充协议' if payload.contract_category == 'supplement' else '主合同'}《{payload.title}》"
                + (f"（主合同新总额 ¥{new_master_eff / 100:,.2f}）" if new_master_eff is not None else "")
            ),
            detail={
                "has_pre_seal_approval": has_pre_seal,
                "override_diff": bool(st.get("override_diff")),
                "override_reason": st.get("override_reason", ""),
                "amount_cents": amount_cents,
            },
        )

    _delete_staging(staging_id)
    with db_session() as conn:
        return get_archived_contract_detail(conn, contract_id)


def _row_to_summary(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    parties_by_cid: dict[int, list[str]] | None = None,
    sup_cnt_by_cid: dict[int, int] | None = None,
) -> ArchivedContractSummary:
    cid = int(row["id"])
    if parties_by_cid is not None:
        cp_names = parties_by_cid.get(cid, [])
    else:
        cp_rows = conn.execute(
            "SELECT party_name_raw FROM contract_parties WHERE contract_id = ? AND is_our_entity = 0 ORDER BY sort_order ASC",
            (cid,),
        ).fetchall()
        cp_names = [r["party_name_raw"] for r in cp_rows]

    if sup_cnt_by_cid is not None:
        sup_cnt = sup_cnt_by_cid.get(cid, 0)
    else:
        sup_cnt = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM contracts WHERE parent_contract_id = ? AND status IN ('archived', 'closed')",
                (cid,),
            ).fetchone()["cnt"]
        )
    return ArchivedContractSummary(
        id=cid,
        contract_no=row["contract_no"] or "",
        title=row["title"],
        our_entity_id=row["our_entity_id"],
        our_entity_name=row["our_entity_name"],
        contract_category=row["contract_category"],
        parent_contract_id=row["parent_contract_id"],
        status=row["status"],
        direction=row["direction"],
        is_multiparty=bool(row["is_multiparty"]),
        pricing_mode=row["pricing_mode"],
        original_amount_cents=int(row["original_amount_cents"]),
        effective_amount_cents=int(row["effective_amount_cents"]),
        subject_matter=row["subject_matter"] or "",
        effective_date=row["effective_date"],
        expiry_date=row["expiry_date"],
        has_pre_seal_approval=bool(row["has_pre_seal_approval"]),
        archived_with_diff_override=bool(row["archived_with_diff_override"]),
        diff_override_reason=row["diff_override_reason"] or "",
        supplement_count=int(sup_cnt),
        counterparty_names="、".join(cp_names),
        archived_version_id=row["archived_version_id"],
        created_at=row["created_at"],
    )


def list_archived_contracts(
    conn: sqlite3.Connection,
    *,
    our_entity_id: int | None = None,
    direction: str | None = None,
    category: str | None = None,
    keyword: str | None = None,
) -> list[ArchivedContractSummary]:
    sql = """
        SELECT c.*, COALESCE(e.name, '本公司') AS our_entity_name
        FROM contracts c
        LEFT JOIN our_entities e ON e.id = c.our_entity_id
        WHERE c.status IN ('archived', 'closed', 'terminated')
    """
    params: list[Any] = []
    if our_entity_id:
        sql += " AND c.our_entity_id = ?"
        params.append(our_entity_id)
    if direction and direction != "ALL":
        sql += " AND c.direction = ?"
        params.append(direction)
    if category and category != "ALL":
        sql += " AND c.contract_category = ?"
        params.append(category)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        sql += """
            AND (
                c.title LIKE ? OR c.contract_no LIKE ? OR c.subject_matter LIKE ?
                OR EXISTS (
                    SELECT 1 FROM contract_parties cp
                    WHERE cp.contract_id = c.id AND cp.party_name_raw LIKE ?
                )
            )
        """
        params.extend([kw, kw, kw, kw])
    sql += " ORDER BY c.id DESC"
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        return []

    parties_by_cid: dict[int, list[str]] = {}
    for pr in conn.execute(
        """
        SELECT contract_id, party_name_raw
        FROM contract_parties
        WHERE is_our_entity = 0
        ORDER BY contract_id, sort_order ASC, id ASC
        """
    ).fetchall():
        parties_by_cid.setdefault(int(pr["contract_id"]), []).append(pr["party_name_raw"])

    sup_cnt_by_cid = {
        int(sr["parent_contract_id"]): int(sr["cnt"])
        for sr in conn.execute(
            """
            SELECT parent_contract_id, COUNT(*) AS cnt
            FROM contracts
            WHERE parent_contract_id IS NOT NULL AND status IN ('archived', 'closed')
            GROUP BY parent_contract_id
            """
        ).fetchall()
    }
    return [_row_to_summary(conn, r, parties_by_cid=parties_by_cid, sup_cnt_by_cid=sup_cnt_by_cid) for r in rows]


def get_archived_contract_detail(conn: sqlite3.Connection, contract_id: int) -> ArchivedContractDetail:
    row = conn.execute(
        """
        SELECT c.*, COALESCE(e.name, '本公司') AS our_entity_name
        FROM contracts c
        LEFT JOIN our_entities e ON e.id = c.our_entity_id
        WHERE c.id = ?
        """,
        (contract_id,),
    ).fetchone()
    if not row:
        raise KeyError("合同不存在")
    summary = _row_to_summary(conn, row)

    p_rows = conn.execute(
        "SELECT * FROM contract_parties WHERE contract_id = ? ORDER BY sort_order ASC, id ASC",
        (contract_id,),
    ).fetchall()
    parties = [
        ArchivePartyInput(
            party_role=r["party_role"],
            party_name_raw=r["party_name_raw"],
            is_our_entity=bool(r["is_our_entity"]),
            our_entity_id=r["our_entity_id"],
            bank_name=r["bank_name"] or "",
            bank_account=r["bank_account"] or "",
            is_designated_payee=bool(r["is_designated_payee"]),
        )
        for r in p_rows
    ]

    s_rows = conn.execute(
        "SELECT * FROM payment_schedules WHERE contract_id = ? ORDER BY seq_no ASC, id ASC",
        (contract_id,),
    ).fetchall()
    paid_by_sch = {
        int(x["schedule_id"]): int(x["s"])
        for x in conn.execute(
            """
            SELECT schedule_id, COALESCE(SUM(amount_cents), 0) AS s
            FROM payment_applications
            WHERE contract_id = ? AND schedule_id IS NOT NULL AND status = 'paid'
            GROUP BY schedule_id
            """,
            (contract_id,),
        ).fetchall()
    }
    rec_by_sch = {
        int(x["schedule_id"]): int(x["s"])
        for x in conn.execute(
            """
            SELECT schedule_id, COALESCE(SUM(amount_cents), 0) AS s
            FROM receipt_records
            WHERE contract_id = ? AND schedule_id IS NOT NULL
            GROUP BY schedule_id
            """,
            (contract_id,),
        ).fetchall()
    }
    unallocated_receipt_cents = int(
        conn.execute(
            """
            SELECT COALESCE(SUM(amount_cents), 0) AS s
            FROM receipt_records
            WHERE contract_id = ? AND schedule_id IS NULL
            """,
            (contract_id,),
        ).fetchone()["s"]
    )
    schedules = []
    for r in s_rows:
        sid = int(r["id"])
        planned = int(r["planned_amount_cents"])
        executed = paid_by_sch.get(sid, 0) + rec_by_sch.get(sid, 0)
        rem = max(0, planned - executed)
        schedules.append(
            ArchiveScheduleInput(
                id=sid,
                seq_no=r["seq_no"],
                milestone_name=r["milestone_name"],
                ratio_percent=r["ratio_percent"],
                planned_amount_cents=planned,
                executed_amount_cents=executed,
                remaining_amount_cents=rem,
                status=r["status"] or "unpaid",
                due_date=r["due_date"],
                trigger_condition=r["trigger_condition"] or "",
            )
        )

    sup_rows = conn.execute(
        """
        SELECT c.*, COALESCE(e.name, '本公司') AS our_entity_name
        FROM contracts c
        LEFT JOIN our_entities e ON e.id = c.our_entity_id
        WHERE c.parent_contract_id = ? AND c.status IN ('archived', 'closed')
        ORDER BY c.id ASC
        """,
        (contract_id,),
    ).fetchall()
    supplements = [_row_to_summary(conn, r) for r in sup_rows]

    diff_row = conn.execute(
        """
        SELECT * FROM diff_reports
        WHERE contract_id = ? AND diff_type = 'pre_vs_post_seal'
        ORDER BY id DESC LIMIT 1
        """,
        (contract_id,),
    ).fetchone()
    diff_out = None
    if diff_row:
        diff_out = SmartDiffReportOut(
            similarity_score=float(diff_row["similarity_score"]),
            has_substantive_diff=int(diff_row["substantive_count"]) > 0,
            substantive_count=int(diff_row["substantive_count"]),
            fillin_count=int(diff_row["fillin_count"]),
            noise_count=int(diff_row["noise_count"]),
            summary="",
            items=json.loads(diff_row["diff_items_json"] or "[]"),
        )

    return ArchivedContractDetail(
        **summary.model_dump(),
        currency=row["currency"] or "CNY",
        tax_rate_percent=row["tax_rate_percent"],
        sign_date=row["sign_date"],
        warranty_end_date=row["warranty_end_date"],
        parties=parties,
        schedules=schedules,
        supplements=supplements,
        diff_report=diff_out,
        unallocated_receipt_cents=unallocated_receipt_cents,
    )


def get_version_file_path(conn: sqlite3.Connection, contract_id: int, version_id: int) -> tuple[Path, str]:
    row = conn.execute(
        "SELECT file_path, original_filename FROM contract_versions WHERE id = ? AND contract_id = ?",
        (version_id, contract_id),
    ).fetchone()
    if not row:
        raise KeyError("合同版本文件不存在")
    abs_path = (get_files_dir() / row["file_path"]).resolve()
    if not abs_path.exists() or get_files_dir().resolve() not in abs_path.parents:
        raise KeyError("本地原件文件缺失或路径非法")
    return abs_path, row["original_filename"]

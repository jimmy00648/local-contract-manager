"""Phase 1 盖章前合同审批核心服务：多轮版本快照、规则+LLM混合审查、修订复核、Word 批注导出与终稿锁定。"""

from __future__ import annotations

import io
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from docx.shared import Pt, RGBColor

from app.config import ensure_data_dirs, get_files_dir
from app.database import (
    DEFAULT_CUSTOM_PREFERENCES,
    db_session,
    get_setting,
    load_builtin_redlines,
    write_audit_log,
)
from app.schemas.review import (
    ClauseDiffItem,
    ClauseItem,
    ContractReviewLlmOutput,
    PossibleParentReview,
    ReviewDetailResponse,
    ReviewQueueItem,
    ReviewRiskOut,
    ReviewVersionSummary,
    RevisionDiffOut,
    RevisionRecheckLlmOutput,
)
from app.services.diff_engine import compute_clause_diff, simhash_similarity, text_jaccard_3gram
from app.services.llm_gateway import llm_gateway
from app.services.parser import ParsedDocument, ProgressCallback, document_parser
from app.services.rule_engine import run_redline_rules

_DIRECTION_STANCE = {
    "payable": "我方为付款方 / 采购方（重点防范预付过高、验收苛刻、税票缺失、对方免责与单方违约金）",
    "receivable": "我方为收款方 / 销售方（重点防范回款节点模糊、验收久拖不决、无限连带赔偿与知识产权过度让渡）",
    "bilateral": "双方双向合作（重点防范权责不对等与隐性续约）",
    "non_financial": "无金额协议（重点防范保密范围过宽、竞业限制与过高违约金）",
}


def _save_uploaded_file(content: bytes, sha256: str, filename: str, subdir: str = "pre_seal") -> str:
    ensure_data_dirs()
    month_dir = datetime.now(timezone.utc).strftime("%Y%m")
    safe_name = re.sub(r"[^\w\u4e00-\u9fff.\-]", "_", Path(filename).name)[:100]
    rel_path = Path(subdir) / month_dir / f"{sha256[:12]}_{safe_name}"
    abs_path = get_files_dir() / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    if not abs_path.exists():
        abs_path.write_bytes(content)
    return rel_path.as_posix()


def _resolve_our_entity(conn: sqlite3.Connection, our_entity_id: int | None) -> tuple[int | None, str]:
    if our_entity_id:
        row = conn.execute(
            "SELECT id, name FROM our_entities WHERE id = ? AND is_active = 1", (our_entity_id,)
        ).fetchone()
        if row:
            return row["id"], row["name"]
    row = conn.execute(
        "SELECT id, name FROM our_entities WHERE is_active = 1 ORDER BY is_default DESC, id ASC LIMIT 1"
    ).fetchone()
    if row:
        return row["id"], row["name"]
    return None, "本公司"


def _load_review_rule_settings(conn: sqlite3.Connection) -> tuple[set[str], str]:
    builtin = load_builtin_redlines()
    default_ids = [r["code"] for r in builtin if r.get("enabled_by_default", True)]
    stored = get_setting(
        conn,
        "review_rules",
        {
            "enabled_rule_ids": default_ids,
            "custom_preferences_text": DEFAULT_CUSTOM_PREFERENCES,
        },
    )
    return set(stored.get("enabled_rule_ids", default_ids)), str(
        stored.get("custom_preferences_text", DEFAULT_CUSTOM_PREFERENCES)
    )


def _find_possible_parent_reviews(
    conn: sqlite3.Connection,
    parsed: ParsedDocument,
    exclude_contract_id: int | None = None,
) -> list[PossibleParentReview]:
    rows = conn.execute(
        """
        SELECT c.id AS contract_id, c.title,
               v.version_no, v.normalized_text, v.text_simhash
        FROM contracts c
        JOIN contract_versions v ON v.id = (
            SELECT id FROM contract_versions
            WHERE contract_id = c.id AND stage = 'pre_seal'
            ORDER BY version_no DESC LIMIT 1
        )
        WHERE c.status IN ('pending_revision', 'reviewing')
        """
    ).fetchall()

    candidates: list[PossibleParentReview] = []
    for r in rows:
        if exclude_contract_id and r["contract_id"] == exclude_contract_id:
            continue
        sh_sim = simhash_similarity(parsed.text_simhash, r["text_simhash"] or "")
        jac = text_jaccard_3gram(parsed.normalized_text, r["normalized_text"] or "")
        score = round(0.65 * jac + 0.35 * sh_sim, 3)
        if score >= 0.38:
            candidates.append(
                PossibleParentReview(
                    contract_id=r["contract_id"],
                    title=r["title"],
                    latest_version_no=r["version_no"],
                    similarity=score,
                )
            )
    candidates.sort(key=lambda x: x.similarity, reverse=True)
    return candidates[:3]


def _guess_title_from_doc(parsed: ParsedDocument, title_hint: str | None) -> str:
    if title_hint and title_hint.strip():
        return title_hint.strip()
    for line in parsed.normalized_text.split("\n")[:5]:
        s = line.strip()
        if 4 <= len(s) <= 60 and any(k in s for k in ("合同", "协议", "委托书", "备忘录", "订单")):
            return s
    return Path(parsed.filename).stem


def _build_review_detail(
    conn: sqlite3.Connection,
    contract_id: int,
    *,
    llm_used: bool = True,
    llm_notice: str = "",
    possible_parents: list[PossibleParentReview] | None = None,
) -> ReviewDetailResponse:
    c = conn.execute(
        """
        SELECT c.*, COALESCE(e.name, '本公司') AS our_entity_name
        FROM contracts c
        LEFT JOIN our_entities e ON e.id = c.our_entity_id
        WHERE c.id = ?
        """,
        (contract_id,),
    ).fetchone()
    if not c:
        raise KeyError("合同不存在")

    cp_row = conn.execute(
        """
        SELECT party_name_raw FROM contract_parties
        WHERE contract_id = ? AND is_our_entity = 0
        ORDER BY sort_order ASC LIMIT 1
        """,
        (contract_id,),
    ).fetchone()
    counterparty_name = cp_row["party_name_raw"] if cp_row else "待确认相对方"

    ver_rows = conn.execute(
        """
        SELECT * FROM contract_versions
        WHERE contract_id = ? AND stage = 'pre_seal'
        ORDER BY version_no ASC
        """,
        (contract_id,),
    ).fetchall()
    if not ver_rows:
        raise ValueError("该合同尚无盖章前审阅版本")

    latest_ver = ver_rows[-1]
    versions = [
        ReviewVersionSummary(
            id=v["id"],
            version_no=v["version_no"],
            original_filename=v["original_filename"],
            parser_engine=v["parser_engine"],
            page_count=v["page_count"],
            file_sha256=v["file_sha256"],
            created_at=v["created_at"],
        )
        for v in ver_rows
    ]

    clauses = [ClauseItem(**cl) for cl in json.loads(latest_ver["clauses_json"] or "[]")]

    risk_rows = conn.execute(
        """
        SELECT * FROM review_risks
        WHERE version_id = ?
        ORDER BY
            CASE severity WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
            id ASC
        """,
        (latest_ver["id"],),
    ).fetchall()
    risks = [
        ReviewRiskOut(
            id=r["id"],
            version_id=r["version_id"],
            source=r["source"],
            rule_code=r["rule_code"] or "",
            severity=r["severity"],
            clause_id=r["clause_id"] or "",
            clause_ref=r["clause_ref"] or "",
            original_excerpt=r["original_excerpt"] or "",
            risk_desc=r["risk_desc"],
            suggestion=r["suggestion"],
            user_action=r["user_action"],
            ignore_reason=r["ignore_reason"] or "",
            resolved_by_version_id=r["resolved_by_version_id"],
            updated_at=r["updated_at"],
        )
        for r in risk_rows
    ]

    # 查找当前最新版本的修订比对报告（若 v2+）
    latest_diff: RevisionDiffOut | None = None
    diff_row = conn.execute(
        """
        SELECT d.*, sv.version_no AS src_no, tv.version_no AS tgt_no
        FROM diff_reports d
        JOIN contract_versions sv ON sv.id = d.source_version_id
        JOIN contract_versions tv ON tv.id = d.target_version_id
        WHERE d.contract_id = ? AND d.target_version_id = ? AND d.diff_type = 'pre_seal_revision'
        ORDER BY d.id DESC LIMIT 1
        """,
        (contract_id, latest_ver["id"]),
    ).fetchone()
    if diff_row:
        diff_items = [ClauseDiffItem(**it) for it in json.loads(diff_row["diff_items_json"] or "[]")]
        latest_diff = RevisionDiffOut(
            id=diff_row["id"],
            source_version_no=diff_row["src_no"],
            target_version_no=diff_row["tgt_no"],
            similarity_score=float(diff_row["similarity_score"]),
            changed_clause_count=int(diff_row["substantive_count"]),
            items=diff_items,
        )

    unresolved = [r for r in risks if r.user_action in ("pending", "modify")]
    if c["status"] == "approved_pre_seal":
        can_approve = False
        block_reason = "该合同已通过盖章前审批"
    elif unresolved:
        pending_cnt = sum(1 for r in unresolved if r.user_action == "pending")
        modify_cnt = sum(1 for r in unresolved if r.user_action == "modify")
        can_approve = False
        parts = []
        if pending_cnt:
            parts.append(f"{pending_cnt} 条风险待处置")
        if modify_cnt:
            parts.append(f"{modify_cnt} 条标记为“去修改”（需上传修订版复核）")
        block_reason = "尚有 " + "、".join(parts)
    else:
        can_approve = True
        block_reason = ""

    return ReviewDetailResponse(
        contract_id=c["id"],
        title=c["title"],
        our_entity_id=c["our_entity_id"],
        our_entity_name=c["our_entity_name"],
        counterparty_name=counterparty_name,
        direction=c["direction"],
        status=c["status"],
        latest_version_id=latest_ver["id"],
        latest_version_no=latest_ver["version_no"],
        versions=versions,
        clauses=clauses,
        risks=risks,
        latest_diff=latest_diff,
        can_approve=can_approve,
        approve_block_reason=block_reason,
        llm_used=llm_used,
        llm_notice=llm_notice,
        possible_parent_reviews=possible_parents or [],
    )


def list_reviews(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    our_entity_id: int | None = None,
) -> list[ReviewQueueItem]:
    sql = """
        SELECT c.id AS contract_id, c.title, c.our_entity_id, c.direction, c.status, c.updated_at,
               COALESCE(e.name, '本公司') AS our_entity_name,
               COALESCE((
                   SELECT party_name_raw FROM contract_parties
                   WHERE contract_id = c.id AND is_our_entity = 0
                   ORDER BY sort_order ASC LIMIT 1
               ), '待确认相对方') AS counterparty_name,
               v.id AS latest_ver_id, v.version_no AS latest_version_no
        FROM contracts c
        LEFT JOIN our_entities e ON e.id = c.our_entity_id
        JOIN contract_versions v ON v.id = (
            SELECT id FROM contract_versions
            WHERE contract_id = c.id AND stage = 'pre_seal'
            ORDER BY version_no DESC LIMIT 1
        )
        WHERE c.status IN ('reviewing', 'pending_revision', 'approved_pre_seal')
    """
    params: list[Any] = []
    if status and status != "ALL":
        sql += " AND c.status = ?"
        params.append(status)
    if our_entity_id:
        sql += " AND c.our_entity_id = ?"
        params.append(our_entity_id)
    sql += " ORDER BY c.updated_at DESC, c.id DESC"

    rows = conn.execute(sql, params).fetchall()
    items: list[ReviewQueueItem] = []
    for r in rows:
        counts = conn.execute(
            """
            SELECT user_action, COUNT(*) AS cnt
            FROM review_risks
            WHERE version_id = ?
            GROUP BY user_action
            """,
            (r["latest_ver_id"],),
        ).fetchall()
        c_map = {x["user_action"]: x["cnt"] for x in counts}
        p_cnt = c_map.get("pending", 0)
        m_cnt = c_map.get("modify", 0)
        i_cnt = c_map.get("ignore", 0)
        res_cnt = c_map.get("resolved", 0)
        items.append(
            ReviewQueueItem(
                contract_id=r["contract_id"],
                title=r["title"],
                our_entity_id=r["our_entity_id"],
                our_entity_name=r["our_entity_name"],
                counterparty_name=r["counterparty_name"],
                direction=r["direction"],
                status=r["status"],
                latest_version_no=r["latest_version_no"],
                pending_risk_count=p_cnt,
                modify_risk_count=m_cnt,
                ignored_risk_count=i_cnt,
                resolved_risk_count=res_cnt,
                total_risk_count=p_cnt + m_cnt + i_cnt + res_cnt,
                updated_at=r["updated_at"],
            )
        )
    return items


def get_review_detail(conn: sqlite3.Connection, contract_id: int) -> ReviewDetailResponse:
    return _build_review_detail(conn, contract_id)


async def upload_new_review(
    *,
    content: bytes | None = None,
    filename: str = "",
    files: list[tuple[bytes, str]] | None = None,
    our_entity_id: int | None = None,
    direction_hint: str | None = None,
    title_hint: str | None = None,
    progress_cb: ProgressCallback | None = None,
) -> ReviewDetailResponse:
    file_list = files if files else ([(content, filename)] if content is not None else [])
    parsed, bundled_bytes, bundled_name = await document_parser.parse_files(
        file_list, progress_cb=progress_cb, progress_start=10, progress_end=52
    )
    rel_path = _save_uploaded_file(bundled_bytes, parsed.file_sha256, bundled_name, subdir="pre_seal")

    if progress_cb:
        progress_cb(58, "正在执行本地红线规则扫描与历史待修合同检索...")

    with db_session() as conn:
        resolved_ent_id, resolved_ent_name = _resolve_our_entity(conn, our_entity_id)
        enabled_rule_ids, custom_prefs = _load_review_rule_settings(conn)
        possible_parents = _find_possible_parent_reviews(conn, parsed)

    direction = direction_hint if direction_hint in _DIRECTION_STANCE else "payable"
    title = _guess_title_from_doc(parsed, title_hint)
    inferred_counterparty = "待确认相对方"

    # 1. 先执行确定性规则引擎
    rule_hits = run_redline_rules(
        normalized_text=parsed.normalized_text,
        clauses=parsed.clauses,
        direction=direction,
        enabled_rule_ids=enabled_rule_ids,
    )

    # 2. 调用大模型执行深度语义审查（如未配置 API Key 或网络异常，则降级为仅规则引擎并提示）
    if progress_cb:
        progress_cb(68, "正在调用大模型进行条款风险深度审查（耗时视模型速度而定）...")
    llm_risks: list[dict[str, Any]] = []
    llm_used = True
    llm_notice = ""
    try:
        clauses_payload = json.dumps(parsed.clauses[:40], ensure_ascii=False)
        user_prompt = llm_gateway.render_prompt(
            "pre_seal_review",
            {
                "our_entity_name": resolved_ent_name,
                "stance": _DIRECTION_STANCE.get(direction, _DIRECTION_STANCE["payable"]),
                "company_preferences": custom_prefs,
                "clauses_json": clauses_payload,
            },
        )
        llm_out = await llm_gateway.invoke_structured(
            schema_cls=ContractReviewLlmOutput,
            system_prompt="你是专业中国商事合同审查顾问，请严格按要求返回 JSON。",
            user_prompt=user_prompt,
        )
        if llm_out.inferred_title and not title_hint:
            title = llm_out.inferred_title.strip()[:120]
        if llm_out.inferred_direction and not direction_hint:
            direction = llm_out.inferred_direction
        if llm_out.inferred_counterparty:
            inferred_counterparty = llm_out.inferred_counterparty.strip()[:120]
        for rk in llm_out.risks:
            llm_risks.append(rk.model_dump())
    except Exception as exc:
        llm_used = False
        llm_notice = f"大模型未就绪，本次仅使用本地红线规则引擎完成基础审查（原因：{exc}）"

    # 3. 写入数据库（单事务）
    with db_session() as conn:
        cur = conn.execute(
            """
            INSERT INTO contracts (title, our_entity_id, contract_category, status, direction)
            VALUES (?, ?, 'main', 'reviewing', ?)
            """,
            (title, resolved_ent_id, direction),
        )
        contract_id = int(cur.lastrowid)

        # 写入基础双方记录
        conn.execute(
            """
            INSERT INTO contract_parties (contract_id, party_role, is_our_entity, our_entity_id, party_name_raw, sort_order)
            VALUES (?, '我方主体', 1, ?, ?, 1)
            """,
            (contract_id, resolved_ent_id, resolved_ent_name),
        )
        conn.execute(
            """
            INSERT INTO contract_parties (contract_id, party_role, is_our_entity, party_name_raw, sort_order)
            VALUES (?, '相对方', 0, ?, 2)
            """,
            (contract_id, inferred_counterparty),
        )

        ver_cur = conn.execute(
            """
            INSERT INTO contract_versions (
                contract_id, version_no, stage, original_filename, file_path, file_ext,
                file_size_bytes, file_sha256, parser_engine, page_count, seal_detected,
                raw_text, normalized_text, clauses_json, text_simhash
            ) VALUES (?, 1, 'pre_seal', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                contract_id,
                parsed.filename,
                rel_path,
                parsed.file_ext,
                parsed.file_size_bytes,
                parsed.file_sha256,
                parsed.parser_engine,
                parsed.page_count,
                1 if parsed.seal_detected else (0 if parsed.seal_detected is False else None),
                parsed.raw_text,
                parsed.normalized_text,
                json.dumps(parsed.clauses, ensure_ascii=False),
                parsed.text_simhash,
            ),
        )
        version_id = int(ver_cur.lastrowid)

        for hit in rule_hits:
            conn.execute(
                """
                INSERT INTO review_risks (
                    version_id, source, rule_code, severity, clause_id, clause_ref,
                    original_excerpt, risk_desc, suggestion, user_action
                ) VALUES (?, 'rule_engine', ?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    version_id,
                    hit.rule_code,
                    hit.severity,
                    hit.clause_id,
                    hit.clause_ref,
                    hit.original_excerpt,
                    hit.risk_desc,
                    hit.suggestion,
                ),
            )

        for rk in llm_risks:
            conn.execute(
                """
                INSERT INTO review_risks (
                    version_id, source, rule_code, severity, clause_id, clause_ref,
                    original_excerpt, risk_desc, suggestion, user_action
                ) VALUES (?, 'llm', '', ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    version_id,
                    rk["severity"],
                    rk.get("clause_id", ""),
                    rk.get("clause_ref", ""),
                    rk.get("original_excerpt", "")[:120],
                    rk["risk_desc"],
                    rk["suggestion"],
                ),
            )

        write_audit_log(
            conn,
            action="review.upload",
            entity_type="contract",
            entity_id=contract_id,
            summary=f"上传待审合同《{title}》v1（规则命中 {len(rule_hits)} 条，LLM 识别 {len(llm_risks)} 条）",
            detail={"filename": bundled_name, "file_count": len(file_list), "llm_used": llm_used},
        )

        return _build_review_detail(
            conn,
            contract_id,
            llm_used=llm_used,
            llm_notice=llm_notice,
            possible_parents=possible_parents,
        )


def update_risk_action(
    conn: sqlite3.Connection,
    *,
    contract_id: int,
    risk_id: int,
    user_action: str,
    ignore_reason: str = "",
) -> ReviewDetailResponse:
    c = conn.execute("SELECT status, title FROM contracts WHERE id = ?", (contract_id,)).fetchone()
    if not c:
        raise KeyError("合同不存在")
    if c["status"] == "approved_pre_seal":
        raise ValueError("该合同已通过盖章前审批，无法再修改风险处置状态")

    latest_ver = conn.execute(
        """
        SELECT id, version_no FROM contract_versions
        WHERE contract_id = ? AND stage = 'pre_seal'
        ORDER BY version_no DESC LIMIT 1
        """,
        (contract_id,),
    ).fetchone()
    if not latest_ver:
        raise ValueError("缺少盖章前版本记录")

    risk = conn.execute(
        "SELECT * FROM review_risks WHERE id = ? AND version_id = ?",
        (risk_id, latest_ver["id"]),
    ).fetchone()
    if not risk:
        raise KeyError("风险项不存在或不属于当前最新版本")
    if risk["user_action"] == "resolved":
        raise ValueError("该风险项已在新版本中复核解决，无需重复处置")

    conn.execute(
        """
        UPDATE review_risks
        SET user_action = ?, ignore_reason = ?,
            updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        WHERE id = ?
        """,
        (user_action, ignore_reason.strip() if user_action == "ignore" else "", risk_id),
    )

    # 只要最新一版存在任意“去修改”，自动切换为 pending_revision（锁定快照等待重传比对）
    modify_cnt = conn.execute(
        "SELECT COUNT(*) AS cnt FROM review_risks WHERE version_id = ? AND user_action = 'modify'",
        (latest_ver["id"],),
    ).fetchone()["cnt"]
    new_status = "pending_revision" if modify_cnt > 0 else "reviewing"
    conn.execute(
        """
        UPDATE contracts
        SET status = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        WHERE id = ?
        """,
        (new_status, contract_id),
    )

    write_audit_log(
        conn,
        action=f"review.risk_{user_action}",
        entity_type="contract",
        entity_id=contract_id,
        summary=f"处置风险 #{risk_id}（{risk['clause_ref']}）为 {user_action}",
        detail={"risk_id": risk_id, "ignore_reason": ignore_reason, "new_contract_status": new_status},
    )
    return _build_review_detail(conn, contract_id)


async def upload_revision(
    *,
    contract_id: int,
    content: bytes | None = None,
    filename: str = "",
    files: list[tuple[bytes, str]] | None = None,
    progress_cb: ProgressCallback | None = None,
) -> ReviewDetailResponse:
    file_list = files if files else ([(content, filename)] if content is not None else [])
    parsed, bundled_bytes, bundled_name = await document_parser.parse_files(
        file_list, progress_cb=progress_cb, progress_start=10, progress_end=50
    )
    rel_path = _save_uploaded_file(bundled_bytes, parsed.file_sha256, bundled_name, subdir="pre_seal")
    if progress_cb:
        progress_cb(58, "正在执行新旧版本条款差异比对...")

    with db_session() as conn:
        c = conn.execute(
            """
            SELECT c.*, COALESCE(e.name, '本公司') AS our_entity_name
            FROM contracts c
            LEFT JOIN our_entities e ON e.id = c.our_entity_id
            WHERE c.id = ?
            """,
            (contract_id,),
        ).fetchone()
        if not c:
            raise KeyError("合同不存在")
        if c["status"] not in ("reviewing", "pending_revision"):
            raise ValueError(f"当前合同状态（{c['status']}）不允许上传盖章前修订版")

        prev_ver = conn.execute(
            """
            SELECT * FROM contract_versions
            WHERE contract_id = ? AND stage = 'pre_seal'
            ORDER BY version_no DESC LIMIT 1
            """,
            (contract_id,),
        ).fetchone()
        prev_risks = conn.execute(
            "SELECT * FROM review_risks WHERE version_id = ? ORDER BY id ASC",
            (prev_ver["id"],),
        ).fetchall()
        enabled_rule_ids, custom_prefs = _load_review_rule_settings(conn)

    old_clauses = json.loads(prev_ver["clauses_json"] or "[]")
    diff_result = compute_clause_diff(old_clauses, parsed.clauses)
    changed_clause_ids = {
        it["clause_id"] for it in diff_result["items"] if it["status"] != "equal"
    }
    changed_refs = {it["ref"] for it in diff_result["items"] if it["status"] != "equal"}

    # 在新版本上先跑确定性规则引擎
    new_rule_hits = run_redline_rules(
        normalized_text=parsed.normalized_text,
        clauses=parsed.clauses,
        direction=c["direction"],
        enabled_rule_ids=enabled_rule_ids,
    )
    new_rule_codes_still_violated = {h.rule_code for h in new_rule_hits}

    modify_risks = [dict(r) for r in prev_risks if r["user_action"] == "modify"]
    llm_recheck_map: dict[int, tuple[bool, str]] = {}
    llm_new_risks: list[dict[str, Any]] = []
    llm_used = True
    llm_notice = ""

    if modify_risks:
        if progress_cb:
            progress_cb(70, "正在调用大模型复核上轮待修改风险项是否改到位...")
        try:
            changed_diffs = [it for it in diff_result["items"] if it["status"] != "equal"]
            user_prompt = llm_gateway.render_prompt(
                "revision_recheck",
                {
                    "our_entity_name": c["our_entity_name"],
                    "stance": _DIRECTION_STANCE.get(c["direction"], _DIRECTION_STANCE["payable"]),
                    "company_preferences": custom_prefs,
                    "modify_risks_json": json.dumps(
                        [
                            {
                                "risk_id": r["id"],
                                "clause_id": r["clause_id"],
                                "clause_ref": r["clause_ref"],
                                "risk_desc": r["risk_desc"],
                                "suggestion": r["suggestion"],
                            }
                            for r in modify_risks
                        ],
                        ensure_ascii=False,
                    ),
                    "diff_summary_json": json.dumps(changed_diffs[:25], ensure_ascii=False),
                    "new_clauses_json": json.dumps(parsed.clauses[:40], ensure_ascii=False),
                },
            )
            recheck_out = await llm_gateway.invoke_structured(
                schema_cls=RevisionRecheckLlmOutput,
                system_prompt="你是严谨的中国商事合同修订复核专家，请严格输出 JSON。",
                user_prompt=user_prompt,
            )
            for item in recheck_out.recheck_results:
                llm_recheck_map[item.risk_id] = (item.is_resolved, item.recheck_comment)
            llm_new_risks = [rk.model_dump() for rk in recheck_out.new_risks]
        except Exception as exc:
            llm_used = False
            llm_notice = f"大模型复核未就绪，已使用确定性条款比对与红线规则自动复核（原因：{exc}）"

    with db_session() as conn:
        new_version_no = int(prev_ver["version_no"]) + 1
        ver_cur = conn.execute(
            """
            INSERT INTO contract_versions (
                contract_id, version_no, stage, original_filename, file_path, file_ext,
                file_size_bytes, file_sha256, parser_engine, page_count, seal_detected,
                raw_text, normalized_text, clauses_json, text_simhash
            ) VALUES (?, ?, 'pre_seal', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                contract_id,
                new_version_no,
                parsed.filename,
                rel_path,
                parsed.file_ext,
                parsed.file_size_bytes,
                parsed.file_sha256,
                parsed.parser_engine,
                parsed.page_count,
                1 if parsed.seal_detected else (0 if parsed.seal_detected is False else None),
                parsed.raw_text,
                parsed.normalized_text,
                json.dumps(parsed.clauses, ensure_ascii=False),
                parsed.text_simhash,
            ),
        )
        new_ver_id = int(ver_cur.lastrowid)

        # 保存修订比对报告
        conn.execute(
            """
            INSERT INTO diff_reports (
                contract_id, source_version_id, target_version_id, diff_type,
                similarity_score, substantive_count, fillin_count, noise_count,
                diff_items_json, user_decision
            ) VALUES (?, ?, ?, 'pre_seal_revision', ?, ?, 0, 0, ?, 'passed')
            """,
            (
                contract_id,
                prev_ver["id"],
                new_ver_id,
                diff_result["similarity_score"],
                diff_result["changed_clause_count"],
                json.dumps(diff_result["items"], ensure_ascii=False),
            ),
        )

        # 结转并复核上轮风险项
        existing_rule_codes_inserted: set[str] = set()
        for pr in prev_risks:
            old_action = pr["user_action"]
            new_action = old_action
            resolved_by = pr["resolved_by_version_id"]
            risk_desc = pr["risk_desc"]

            if old_action == "ignore":
                new_action = "ignore"
            elif old_action == "resolved":
                new_action = "resolved"
            elif old_action == "modify":
                if pr["id"] in llm_recheck_map:
                    is_res, comment = llm_recheck_map[pr["id"]]
                    if is_res:
                        new_action = "resolved"
                        resolved_by = new_ver_id
                    else:
                        new_action = "pending"
                        if comment:
                            risk_desc = f"{pr['risk_desc']}（v{new_version_no} 复核未通过：{comment}）"
                else:
                    # 确定性兜底复核：若为规则引擎项且新版本不再触发，或对应条款已发生实质改动则判为已修改解决
                    if pr["source"] == "rule_engine" and pr["rule_code"]:
                        if pr["rule_code"] not in new_rule_codes_still_violated:
                            new_action = "resolved"
                            resolved_by = new_ver_id
                        else:
                            new_action = "pending"
                    elif (
                        pr["clause_id"] in changed_clause_ids
                        or pr["clause_ref"] in changed_refs
                        or diff_result["changed_clause_count"] > 0
                    ):
                        new_action = "resolved"
                        resolved_by = new_ver_id
                    else:
                        new_action = "pending"

            if pr["rule_code"]:
                existing_rule_codes_inserted.add(pr["rule_code"])

            conn.execute(
                """
                INSERT INTO review_risks (
                    version_id, source, rule_code, severity, clause_id, clause_ref,
                    original_excerpt, risk_desc, suggestion, user_action, ignore_reason, resolved_by_version_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_ver_id,
                    pr["source"],
                    pr["rule_code"],
                    pr["severity"],
                    pr["clause_id"],
                    pr["clause_ref"],
                    pr["original_excerpt"],
                    risk_desc,
                    pr["suggestion"],
                    new_action,
                    pr["ignore_reason"],
                    resolved_by,
                ),
            )

        # 追加新版本中新触发的红线规则与 LLM 新发现风险
        for hit in new_rule_hits:
            if hit.rule_code in existing_rule_codes_inserted:
                continue
            conn.execute(
                """
                INSERT INTO review_risks (
                    version_id, source, rule_code, severity, clause_id, clause_ref,
                    original_excerpt, risk_desc, suggestion, user_action
                ) VALUES (?, 'rule_engine', ?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    new_ver_id,
                    hit.rule_code,
                    hit.severity,
                    hit.clause_id,
                    hit.clause_ref,
                    hit.original_excerpt,
                    hit.risk_desc,
                    hit.suggestion,
                ),
            )

        for rk in llm_new_risks:
            conn.execute(
                """
                INSERT INTO review_risks (
                    version_id, source, rule_code, severity, clause_id, clause_ref,
                    original_excerpt, risk_desc, suggestion, user_action
                ) VALUES (?, 'llm', '', ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    new_ver_id,
                    rk["severity"],
                    rk.get("clause_id", ""),
                    rk.get("clause_ref", ""),
                    rk.get("original_excerpt", "")[:120],
                    f"[v{new_version_no} 新增风险] {rk['risk_desc']}",
                    rk["suggestion"],
                ),
            )

        conn.execute(
            """
            UPDATE contracts
            SET status = 'reviewing', updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE id = ?
            """,
            (contract_id,),
        )
        write_audit_log(
            conn,
            action="review.upload_revision",
            entity_type="contract",
            entity_id=contract_id,
            summary=f"上传修订版 v{new_version_no}（共 {diff_result['changed_clause_count']} 处条款变更）",
            detail={"version_no": new_version_no, "changed_clauses": diff_result["changed_clause_count"]},
        )

        return _build_review_detail(conn, contract_id, llm_used=llm_used, llm_notice=llm_notice)


def approve_pre_seal(
    conn: sqlite3.Connection,
    *,
    contract_id: int,
    confirm_note: str = "",
) -> ReviewDetailResponse:
    detail = _build_review_detail(conn, contract_id)
    if detail.status == "approved_pre_seal":
        return detail
    if not detail.can_approve:
        raise ValueError(f"无法通过审批：{detail.approve_block_reason}")

    conn.execute(
        """
        UPDATE contracts
        SET status = 'approved_pre_seal',
            has_pre_seal_approval = 1,
            approved_pre_seal_version_id = ?,
            updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        WHERE id = ?
        """,
        (detail.latest_version_id, contract_id),
    )
    write_audit_log(
        conn,
        action="review.approve",
        entity_type="contract",
        entity_id=contract_id,
        summary=f"审批通过并锁定待盖章终稿《{detail.title}》v{detail.latest_version_no}",
        detail={"version_id": detail.latest_version_id, "confirm_note": confirm_note},
    )
    return _build_review_detail(conn, contract_id)


def export_review_comments(
    conn: sqlite3.Connection,
    *,
    contract_id: int,
    fmt: str = "docx",
) -> tuple[bytes, str, str]:
    detail = _build_review_detail(conn, contract_id)
    safe_title = re.sub(r"[^\w\u4e00-\u9fff\-]", "_", detail.title)[:50]

    sev_label = {"high": "高危", "medium": "中危", "low": "低危"}
    act_label = {"pending": "待处置", "modify": "需修改", "ignore": "已忽略", "resolved": "已修改通过"}

    if fmt == "markdown":
        lines = [
            f"# 合同审查意见单：{detail.title}（v{detail.latest_version_no}）",
            "",
            f"- **我方主体**：{detail.our_entity_name}",
            f"- **相对方**：{detail.counterparty_name}",
            f"- **当前状态**：{detail.status}",
            f"- **风险总数**：{len(detail.risks)} 条",
            "",
            "## 审查风险与修改建议清单",
            "",
        ]
        for idx, r in enumerate(detail.risks, 1):
            lines.extend(
                [
                    f"### {idx}. [{sev_label[r.severity]}] {r.clause_ref}（{act_label[r.user_action]}）",
                    f"- **来源**：{'红线规则引擎' if r.source == 'rule_engine' else '大模型审查'}",
                    f"- **原文摘录**：{r.original_excerpt}",
                    f"- **风险说明**：{r.risk_desc}",
                    f"- **修改建议**：{r.suggestion}",
                ]
            )
            if r.ignore_reason:
                lines.append(f"- **忽略备注**：{r.ignore_reason}")
            lines.append("")
        md_bytes = "\n".join(lines).encode("utf-8")
        return md_bytes, f"{safe_title}_v{detail.latest_version_no}_审查意见.md", "text/markdown; charset=utf-8"

    # 生成 Word 审阅批注稿（兼容 Word / WPS / LibreOffice）
    doc = DocxDocument()
    doc.add_heading(f"合同审阅批注稿：{detail.title}", level=1)
    meta = doc.add_paragraph()
    meta.add_run(
        f"版本：v{detail.latest_version_no}   |   我方主体：{detail.our_entity_name}   |   "
        f"相对方：{detail.counterparty_name}   |   共识别风险 {len(detail.risks)} 条"
    ).font.size = Pt(10)

    # 风险总览表
    doc.add_heading("一、风险处置与修改建议汇总", level=2)
    table = doc.add_table(rows=1, cols=5)
    table.style = "Table Grid"
    headers = ["级别", "条款定位", "风险说明", "建议修改为", "当前状态"]
    for i, h in enumerate(headers):
        table.rows[0].cells[i].text = h
    for r in detail.risks:
        row_cells = table.add_row().cells
        row_cells[0].text = sev_label[r.severity]
        row_cells[1].text = r.clause_ref
        row_cells[2].text = r.risk_desc
        row_cells[3].text = r.suggestion
        row_cells[4].text = act_label[r.user_action] + (f"（{r.ignore_reason}）" if r.ignore_reason else "")

    # 正文 + 逐条内嵌醒目批注块
    doc.add_heading("二、合同正文与逐条审阅批注", level=2)
    risks_by_clause: dict[str, list[ReviewRiskOut]] = {}
    for r in detail.risks:
        risks_by_clause.setdefault(r.clause_id, []).append(r)

    for cl in detail.clauses:
        p = doc.add_paragraph()
        run_ref = p.add_run(f"{cl.ref}\n")
        run_ref.bold = True
        p.add_run(cl.text)

        for rk in risks_by_clause.get(cl.clause_id, []):
            note_p = doc.add_paragraph()
            note_p.paragraph_format.left_indent = Pt(18)
            tag_run = note_p.add_run(f"【批注 · {sev_label[rk.severity]} · {act_label[rk.user_action]}】")
            tag_run.bold = True
            tag_run.font.color.rgb = (
                RGBColor(0xE1, 0x1D, 0x48) if rk.severity == "high" else RGBColor(0xD9, 0x77, 0x06)
            )
            note_p.add_run(f" 风险：{rk.risk_desc}\n建议修改为：{rk.suggestion}")

    out_buf = io.BytesIO()
    doc.save(out_buf)
    return (
        out_buf.getvalue(),
        f"{safe_title}_v{detail.latest_version_no}_审阅批注.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )

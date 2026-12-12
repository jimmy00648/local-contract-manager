"""Phase 3 资金执行服务：付款申请单 OCR 识别、四重确定性风控防线、状态流转与轻量收款登记。"""

from __future__ import annotations

import difflib
import json
import re
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.config import ensure_data_dirs, get_files_dir
from app.database import db_session, write_audit_log
from app.schemas.finance import (
    PaymentApplicationOut,
    PaymentCandidateContract,
    PaymentCreateRequest,
    PaymentGuardrailAlert,
    PaymentGuardrailCheckRequest,
    PaymentGuardrailResult,
    PaymentScanLlmOutput,
    PaymentScanResponse,
    ReceiptCreateRequest,
    ReceiptRecordOut,
)
from app.services.archive_svc import normalize_company_name
from app.services.diff_engine import extract_contract_no_hint
from app.services.llm_gateway import llm_gateway
from app.services.parser import ProgressCallback, document_parser


def _yuan_to_cents(val: Decimal | float | int | str) -> int:
    try:
        dec = Decimal(str(val).replace(",", "").strip())
        return int((dec * Decimal("100")).quantize(Decimal("1")))
    except Exception:
        return 0


def _norm_account(acc: str) -> str:
    return re.sub(r"[\s\-_]+", "", (acc or "").strip())


def _save_payment_scan_file(content: bytes, sha256: str, filename: str) -> str:
    ensure_data_dirs()
    month_dir = datetime.now(timezone.utc).strftime("%Y%m")
    safe_name = re.sub(r"[^\w\u4e00-\u9fff.\-]", "_", Path(filename).name)[:100]
    rel_path = Path("payments") / month_dir / f"{sha256[:12]}_{safe_name}"
    abs_path = get_files_dir() / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    if not abs_path.exists():
        abs_path.write_bytes(content)
    return rel_path.as_posix()


def _get_contract_payee_baseline(conn: sqlite3.Connection, contract_id: int) -> tuple[str, str, int | None]:
    """返回归档合同约定的 (收款单位名, 约定收款银行账号, counterparty_id)。"""
    rows = conn.execute(
        """
        SELECT cp.party_name_raw, cp.bank_account, cp.counterparty_id, cp.is_designated_payee,
               COALESCE(c.default_bank_account, '') AS cp_default_bank
        FROM contract_parties cp
        LEFT JOIN counterparties c ON c.id = cp.counterparty_id
        WHERE cp.contract_id = ? AND cp.is_our_entity = 0
        ORDER BY cp.is_designated_payee DESC, cp.sort_order ASC, cp.id ASC
        """,
        (contract_id,),
    ).fetchall()
    if not rows:
        return "", "", None
    r = rows[0]
    bank = (r["bank_account"] or r["cp_default_bank"] or "").strip()
    return (r["party_name_raw"] or "").strip(), bank, r["counterparty_id"]


def evaluate_payment_guardrails(
    conn: sqlite3.Connection,
    req: PaymentGuardrailCheckRequest,
) -> PaymentGuardrailResult:
    """
    四重确定性财务风控防线（全部使用整数分，零浮点误差）：
    1. 超合同生效总额（已实付 + 在途待打款 + 本次申请 > effective_amount_cents，仅 fixed_amount 生效）
    2. 超对应付款节点余额
    3. 收款户名 / 银行账号与归档合同约定不一致（防篡改/防诈骗）
    4. 7 天内同合同同金额疑似重复申请
    """
    c = conn.execute("SELECT * FROM contracts WHERE id = ?", (req.contract_id,)).fetchone()
    if not c:
        raise KeyError("匹配的归档合同不存在")

    paid_cents = int(
        conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM payment_applications WHERE contract_id = ? AND status = 'paid'",
            (req.contract_id,),
        ).fetchone()["s"]
    )
    inflight_cents = int(
        conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM payment_applications WHERE contract_id = ? AND status IN ('pending', 'approved')",
            (req.contract_id,),
        ).fetchone()["s"]
    )

    eff_cents = int(c["effective_amount_cents"])
    projected_cents = paid_cents + inflight_cents + int(req.amount_cents)
    pricing_mode = c["pricing_mode"]

    expected_payee, expected_bank, _ = _get_contract_payee_baseline(conn, req.contract_id)
    alerts: list[PaymentGuardrailAlert] = []
    is_over_contract = False
    is_over_schedule = False
    is_account_mismatch = False
    is_dup = False

    # 防线 1：超合同生效总额
    if pricing_mode == "fixed_amount" and req.amount_cents > 0 and projected_cents > eff_cents:
        is_over_contract = True
        over_cents = projected_cents - eff_cents
        alerts.append(
            PaymentGuardrailAlert(
                code="OVER_CONTRACT_LIMIT",
                level="rose",
                title="超合同生效总额预警",
                detail=(
                    f"历史已实付 ¥{paid_cents / 100:,.2f} + 在途待打款 ¥{inflight_cents / 100:,.2f} + "
                    f"本次申请 ¥{req.amount_cents / 100:,.2f} = ¥{projected_cents / 100:,.2f}，"
                    f"超出合同生效总额（¥{eff_cents / 100:,.2f}）计 ¥{over_cents / 100:,.2f}！"
                ),
            )
        )

    # 防线 2：超对应付款节点余额
    if req.schedule_id and req.amount_cents > 0:
        sch = conn.execute(
            "SELECT * FROM payment_schedules WHERE id = ? AND contract_id = ?",
            (req.schedule_id, req.contract_id),
        ).fetchone()
        if sch:
            sch_used = int(
                conn.execute(
                    """
                    SELECT COALESCE(SUM(amount_cents), 0) AS s
                    FROM payment_applications
                    WHERE schedule_id = ? AND status IN ('pending', 'approved', 'paid')
                    """,
                    (req.schedule_id,),
                ).fetchone()["s"]
            )
            rem_sch = int(sch["planned_amount_cents"]) - sch_used
            if req.amount_cents > rem_sch:
                is_over_schedule = True
                alerts.append(
                    PaymentGuardrailAlert(
                        code="OVER_SCHEDULE_LIMIT",
                        level="amber",
                        title="超付款节点余额预警",
                        detail=(
                            f"节点「{sch['milestone_name']}」计划金额 ¥{sch['planned_amount_cents'] / 100:,.2f}，"
                            f"剩余可用 ¥{max(0, rem_sch) / 100:,.2f}，本次申请 ¥{req.amount_cents / 100:,.2f}。"
                        ),
                    )
                )

    # 防线 3：收款户名 / 银行账号防诈校验
    if req.payee_name_raw.strip() and expected_payee:
        if normalize_company_name(req.payee_name_raw) != normalize_company_name(expected_payee):
            is_account_mismatch = True
            alerts.append(
                PaymentGuardrailAlert(
                    code="PAYEE_NAME_MISMATCH",
                    level="rose",
                    title="收款单位与归档合同不符",
                    detail=f"付款单收款方为「{req.payee_name_raw.strip()}」，归档合同约定收款方为「{expected_payee}」。",
                )
            )

    if req.bank_account_raw.strip() and expected_bank:
        if _norm_account(req.bank_account_raw) != _norm_account(expected_bank):
            is_account_mismatch = True
            alerts.append(
                PaymentGuardrailAlert(
                    code="BANK_ACCOUNT_MISMATCH",
                    level="rose",
                    title="收款银行账号篡改 / 防诈高危预警",
                    detail=(
                        f"付款单银行账号「{req.bank_account_raw.strip()}」与归档合同约定账号"
                        f"「{expected_bank}」不一致，请务必电话二次核实！"
                    ),
                )
            )

    # 防线 4：7 天内同合同同金额疑似重复申请
    check_date = req.apply_date or date.today().isoformat()
    if req.amount_cents > 0:
        dup_row = conn.execute(
            """
            SELECT apply_no, apply_date, status
            FROM payment_applications
            WHERE contract_id = ?
              AND amount_cents = ?
              AND status != 'rejected'
              AND ABS(julianday(apply_date) - julianday(?)) <= 7
            ORDER BY id DESC LIMIT 1
            """,
            (req.contract_id, req.amount_cents, check_date),
        ).fetchone()
        if dup_row:
            is_dup = True
            alerts.append(
                PaymentGuardrailAlert(
                    code="SUSPECTED_DUPLICATE",
                    level="amber",
                    title="7 天内疑似重复付款申请",
                    detail=(
                        f"检测到单号 {dup_row['apply_no']}（{dup_row['apply_date']}）"
                        f"已提交同合同、同金额 ¥{req.amount_cents / 100:,.2f} 的申请。"
                    ),
                )
            )

    pct = (
        min(100, int(round((projected_cents / eff_cents) * 100)))
        if (pricing_mode == "fixed_amount" and eff_cents > 0)
        else 0
    )

    return PaymentGuardrailResult(
        contract_id=req.contract_id,
        contract_title=c["title"],
        pricing_mode=pricing_mode,
        effective_amount_cents=eff_cents,
        paid_cents=paid_cents,
        inflight_cents=inflight_cents,
        current_amount_cents=req.amount_cents,
        projected_cents=projected_cents,
        progress_percent=pct,
        expected_payee_name=expected_payee,
        expected_bank_account=expected_bank,
        has_risk_alert=len(alerts) > 0,
        is_over_contract_limit=is_over_contract,
        is_over_schedule_limit=is_over_schedule,
        is_account_mismatch=is_account_mismatch,
        is_suspected_duplicate=is_dup,
        alerts=alerts,
    )


def _heuristic_extract_payment(text: str) -> dict[str, Any]:
    today_str = date.today().isoformat()
    m_date = re.search(r"(20\d{2})[-年/.](\d{1,2})[-月/.](\d{1,2})日?", text)
    apply_date = f"{m_date.group(1)}-{int(m_date.group(2)):02d}-{int(m_date.group(3)):02d}" if m_date else today_str

    m_payee = re.search(r"(?:收款单位|收款方|收款人|供应商)\s*[:：]\s*([^\n，。,;；]{2,60})", text)
    payee = m_payee.group(1).strip() if m_payee else ""

    m_bank_name = re.search(r"(?:开户行|开户银行)\s*[:：]\s*([^\n，。,;；]{2,60})", text)
    bank_name = m_bank_name.group(1).strip() if m_bank_name else ""

    m_acc = re.search(r"(?:银行账号|收款账号|账号|账户)\s*[:：]?\s*([0-9][0-9 \-]{13,26}[0-9])", text)
    bank_acc = m_acc.group(1).strip() if m_acc else ""

    m_amt = re.search(
        r"(?:付款金额|申请金额|本次金额|金额|合计|￥|¥)\s*[:：]?\s*(?:人民币|RMB|￥|¥)?\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+(?:\.[0-9]{1,2})?)\s*(万)?\s*元?",
        text,
    )
    amount_cents = 0
    if m_amt:
        val = Decimal(m_amt.group(1).replace(",", ""))
        if m_amt.group(2) == "万":
            val *= Decimal("10000")
        amount_cents = _yuan_to_cents(val)

    m_app = re.search(r"(?:申请人|经办人|提单人)\s*[:：]\s*([^\n，。,;；]{2,30})", text)
    applicant = m_app.group(1).strip() if m_app else ""

    m_purpose = re.search(r"(?:付款事由|款项用途|用途|摘要|备注)\s*[:：]\s*([^\n]{2,120})", text)
    purpose = m_purpose.group(1).strip() if m_purpose else ""

    ref_no = extract_contract_no_hint(text)
    m_ctitle = re.search(r"(?:关联合同|合同名称)\s*[:：]\s*([^\n]{2,80})", text)
    ref_title = m_ctitle.group(1).strip() if m_ctitle else ""

    return {
        "apply_date": apply_date,
        "applicant": applicant,
        "payee_name_raw": payee,
        "bank_name_raw": bank_name,
        "bank_account_raw": bank_acc,
        "amount_cents": amount_cents,
        "referenced_contract_no": ref_no,
        "referenced_contract_title": ref_title,
        "purpose": purpose,
        "milestone_hint": purpose,
    }


def _match_payable_contracts(
    conn: sqlite3.Connection,
    *,
    ref_no: str,
    ref_title: str,
    payee_name: str,
    milestone_hint: str,
) -> tuple[list[PaymentCandidateContract], int | None, int | None]:
    rows = conn.execute(
        """
        SELECT * FROM contracts
        WHERE contract_category = 'main'
          AND status IN ('archived', 'closed')
          AND direction IN ('payable', 'bilateral')
        ORDER BY id DESC
        """
    ).fetchall()

    candidates: list[PaymentCandidateContract] = []
    for c in rows:
        cid = int(c["id"])
        exp_payee, exp_bank, _ = _get_contract_payee_baseline(conn, cid)
        paid = int(
            conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM payment_applications WHERE contract_id = ? AND status = 'paid'",
                (cid,),
            ).fetchone()["s"]
        )
        inflight = int(
            conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM payment_applications WHERE contract_id = ? AND status IN ('pending', 'approved')",
                (cid,),
            ).fetchone()["s"]
        )

        score = 0.0
        if ref_no and c["contract_no"] and ref_no.lower() == c["contract_no"].lower():
            score += 0.60
        if payee_name and exp_payee:
            if normalize_company_name(payee_name) == normalize_company_name(exp_payee):
                score += 0.35
            else:
                score += 0.25 * difflib.SequenceMatcher(None, payee_name, exp_payee).ratio()
        if ref_title and c["title"]:
            score += 0.25 * difflib.SequenceMatcher(None, ref_title, c["title"]).ratio()

        candidates.append(
            PaymentCandidateContract(
                contract_id=cid,
                contract_no=c["contract_no"] or "",
                title=c["title"],
                pricing_mode=c["pricing_mode"],
                effective_amount_cents=int(c["effective_amount_cents"]),
                paid_cents=paid,
                inflight_cents=inflight,
                payee_name=exp_payee,
                bank_account=exp_bank,
                score=round(min(1.0, score), 3),
            )
        )

    candidates.sort(key=lambda x: x.score, reverse=True)
    matched_cid = candidates[0].contract_id if (candidates and candidates[0].score >= 0.25) else (candidates[0].contract_id if candidates else None)

    matched_sid: int | None = None
    if matched_cid:
        sch_rows = conn.execute(
            "SELECT id, milestone_name, status FROM payment_schedules WHERE contract_id = ? ORDER BY seq_no ASC",
            (matched_cid,),
        ).fetchall()
        if sch_rows:
            if milestone_hint:
                for sr in sch_rows:
                    if any(k in milestone_hint for k in (sr["milestone_name"], "预付", "验收", "尾款", "质保")) and (
                        sr["milestone_name"] in milestone_hint
                        or any(w in sr["milestone_name"] and w in milestone_hint for w in ("预付", "验收", "尾款", "质保"))
                    ):
                        matched_sid = int(sr["id"])
                        break
            if matched_sid is None:
                unpaid = next((sr for sr in sch_rows if sr["status"] != "paid"), None)
                if unpaid:
                    matched_sid = int(unpaid["id"])

    return candidates[:10], matched_cid, matched_sid


async def scan_payment_application(
    content: bytes | None = None,
    filename: str = "",
    *,
    files: list[tuple[bytes, str]] | None = None,
    progress_cb: ProgressCallback | None = None,
) -> PaymentScanResponse:
    file_list = files if files else ([(content, filename)] if content is not None else [])
    parsed, bundled_bytes, bundled_name = await document_parser.parse_files(
        file_list, progress_cb=progress_cb, progress_start=10, progress_end=54
    )
    rel_path = _save_payment_scan_file(bundled_bytes, parsed.file_sha256, bundled_name)
    fallback = _heuristic_extract_payment(parsed.normalized_text)

    if progress_cb:
        progress_cb(65, "正在调用大模型抽取付款单金额、收款方与银行账号...")

    llm_used = True
    llm_notice = ""
    data = dict(fallback)
    try:
        user_prompt = llm_gateway.render_prompt(
            "payment_scan_extract",
            {"scan_text": parsed.normalized_text[:6000]},
        )
        ext = await llm_gateway.invoke_structured(
            schema_cls=PaymentScanLlmOutput,
            system_prompt="你是严谨的小微企业付款单据 OCR 信息抽取助手，请严格返回合法 JSON。",
            user_prompt=user_prompt,
        )
        data = {
            "apply_date": ext.apply_date or fallback["apply_date"],
            "applicant": ext.applicant or fallback["applicant"],
            "payee_name_raw": ext.payee_name_raw or fallback["payee_name_raw"],
            "bank_name_raw": ext.bank_name_raw or fallback["bank_name_raw"],
            "bank_account_raw": ext.bank_account_raw or fallback["bank_account_raw"],
            "amount_cents": _yuan_to_cents(ext.amount_yuan) if ext.amount_yuan > 0 else fallback["amount_cents"],
            "referenced_contract_no": ext.referenced_contract_no or fallback["referenced_contract_no"],
            "referenced_contract_title": ext.referenced_contract_title or fallback["referenced_contract_title"],
            "purpose": ext.purpose or fallback["purpose"],
            "milestone_hint": ext.milestone_hint or ext.purpose or fallback["milestone_hint"],
        }
    except Exception as exc:
        llm_used = False
        llm_notice = f"大模型未就绪，已使用本地规则预填付款申请单字段（原因：{exc}）"

    with db_session() as conn:
        candidates, matched_cid, matched_sid = _match_payable_contracts(
            conn,
            ref_no=data["referenced_contract_no"],
            ref_title=data["referenced_contract_title"],
            payee_name=data["payee_name_raw"],
            milestone_hint=data["milestone_hint"],
        )
        guardrail = None
        if matched_cid is not None:
            guardrail = evaluate_payment_guardrails(
                conn,
                PaymentGuardrailCheckRequest(
                    contract_id=matched_cid,
                    schedule_id=matched_sid,
                    amount_cents=data["amount_cents"],
                    payee_name_raw=data["payee_name_raw"],
                    bank_account_raw=data["bank_account_raw"],
                    apply_date=data["apply_date"],
                ),
            )

    return PaymentScanResponse(
        scan_file_path=rel_path,
        scan_file_sha256=parsed.file_sha256,
        parser_engine=parsed.parser_engine,
        llm_used=llm_used,
        llm_notice=llm_notice,
        apply_date=data["apply_date"],
        applicant=data["applicant"],
        payee_name_raw=data["payee_name_raw"],
        bank_name_raw=data["bank_name_raw"],
        bank_account_raw=data["bank_account_raw"],
        amount_cents=data["amount_cents"],
        purpose=data["purpose"],
        referenced_contract_no=data["referenced_contract_no"],
        referenced_contract_title=data["referenced_contract_title"],
        matched_contract_id=matched_cid,
        matched_schedule_id=matched_sid,
        candidates=candidates,
        guardrail=guardrail,
    )


def _refresh_schedule_status(conn: sqlite3.Connection, schedule_id: int | None) -> None:
    if not schedule_id:
        return
    sch = conn.execute("SELECT planned_amount_cents FROM payment_schedules WHERE id = ?", (schedule_id,)).fetchone()
    if not sch:
        return
    paid_p = int(
        conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM payment_applications WHERE schedule_id = ? AND status = 'paid'",
            (schedule_id,),
        ).fetchone()["s"]
    )
    rec_p = int(
        conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM receipt_records WHERE schedule_id = ?",
            (schedule_id,),
        ).fetchone()["s"]
    )
    done = paid_p + rec_p
    planned = int(sch["planned_amount_cents"])
    if done <= 0:
        st = "unpaid"
    elif planned > 0 and done >= planned:
        st = "paid"
    else:
        st = "partial"
    conn.execute("UPDATE payment_schedules SET status = ? WHERE id = ?", (st, schedule_id))


_ALLOWED_DOC_NO_TARGETS = {
    ("payment_applications", "apply_no"),
    ("receipt_records", "receipt_no"),
}


def _generate_doc_no(conn: sqlite3.Connection, table: str, col: str, prefix: str) -> str:
    if (table, col) not in _ALLOWED_DOC_NO_TARGETS:
        raise ValueError(f"非法的单据编号目标表：{table}.{col}")
    today_compact = datetime.now(timezone.utc).strftime("%Y%m%d")
    base = f"{prefix}-{today_compact}-"
    cnt = int(
        conn.execute(f"SELECT COUNT(*) AS cnt FROM {table} WHERE {col} LIKE ?", (f"{base}%",)).fetchone()["cnt"]
    )
    return f"{base}{cnt + 1:03d}"


def _row_to_payment_out(r: sqlite3.Row) -> PaymentApplicationOut:
    return PaymentApplicationOut(
        id=r["id"],
        apply_no=r["apply_no"],
        contract_id=r["contract_id"],
        contract_no=r["contract_no"] or "",
        contract_title=r["contract_title"],
        schedule_id=r["schedule_id"],
        schedule_name=r["schedule_name"] or "",
        applicant=r["applicant"] or "",
        apply_date=r["apply_date"],
        amount_cents=int(r["amount_cents"]),
        payee_name_raw=r["payee_name_raw"] or "",
        bank_name_raw=r["bank_name_raw"] or "",
        bank_account_raw=r["bank_account_raw"] or "",
        purpose=r["purpose"] or "",
        has_risk_alert=bool(r["has_risk_alert"]),
        is_over_contract_limit=bool(r["is_over_contract_limit"]),
        is_over_schedule_limit=bool(r["is_over_schedule_limit"]),
        is_account_mismatch=bool(r["is_account_mismatch"]),
        is_suspected_duplicate=bool(r["is_suspected_duplicate"]),
        alerts=[PaymentGuardrailAlert(**a) for a in json.loads(r["alerts_json"] or "[]")],
        override_reason=r["override_reason"] or "",
        status=r["status"],
        paid_at=r["paid_at"],
        created_at=r["created_at"],
    )


def create_payment_application(
    conn: sqlite3.Connection, payload: PaymentCreateRequest
) -> PaymentApplicationOut:
    guard = evaluate_payment_guardrails(
        conn,
        PaymentGuardrailCheckRequest(
            contract_id=payload.contract_id,
            schedule_id=payload.schedule_id,
            amount_cents=payload.amount_cents,
            payee_name_raw=payload.payee_name_raw,
            bank_account_raw=payload.bank_account_raw,
            apply_date=payload.apply_date,
        ),
    )

    if guard.has_risk_alert and not payload.override_reason.strip():
        raise ValueError("当前付款申请触发了财务风控预警，必须填写特批放行原因才能保存")

    _, _, cp_id = _get_contract_payee_baseline(conn, payload.contract_id)
    apply_no = _generate_doc_no(conn, "payment_applications", "apply_no", "PAY")

    cur = conn.execute(
        """
        INSERT INTO payment_applications (
            apply_no, contract_id, schedule_id, payee_counterparty_id,
            applicant, apply_date, amount_cents,
            payee_name_raw, bank_name_raw, bank_account_raw, purpose,
            scan_file_path, scan_file_sha256,
            has_risk_alert, is_over_contract_limit, is_over_schedule_limit,
            is_account_mismatch, is_suspected_duplicate, alerts_json, override_reason, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
        """,
        (
            apply_no,
            payload.contract_id,
            payload.schedule_id,
            cp_id,
            payload.applicant.strip(),
            payload.apply_date,
            payload.amount_cents,
            payload.payee_name_raw.strip(),
            payload.bank_name_raw.strip(),
            payload.bank_account_raw.strip(),
            payload.purpose.strip(),
            payload.scan_file_path,
            payload.scan_file_sha256,
            1 if guard.has_risk_alert else 0,
            1 if guard.is_over_contract_limit else 0,
            1 if guard.is_over_schedule_limit else 0,
            1 if guard.is_account_mismatch else 0,
            1 if guard.is_suspected_duplicate else 0,
            json.dumps([a.model_dump() for a in guard.alerts], ensure_ascii=False),
            payload.override_reason.strip(),
        ),
    )
    pay_id = int(cur.lastrowid)

    write_audit_log(
        conn,
        action="payment.override_submit" if guard.has_risk_alert else "payment.submit",
        entity_type="payment_application",
        entity_id=pay_id,
        summary=(
            f"{'⚠️ 特批放行' if guard.has_risk_alert else '登记'}付款申请 {apply_no} "
            f"¥{payload.amount_cents / 100:,.2f}（{guard.contract_title}）"
        ),
        detail={
            "alerts": [a.code for a in guard.alerts],
            "override_reason": payload.override_reason.strip(),
        },
    )

    row = conn.execute(
        """
        SELECT p.*, c.contract_no, c.title AS contract_title,
               COALESCE(s.milestone_name, '') AS schedule_name
        FROM payment_applications p
        JOIN contracts c ON c.id = p.contract_id
        LEFT JOIN payment_schedules s ON s.id = p.schedule_id
        WHERE p.id = ?
        """,
        (pay_id,),
    ).fetchone()
    return _row_to_payment_out(row)


def list_payment_applications(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    contract_id: int | None = None,
    has_alert: bool | None = None,
    keyword: str | None = None,
) -> list[PaymentApplicationOut]:
    sql = """
        SELECT p.*, c.contract_no, c.title AS contract_title,
               COALESCE(s.milestone_name, '') AS schedule_name
        FROM payment_applications p
        JOIN contracts c ON c.id = p.contract_id
        LEFT JOIN payment_schedules s ON s.id = p.schedule_id
        WHERE 1=1
    """
    params: list[Any] = []
    if status and status != "ALL":
        sql += " AND p.status = ?"
        params.append(status)
    if contract_id:
        sql += " AND p.contract_id = ?"
        params.append(contract_id)
    if has_alert is not None:
        sql += " AND p.has_risk_alert = ?"
        params.append(1 if has_alert else 0)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        sql += " AND (p.apply_no LIKE ? OR p.payee_name_raw LIKE ? OR c.title LIKE ? OR c.contract_no LIKE ?)"
        params.extend([kw, kw, kw, kw])
    sql += " ORDER BY p.id DESC"
    rows = conn.execute(sql, params).fetchall()
    return [_row_to_payment_out(r) for r in rows]


def update_payment_status(
    conn: sqlite3.Connection,
    *,
    payment_id: int,
    status: str,
    paid_at: str | None = None,
    note: str = "",
) -> PaymentApplicationOut:
    existing = conn.execute("SELECT * FROM payment_applications WHERE id = ?", (payment_id,)).fetchone()
    if not existing:
        raise KeyError("付款申请不存在")
    eff_paid_at = paid_at or (date.today().isoformat() if status == "paid" else existing["paid_at"])
    conn.execute(
        """
        UPDATE payment_applications
        SET status = ?, paid_at = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        WHERE id = ?
        """,
        (status, eff_paid_at, payment_id),
    )
    _refresh_schedule_status(conn, existing["schedule_id"])
    write_audit_log(
        conn,
        action=f"payment.status_{status}",
        entity_type="payment_application",
        entity_id=payment_id,
        summary=f"付款单 {existing['apply_no']} 状态更新为 {status}",
        detail={"paid_at": eff_paid_at, "note": note},
    )
    row = conn.execute(
        """
        SELECT p.*, c.contract_no, c.title AS contract_title,
               COALESCE(s.milestone_name, '') AS schedule_name
        FROM payment_applications p
        JOIN contracts c ON c.id = p.contract_id
        LEFT JOIN payment_schedules s ON s.id = p.schedule_id
        WHERE p.id = ?
        """,
        (payment_id,),
    ).fetchone()
    return _row_to_payment_out(row)


def create_receipt_record(conn: sqlite3.Connection, payload: ReceiptCreateRequest) -> ReceiptRecordOut:
    c = conn.execute("SELECT * FROM contracts WHERE id = ?", (payload.contract_id,)).fetchone()
    if not c:
        raise KeyError("收款合同不存在")
    customer_name, _, cp_id = _get_contract_payee_baseline(conn, payload.contract_id)
    rec_no = _generate_doc_no(conn, "receipt_records", "receipt_no", "REC")
    cur = conn.execute(
        """
        INSERT INTO receipt_records (
            receipt_no, contract_id, schedule_id, payer_counterparty_id,
            amount_cents, received_at, voucher_no, note
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rec_no,
            payload.contract_id,
            payload.schedule_id,
            cp_id,
            payload.amount_cents,
            payload.received_at,
            payload.voucher_no.strip(),
            payload.note.strip(),
        ),
    )
    rid = int(cur.lastrowid)
    _refresh_schedule_status(conn, payload.schedule_id)
    write_audit_log(
        conn,
        action="receipt.create",
        entity_type="receipt",
        entity_id=rid,
        summary=f"登记收款 {rec_no} +¥{payload.amount_cents / 100:,.2f}（{c['title']}）",
        detail={"contract_id": payload.contract_id, "customer": customer_name},
    )
    return list_receipt_records(conn, contract_id=payload.contract_id)[0]


def list_receipt_records(
    conn: sqlite3.Connection,
    *,
    contract_id: int | None = None,
    keyword: str | None = None,
) -> list[ReceiptRecordOut]:
    sql = """
        SELECT r.*, c.contract_no, c.title AS contract_title,
               COALESCE(s.milestone_name, '') AS schedule_name,
               COALESCE(cp.name, (
                   SELECT party_name_raw FROM contract_parties
                   WHERE contract_id = c.id AND is_our_entity = 0 ORDER BY sort_order ASC LIMIT 1
               ), '') AS customer_name
        FROM receipt_records r
        JOIN contracts c ON c.id = r.contract_id
        LEFT JOIN payment_schedules s ON s.id = r.schedule_id
        LEFT JOIN counterparties cp ON cp.id = r.payer_counterparty_id
        WHERE 1=1
    """
    params: list[Any] = []
    if contract_id:
        sql += " AND r.contract_id = ?"
        params.append(contract_id)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        sql += " AND (r.receipt_no LIKE ? OR c.title LIKE ? OR r.note LIKE ?)"
        params.extend([kw, kw, kw])
    sql += " ORDER BY r.id DESC"
    rows = conn.execute(sql, params).fetchall()
    return [
        ReceiptRecordOut(
            id=r["id"],
            receipt_no=r["receipt_no"],
            contract_id=r["contract_id"],
            contract_no=r["contract_no"] or "",
            contract_title=r["contract_title"],
            schedule_id=r["schedule_id"],
            schedule_name=r["schedule_name"] or "",
            customer_name=r["customer_name"] or "",
            amount_cents=int(r["amount_cents"]),
            received_at=r["received_at"],
            voucher_no=r["voucher_no"] or "",
            note=r["note"] or "",
            created_at=r["created_at"],
        )
        for r in rows
    ]

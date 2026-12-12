"""Phase 3 统计报表（合同台账/收付款台账/客商归一化台账）、Excel 导出与首页 30 天预警工作台服务。"""

from __future__ import annotations

import io
import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.schemas.finance import (
    CashflowLedgerRow,
    ContractLedgerRow,
    CounterpartyLedgerRow,
    DashboardAlertItem,
    DashboardSummaryResponse,
)


def get_contract_ledger(
    conn: sqlite3.Connection,
    *,
    our_entity_id: int | None = None,
    direction: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
) -> list[ContractLedgerRow]:
    """合同台账（以主合同为统计口径，生效总额已包含所有已归档补充协议，绝不重复汇总）。"""
    sql = """
        SELECT c.*, COALESCE(e.name, '本公司') AS our_entity_name
        FROM contracts c
        LEFT JOIN our_entities e ON e.id = c.our_entity_id
        WHERE c.contract_category = 'main'
          AND c.status IN ('archived', 'closed', 'terminated')
    """
    params: list[Any] = []
    if our_entity_id:
        sql += " AND c.our_entity_id = ?"
        params.append(our_entity_id)
    if direction and direction != "ALL":
        sql += " AND c.direction = ?"
        params.append(direction)
    if status and status != "ALL":
        sql += " AND c.status = ?"
        params.append(status)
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
    result: list[ContractLedgerRow] = []

    for r in rows:
        cid = int(r["id"])
        cp_rows = conn.execute(
            "SELECT party_name_raw FROM contract_parties WHERE contract_id = ? AND is_our_entity = 0 ORDER BY sort_order ASC",
            (cid,),
        ).fetchall()
        sup_cnt = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM contracts WHERE parent_contract_id = ? AND status IN ('archived', 'closed')",
                (cid,),
            ).fetchone()["cnt"]
        )
        paid_cents = int(
            conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM payment_applications WHERE contract_id = ? AND status = 'paid'",
                (cid,),
            ).fetchone()["s"]
        )
        inflight_cents = int(
            conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM payment_applications WHERE contract_id = ? AND status IN ('pending', 'approved')",
                (cid,),
            ).fetchone()["s"]
        )
        received_cents = int(
            conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM receipt_records WHERE contract_id = ?",
                (cid,),
            ).fetchone()["s"]
        )

        executed = received_cents if r["direction"] == "receivable" else paid_cents
        eff = int(r["effective_amount_cents"])
        is_fw = r["pricing_mode"] == "framework_open"
        rem = None if is_fw else max(0, eff - executed)
        pct = 0 if (is_fw or eff <= 0) else min(100, int(round((executed / eff) * 100)))

        result.append(
            ContractLedgerRow(
                id=cid,
                contract_no=r["contract_no"] or "",
                title=r["title"],
                our_entity_id=r["our_entity_id"],
                our_entity_name=r["our_entity_name"],
                direction=r["direction"],
                is_multiparty=bool(r["is_multiparty"]),
                pricing_mode=r["pricing_mode"],
                counterparty_names="、".join(x["party_name_raw"] for x in cp_rows),
                subject_matter=r["subject_matter"] or "",
                original_amount_cents=int(r["original_amount_cents"]),
                effective_amount_cents=eff,
                supplement_count=sup_cnt,
                executed_cents=executed,
                inflight_cents=inflight_cents,
                remaining_cents=rem,
                progress_percent=pct,
                effective_date=r["effective_date"],
                expiry_date=r["expiry_date"],
                has_pre_seal_approval=bool(r["has_pre_seal_approval"]),
                archived_with_diff_override=bool(r["archived_with_diff_override"]),
                diff_override_reason=r["diff_override_reason"] or "",
                status=r["status"],
                archived_version_id=r["archived_version_id"],
            )
        )
    return result


def get_cashflow_ledger(
    conn: sqlite3.Connection,
    *,
    cf_type: str = "all",
    our_entity_id: int | None = None,
    only_alerts: bool = False,
    keyword: str | None = None,
) -> list[CashflowLedgerRow]:
    items: list[CashflowLedgerRow] = []

    if cf_type in ("all", "payment"):
        sql = """
            SELECT p.*, c.contract_no, c.title AS contract_title,
                   COALESCE(e.name, '本公司') AS our_entity_name
            FROM payment_applications p
            JOIN contracts c ON c.id = p.contract_id
            LEFT JOIN our_entities e ON e.id = c.our_entity_id
            WHERE 1=1
        """
        params: list[Any] = []
        if our_entity_id:
            sql += " AND c.our_entity_id = ?"
            params.append(our_entity_id)
        if only_alerts:
            sql += " AND p.has_risk_alert = 1"
        if keyword and keyword.strip():
            kw = f"%{keyword.strip()}%"
            sql += " AND (p.apply_no LIKE ? OR p.payee_name_raw LIKE ? OR c.title LIKE ?)"
            params.extend([kw, kw, kw])
        for r in conn.execute(sql, params).fetchall():
            items.append(
                CashflowLedgerRow(
                    record_type="payment",
                    record_id=int(r["id"]),
                    doc_no=r["apply_no"],
                    biz_date=r["paid_at"] or r["apply_date"],
                    contract_id=int(r["contract_id"]),
                    contract_no=r["contract_no"] or "",
                    contract_title=r["contract_title"],
                    our_entity_name=r["our_entity_name"],
                    counterparty_name=r["payee_name_raw"] or "",
                    amount_cents=int(r["amount_cents"]),
                    status=r["status"],
                    has_risk_alert=bool(r["has_risk_alert"]),
                    override_reason=r["override_reason"] or "",
                    note=r["purpose"] or "",
                )
            )

    if cf_type in ("all", "receipt") and not only_alerts:
        sql = """
            SELECT r.*, c.contract_no, c.title AS contract_title,
                   COALESCE(e.name, '本公司') AS our_entity_name,
                   COALESCE(cp.name, (
                       SELECT party_name_raw FROM contract_parties
                       WHERE contract_id = c.id AND is_our_entity = 0 ORDER BY sort_order ASC LIMIT 1
                   ), '') AS customer_name
            FROM receipt_records r
            JOIN contracts c ON c.id = r.contract_id
            LEFT JOIN our_entities e ON e.id = c.our_entity_id
            LEFT JOIN counterparties cp ON cp.id = r.payer_counterparty_id
            WHERE 1=1
        """
        params = []
        if our_entity_id:
            sql += " AND c.our_entity_id = ?"
            params.append(our_entity_id)
        if keyword and keyword.strip():
            kw = f"%{keyword.strip()}%"
            sql += " AND (r.receipt_no LIKE ? OR c.title LIKE ? OR cp.name LIKE ?)"
            params.extend([kw, kw, kw])
        for r in conn.execute(sql, params).fetchall():
            items.append(
                CashflowLedgerRow(
                    record_type="receipt",
                    record_id=int(r["id"]),
                    doc_no=r["receipt_no"],
                    biz_date=r["received_at"],
                    contract_id=int(r["contract_id"]),
                    contract_no=r["contract_no"] or "",
                    contract_title=r["contract_title"],
                    our_entity_name=r["our_entity_name"],
                    counterparty_name=r["customer_name"] or "",
                    amount_cents=int(r["amount_cents"]),
                    status="received",
                    has_risk_alert=False,
                    override_reason="",
                    note=r["note"] or "",
                )
            )

    items.sort(key=lambda x: (x.biz_date, x.record_id), reverse=True)
    return items


def get_counterparty_ledger(
    conn: sqlite3.Connection,
    *,
    role: str = "all",
    our_entity_id: int | None = None,
    keyword: str | None = None,
) -> list[CounterpartyLedgerRow]:
    """客户/供应商归一化台账：自动聚合同一客商在采购应付和销售应收两个维度的全部合同与余额。"""
    cp_rows = conn.execute("SELECT * FROM counterparties ORDER BY id ASC").fetchall()
    out: list[CounterpartyLedgerRow] = []

    for cp in cp_rows:
        cp_id = int(cp["id"])
        if keyword and keyword.strip() and keyword.strip().lower() not in cp["name"].lower():
            continue

        sql = """
            SELECT DISTINCT c.id, c.direction, c.pricing_mode, c.effective_amount_cents
            FROM contracts c
            JOIN contract_parties p ON p.contract_id = c.id
            WHERE p.counterparty_id = ?
              AND c.contract_category = 'main'
              AND c.status IN ('archived', 'closed', 'terminated')
        """
        params: list[Any] = [cp_id]
        if our_entity_id:
            sql += " AND c.our_entity_id = ?"
            params.append(our_entity_id)

        c_rows = conn.execute(sql, params).fetchall()
        if not c_rows:
            continue

        roles_set: set[str] = set()
        pay_total = 0
        paid = 0
        rec_total = 0
        received = 0
        alert_cnt = 0

        for cr in c_rows:
            cid = int(cr["id"])
            eff = int(cr["effective_amount_cents"]) if cr["pricing_mode"] == "fixed_amount" else 0
            if cr["direction"] in ("payable", "bilateral"):
                roles_set.add("vendor")
                pay_total += eff
                paid += int(
                    conn.execute(
                        "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM payment_applications WHERE contract_id = ? AND status = 'paid'",
                        (cid,),
                    ).fetchone()["s"]
                )
                alert_cnt += int(
                    conn.execute(
                        "SELECT COUNT(*) AS cnt FROM payment_applications WHERE contract_id = ? AND has_risk_alert = 1",
                        (cid,),
                    ).fetchone()["cnt"]
                )
            if cr["direction"] in ("receivable", "bilateral"):
                roles_set.add("customer")
                rec_total += eff
                received += int(
                    conn.execute(
                        "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM receipt_records WHERE contract_id = ?",
                        (cid,),
                    ).fetchone()["s"]
                )

        if role == "vendor" and "vendor" not in roles_set:
            continue
        if role == "customer" and "customer" not in roles_set:
            continue
        if role == "both" and not ({"vendor", "customer"} <= roles_set):
            continue

        ordered_roles = [r for r in ("vendor", "customer") if r in roles_set]
        out.append(
            CounterpartyLedgerRow(
                counterparty_id=cp_id,
                name=cp["name"],
                roles=ordered_roles,  # type: ignore[arg-type]
                contract_count=len(c_rows),
                payable_total_cents=pay_total,
                paid_cents=paid,
                payable_remaining_cents=max(0, pay_total - paid),
                receivable_total_cents=rec_total,
                received_cents=received,
                receivable_remaining_cents=max(0, rec_total - received),
                alert_count=alert_cnt,
                default_bank_account=cp["default_bank_account"] or "",
            )
        )

    out.sort(key=lambda x: (x.payable_total_cents + x.receivable_total_cents), reverse=True)
    return out


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_excel_cell(val: Any) -> Any:
    """防止 Excel/CSV 公式注入：对外部文本中以公式符号开头的值前置单引号转义为纯文本。"""
    if isinstance(val, str) and val and val[0] in _FORMULA_PREFIXES:
        return f"'{val}"
    return val


def _append_safe_row(ws: Any, values: list[Any]) -> None:
    ws.append([_safe_excel_cell(v) for v in values])


def export_ledger_xlsx(
    conn: sqlite3.Connection,
    *,
    ledger: str,
    our_entity_id: int | None = None,
    direction: str | None = None,
    keyword: str | None = None,
) -> tuple[bytes, str]:
    """使用 openpyxl 生成带样式与千分位金额格式的 .xlsx 财务台账。"""
    wb = Workbook()
    ws = wb.active
    header_fill = PatternFill("solid", fgColor="1E293B")
    header_font = Font(color="FFFFFF", bold=True)
    money_fmt = "#,##0.00"
    ts = datetime.now(timezone.utc).strftime("%Y%m%d")

    if ledger == "contracts":
        ws.title = "合同台账"
        filename = f"合同台账_{ts}.xlsx"
        headers = [
            "合同编号", "合同名称", "我方主体", "收付方向", "计价模式", "相对方",
            "标的物", "原合同额(元)", "生效总额(元)", "补充协议数", "已付/已收(元)",
            "未结余额(元)", "进度(%)", "生效日期", "到期日期", "合规留痕",
        ]
        ws.append(headers)
        rows = get_contract_ledger(conn, our_entity_id=our_entity_id, direction=direction, keyword=keyword)
        for r in rows:
            _append_safe_row(ws, [
                r.contract_no,
                r.title,
                r.our_entity_name,
                "付款" if r.direction == "payable" else ("收款" if r.direction == "receivable" else r.direction),
                "框架无总额" if r.pricing_mode == "framework_open" else "固定总额",
                r.counterparty_names,
                r.subject_matter,
                round(r.original_amount_cents / 100, 2),
                round(r.effective_amount_cents / 100, 2),
                r.supplement_count,
                round(r.executed_cents / 100, 2),
                "" if r.remaining_cents is None else round(r.remaining_cents / 100, 2),
                r.progress_percent,
                r.effective_date or "",
                r.expiry_date or "",
                "盖章差异强存" if r.archived_with_diff_override else ("审批闭环" if r.has_pre_seal_approval else "无前置直归档"),
            ])
        money_cols = (8, 9, 11, 12)
    elif ledger == "cashflow":
        ws.title = "收付款台账"
        filename = f"收付款台账_{ts}.xlsx"
        headers = ["类型", "单据号", "日期", "合同编号", "合同名称", "我方主体", "往来客商", "金额(元)", "状态", "风控标记", "特批/备注"]
        ws.append(headers)
        rows = get_cashflow_ledger(conn, our_entity_id=our_entity_id, keyword=keyword)
        for r in rows:
            _append_safe_row(ws, [
                "付款" if r.record_type == "payment" else "收款",
                r.doc_no,
                r.biz_date,
                r.contract_no,
                r.contract_title,
                r.our_entity_name,
                r.counterparty_name,
                round(r.amount_cents / 100, 2),
                r.status,
                "特批放行" if r.has_risk_alert else "正常",
                r.override_reason or r.note,
            ])
        money_cols = (8,)
    else:
        ws.title = "客户与供应商台账"
        filename = f"客商台账_{ts}.xlsx"
        headers = [
            "客商名称", "身份角色", "累计签约数",
            "采购应付总额(元)", "累计已付(元)", "应付余额(元)",
            "销售应收总额(元)", "累计已收(元)", "应收余额(元)",
            "风控异常数", "约定收款账号",
        ]
        ws.append(headers)
        rows = get_counterparty_ledger(conn, our_entity_id=our_entity_id, keyword=keyword)
        for r in rows:
            role_str = " / ".join("供应商" if x == "vendor" else "客户" for x in r.roles)
            _append_safe_row(ws, [
                r.name,
                role_str,
                r.contract_count,
                round(r.payable_total_cents / 100, 2),
                round(r.paid_cents / 100, 2),
                round(r.payable_remaining_cents / 100, 2),
                round(r.receivable_total_cents / 100, 2),
                round(r.received_cents / 100, 2),
                round(r.receivable_remaining_cents / 100, 2),
                r.alert_count,
                r.default_bank_account,
            ])
        money_cols = (4, 5, 6, 7, 8, 9)

    # 样式美化与列宽自适应
    ws.freeze_panes = "A2"
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in ws.iter_rows(min_row=2):
        for col_idx in money_cols:
            cell = row[col_idx - 1]
            if isinstance(cell.value, (int, float)):
                cell.number_format = money_fmt
    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(42, max(12, max_len * 1.4 + 3))

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), filename


def get_dashboard_summary(
    conn: sqlite3.Connection,
    *,
    our_entity_id: int | None = None,
    warning_days: int = 30,
) -> DashboardSummaryResponse:
    ledger = get_contract_ledger(conn, our_entity_id=our_entity_id)
    active_total = sum(r.effective_amount_cents for r in ledger if r.pricing_mode == "fixed_amount")
    payable_rem = sum(
        (r.remaining_cents or 0) for r in ledger if r.direction in ("payable", "bilateral") and r.pricing_mode == "fixed_amount"
    )
    inflight = sum(r.inflight_cents for r in ledger if r.direction in ("payable", "bilateral"))
    receivable_rem = sum(
        (r.remaining_cents or 0) for r in ledger if r.direction == "receivable" and r.pricing_mode == "fixed_amount"
    )
    received_total = sum(r.executed_cents for r in ledger if r.direction == "receivable")

    rev_sql = "SELECT id, title, status, updated_at FROM contracts WHERE status IN ('reviewing', 'pending_revision', 'approved_pre_seal')"
    rev_params: list[Any] = []
    if our_entity_id:
        rev_sql += " AND our_entity_id = ?"
        rev_params.append(our_entity_id)
    rev_sql += " ORDER BY updated_at DESC"
    rev_rows = conn.execute(rev_sql, rev_params).fetchall()

    pending_rev_cnt = sum(1 for r in rev_rows if r["status"] in ("reviewing", "pending_revision"))
    approved_pre_cnt = sum(1 for r in rev_rows if r["status"] == "approved_pre_seal")

    high_risk_cnt = int(conn.execute("SELECT COUNT(*) AS cnt FROM review_risks WHERE severity = 'high'").fetchone()["cnt"])
    tamper_cnt = int(
        conn.execute(
            "SELECT COUNT(*) AS cnt FROM audit_logs WHERE action IN ('archive.cancel_tampered', 'archive.force_save_commit')"
        ).fetchone()["cnt"]
    )
    pay_alert_cnt = int(
        conn.execute("SELECT COUNT(*) AS cnt FROM payment_applications WHERE has_risk_alert = 1").fetchone()["cnt"]
    )

    # 生成未来 warning_days 天内到期与收付款节点预警
    today = date.today()
    horizon = (today + timedelta(days=warning_days)).isoformat()
    alerts: list[DashboardAlertItem] = []

    # 1. 收付款节点到期 / 逾期预警
    sch_sql = """
        SELECT s.*, c.id AS cid, c.title AS ctitle, c.direction,
               COALESCE((
                   SELECT party_name_raw FROM contract_parties
                   WHERE contract_id = c.id AND is_our_entity = 0 ORDER BY sort_order ASC LIMIT 1
               ), '') AS cp_name
        FROM payment_schedules s
        JOIN contracts c ON c.id = s.contract_id
        WHERE c.status = 'archived'
          AND s.status != 'paid'
          AND s.due_date IS NOT NULL
          AND s.due_date <= ?
    """
    sch_params: list[Any] = [horizon]
    if our_entity_id:
        sch_sql += " AND c.our_entity_id = ?"
        sch_params.append(our_entity_id)
    for sr in conn.execute(sch_sql, sch_params).fetchall():
        try:
            d_due = date.fromisoformat(sr["due_date"])
        except ValueError:
            continue
        days_left = (d_due - today).days
        is_overdue = days_left < 0
        is_rec = sr["direction"] == "receivable"
        alerts.append(
            DashboardAlertItem(
                alert_type="overdue" if is_overdue else ("receivable_due" if is_rec else "payable_due"),
                badge_label="已逾期" if is_overdue else ("应收提醒" if is_rec else "应付临近"),
                severity="rose" if (is_overdue or not is_rec) else "emerald",
                contract_id=int(sr["cid"]),
                contract_title=sr["ctitle"],
                counterparty_name=sr["cp_name"],
                due_date=sr["due_date"],
                days_left=days_left,
                amount_cents=int(sr["planned_amount_cents"]),
                description=f"{sr['milestone_name']}（{'逾期 ' + str(abs(days_left)) + ' 天' if is_overdue else '距今 ' + str(days_left) + ' 天'}）",
            )
        )

    # 2. 合同到期预警
    exp_sql = """
        SELECT c.id, c.title, c.expiry_date,
               COALESCE((
                   SELECT party_name_raw FROM contract_parties
                   WHERE contract_id = c.id AND is_our_entity = 0 ORDER BY sort_order ASC LIMIT 1
               ), '') AS cp_name
        FROM contracts c
        WHERE c.contract_category = 'main'
          AND c.status = 'archived'
          AND c.expiry_date IS NOT NULL
          AND c.expiry_date <= ?
    """
    exp_params: list[Any] = [horizon]
    if our_entity_id:
        exp_sql += " AND c.our_entity_id = ?"
        exp_params.append(our_entity_id)
    for er in conn.execute(exp_sql, exp_params).fetchall():
        try:
            d_exp = date.fromisoformat(er["expiry_date"])
        except ValueError:
            continue
        days_left = (d_exp - today).days
        alerts.append(
            DashboardAlertItem(
                alert_type="contract_expiry",
                badge_label="已到期" if days_left < 0 else "即将到期",
                severity="rose" if days_left < 0 else "amber",
                contract_id=int(er["id"]),
                contract_title=er["title"],
                counterparty_name=er["cp_name"],
                due_date=er["expiry_date"],
                days_left=days_left,
                amount_cents=None,
                description=f"合同{'已超期 ' + str(abs(days_left)) + ' 天' if days_left < 0 else '距到期还有 ' + str(days_left) + ' 天'}，请确认续签或终止",
            )
        )

    alerts.sort(key=lambda a: a.days_left)

    return DashboardSummaryResponse(
        active_contract_count=len(ledger),
        active_effective_total_cents=active_total,
        payable_remaining_cents=payable_rem,
        inflight_payable_cents=inflight,
        receivable_remaining_cents=receivable_rem,
        received_total_cents=received_total,
        pending_review_count=pending_rev_cnt,
        approved_pre_seal_count=approved_pre_cnt,
        high_risk_identified_count=high_risk_cnt,
        tamper_blocked_count=tamper_cnt,
        payment_alert_count=pay_alert_cnt,
        upcoming_alerts=alerts[:20],
        pending_reviews=[dict(r) for r in rev_rows[:8]],
    )

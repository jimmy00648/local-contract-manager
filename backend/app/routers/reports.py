"""Phase 3 统计报表（合同台账/收付款台账/客商台账）、Excel 导出与首页工作台路由。"""

from __future__ import annotations

import sqlite3
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response

from app.database import get_db
from app.schemas.finance import (
    CashflowLedgerRow,
    ContractLedgerRow,
    CounterpartyLedgerRow,
    DashboardSummaryResponse,
)
from app.services import report_svc

router = APIRouter(prefix="/api/v1", tags=["reports"])


@router.get("/dashboard/summary", response_model=DashboardSummaryResponse)
def get_dashboard_summary(
    our_entity_id: int | None = Query(default=None),
    warning_days: int = Query(default=30, ge=1, le=365),
    conn: sqlite3.Connection = Depends(get_db),
) -> DashboardSummaryResponse:
    return report_svc.get_dashboard_summary(conn, our_entity_id=our_entity_id, warning_days=warning_days)


@router.get("/reports/contracts", response_model=list[ContractLedgerRow])
def get_contracts_ledger(
    our_entity_id: int | None = Query(default=None),
    direction: str | None = Query(default=None),
    status: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[ContractLedgerRow]:
    return report_svc.get_contract_ledger(
        conn,
        our_entity_id=our_entity_id,
        direction=direction,
        status=status,
        keyword=keyword,
    )


@router.get("/reports/cashflow", response_model=list[CashflowLedgerRow])
def get_cashflow_ledger(
    type: str = Query(default="all", pattern="^(all|payment|receipt)$"),
    our_entity_id: int | None = Query(default=None),
    only_alerts: bool = Query(default=False),
    keyword: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[CashflowLedgerRow]:
    return report_svc.get_cashflow_ledger(
        conn,
        cf_type=type,
        our_entity_id=our_entity_id,
        only_alerts=only_alerts,
        keyword=keyword,
    )


@router.get("/reports/counterparties", response_model=list[CounterpartyLedgerRow])
def get_counterparties_ledger(
    role: str = Query(default="all", pattern="^(all|vendor|customer|both)$"),
    our_entity_id: int | None = Query(default=None),
    keyword: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[CounterpartyLedgerRow]:
    return report_svc.get_counterparty_ledger(
        conn,
        role=role,
        our_entity_id=our_entity_id,
        keyword=keyword,
    )


@router.get("/reports/export")
def export_ledger_xlsx(
    ledger: str = Query(default="contracts", pattern="^(contracts|cashflow|counterparties)$"),
    our_entity_id: int | None = Query(default=None),
    direction: str | None = Query(default=None),
    role: str = Query(default="all", pattern="^(all|vendor|customer|both)$"),
    only_alerts: bool = Query(default=False),
    cf_type: str = Query(default="all", pattern="^(all|payment|receipt)$"),
    keyword: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> Response:
    xlsx_bytes, filename = report_svc.export_ledger_xlsx(
        conn,
        ledger=ledger,
        our_entity_id=our_entity_id,
        direction=direction,
        role=role,
        only_alerts=only_alerts,
        cf_type=cf_type,
        keyword=keyword,
    )
    encoded = quote(filename)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )

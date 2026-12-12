"""Phase 3 付款申请四重防线、轻量收款登记、三大财务台账、Excel 导出与工作台预警自动化测试。"""

from __future__ import annotations

import io
from datetime import date, timedelta

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.database import init_db
from app.main import app


def _make_docx(paragraphs: list[str]) -> bytes:
    doc = DocxDocument()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _quick_archive(client: TestClient, payload: dict) -> dict:
    raw = _make_docx([payload["title"], f"合同编号：{payload.get('contract_no', '')}"])
    insp = client.post(
        "/api/v1/archive/inspect",
        files={"file": ("c.docx", raw, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    sid = insp.json()["staging_id"]
    client.post(f"/api/v1/archive/staging/{sid}/extract", json={})
    res = client.post(f"/api/v1/archive/staging/{sid}/commit", json=payload)
    assert res.status_code == 201
    return res.json()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LCM_DATA_DIR", str(tmp_path / "data"))
    init_db()
    with TestClient(app) as tc:
        ents = tc.get("/api/v1/settings/our-entities").json()
        tc.put(f"/api/v1/settings/our-entities/{ents[0]['id']}", json={"name": "星辰科技有限公司"})
        yield tc


def test_payment_scan_4layer_guardrails_receipts_ledgers_excel_and_dashboard(client: TestClient):
    our_ent_id = client.get("/api/v1/settings/our-entities").json()[0]["id"]
    due_soon = (date.today() + timedelta(days=10)).isoformat()
    exp_soon = (date.today() + timedelta(days=20)).isoformat()

    # 1. 归档一份付款合同（供应商：华鼎精密，总额 ¥300,000，约定账号 6222 0210 0198 3321 889）
    c_pay = _quick_archive(
        client,
        {
            "contract_no": "HT-PAY-001",
            "title": "华鼎网关采购主合同",
            "our_entity_id": our_ent_id,
            "contract_category": "main",
            "direction": "payable",
            "is_multiparty": False,
            "pricing_mode": "fixed_amount",
            "original_amount_cents": 30_000_000,
            "subject_matter": "工业网关 200 台",
            "effective_date": date.today().isoformat(),
            "expiry_date": exp_soon,
            "parties": [
                {"party_role": "甲方", "party_name_raw": "星辰科技有限公司", "is_our_entity": True, "our_entity_id": our_ent_id},
                {
                    "party_role": "乙方",
                    "party_name_raw": "苏州华鼎精密制造有限公司",
                    "is_our_entity": False,
                    "bank_name": "招商银行苏州分行",
                    "bank_account": "6222 0210 0198 3321 889",
                    "is_designated_payee": True,
                },
            ],
            "schedules": [
                {"seq_no": 1, "milestone_name": "第1期预付款", "planned_amount_cents": 10_000_000, "due_date": due_soon},
                {"seq_no": 2, "milestone_name": "第2期验收款", "planned_amount_cents": 20_000_000, "due_date": due_soon},
            ],
        },
    )
    pay_cid = c_pay["id"]

    # 2. 归档一份同客商的收款合同（同一家公司既是供应商又是客户！总额 ¥250,000）
    c_rec = _quick_archive(
        client,
        {
            "contract_no": "HT-REC-001",
            "title": "华鼎 ERP 实施销售合同",
            "our_entity_id": our_ent_id,
            "contract_category": "main",
            "direction": "receivable",
            "is_multiparty": False,
            "pricing_mode": "fixed_amount",
            "original_amount_cents": 25_000_000,
            "subject_matter": "ERP 系统实施服务",
            "effective_date": date.today().isoformat(),
            "expiry_date": (date.today() + timedelta(days=180)).isoformat(),
            "parties": [
                {"party_role": "甲方", "party_name_raw": "苏州华鼎精密制造有限公司", "is_our_entity": False},
                {"party_role": "乙方", "party_name_raw": "星辰科技有限公司", "is_our_entity": True, "our_entity_id": our_ent_id},
            ],
            "schedules": [
                {"seq_no": 1, "milestone_name": "第1期启动款", "planned_amount_cents": 12_000_000, "due_date": due_soon},
            ],
        },
    )
    rec_cid = c_rec["id"]

    # 3. 归档一份框架采购合同（无固定总额，检验绝不误报超总额）
    c_fw = _quick_archive(
        client,
        {
            "contract_no": "HT-FW-001",
            "title": "年度零配件框架采购协议",
            "our_entity_id": our_ent_id,
            "contract_category": "main",
            "direction": "payable",
            "is_multiparty": False,
            "pricing_mode": "framework_open",
            "original_amount_cents": 0,
            "subject_matter": "按单价供货",
            "parties": [
                {"party_role": "甲方", "party_name_raw": "星辰科技有限公司", "is_our_entity": True, "our_entity_id": our_ent_id},
                {"party_role": "乙方", "party_name_raw": "快捷配件厂", "is_our_entity": False, "bank_account": "6214830011223344"},
            ],
            "schedules": [],
        },
    )

    # 4. 扫描一份合规付款申请单（离线兜底正则提取 + 自动匹配合同 HT-PAY-001）
    scan_doc = _make_docx([
        "付款申请单",
        f"申请日期：{date.today().isoformat()}",
        "申请人：采购部张工",
        "关联合同：HT-PAY-001 华鼎网关采购主合同",
        "收款单位：苏州华鼎精密制造有限公司",
        "银行账号：6222 0210 0198 3321 889",
        "申请金额：180,000.00 元",
        "付款事由：支付第2期验收款",
    ])
    scan_res = client.post(
        "/api/v1/payments/scan",
        files={"file": ("pay_form.docx", scan_doc, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert scan_res.status_code == 200
    sb = scan_res.json()
    assert sb["matched_contract_id"] == pay_cid
    assert sb["amount_cents"] == 18_000_000
    assert sb["guardrail"]["has_risk_alert"] is False

    # 提交第1笔合规付款申请（¥180,000 在途）并标记已打款
    p1 = client.post(
        "/api/v1/payments",
        json={
            "contract_id": pay_cid,
            "schedule_id": sb["matched_schedule_id"],
            "applicant": "采购部张工",
            "apply_date": date.today().isoformat(),
            "amount_cents": 18_000_000,
            "payee_name_raw": "苏州华鼎精密制造有限公司",
            "bank_account_raw": "6222 0210 0198 3321 889",
            "purpose": "第2期验收款",
        },
    )
    assert p1.status_code == 201
    p1_id = p1.json()["id"]
    p1_paid = client.patch(f"/api/v1/payments/{p1_id}/status", json={"status": "paid"})
    assert p1_paid.status_code == 200 and p1_paid.json()["status"] == "paid"

    # 5. 提交第2笔高危付款：¥180,000（已付 180k + 本次 180k = 360k > 300k 超总额！+ 超节点 + 账号被篡改 + 同日同额重复！）
    bad_payload = {
        "contract_id": pay_cid,
        "schedule_id": sb["matched_schedule_id"],
        "applicant": "采购部张工",
        "apply_date": date.today().isoformat(),
        "amount_cents": 18_000_000,
        "payee_name_raw": "苏州华鼎精密制造有限公司",
        "bank_account_raw": "6228 4800 9999 8888 777",
        "purpose": "重复请款测试",
    }
    guard = client.post("/api/v1/payments/check-guardrails", json=bad_payload).json()
    assert guard["has_risk_alert"] is True
    assert guard["is_over_contract_limit"] is True
    assert guard["is_over_schedule_limit"] is True
    assert guard["is_account_mismatch"] is True
    assert guard["is_suspected_duplicate"] is True
    assert len(guard["alerts"]) == 4

    # 未填特批原因必须返回 409
    assert client.post("/api/v1/payments", json=bad_payload).status_code == 409

    # 填写特批原因后允许留痕保存
    bad_payload["override_reason"] = "经老板核实供应商更换账号并特批加急打款"
    p2 = client.post("/api/v1/payments", json=bad_payload)
    assert p2.status_code == 201
    assert p2.json()["has_risk_alert"] is True
    assert p2.json()["override_reason"] == bad_payload["override_reason"]

    # 6. 验证框架合同付款 ¥50,000 绝不误报超合同总额
    fw_guard = client.post(
        "/api/v1/payments/check-guardrails",
        json={
            "contract_id": c_fw["id"],
            "amount_cents": 5_000_000,
            "payee_name_raw": "快捷配件厂",
            "bank_account_raw": "6214830011223344",
            "apply_date": date.today().isoformat(),
        },
    ).json()
    assert fw_guard["is_over_contract_limit"] is False
    assert fw_guard["has_risk_alert"] is False

    # 7. 轻量收款登记：针对销售合同登记回款 ¥120,000
    rec_res = client.post(
        "/api/v1/receipts",
        json={
            "contract_id": rec_cid,
            "amount_cents": 12_000_000,
            "received_at": date.today().isoformat(),
            "voucher_no": "CMB-20261128-01",
            "note": "首期启动款到账",
        },
    )
    assert rec_res.status_code == 201

    # 8. 校验三大台账数字准确性
    c_ledger = client.get("/api/v1/reports/contracts").json()
    assert len(c_ledger) == 3
    pay_row = next(r for r in c_ledger if r["id"] == pay_cid)
    assert pay_row["executed_cents"] == 18_000_000
    assert pay_row["inflight_cents"] == 18_000_000
    assert pay_row["remaining_cents"] == 12_000_000

    cf_ledger = client.get("/api/v1/reports/cashflow").json()
    assert len(cf_ledger) == 3  # 2 payment + 1 receipt

    cp_ledger = client.get("/api/v1/reports/counterparties").json()
    huading = next(r for r in cp_ledger if r["name"] == "苏州华鼎精密制造有限公司")
    assert set(huading["roles"]) == {"vendor", "customer"}
    assert huading["payable_total_cents"] == 30_000_000
    assert huading["paid_cents"] == 18_000_000
    assert huading["payable_remaining_cents"] == 12_000_000
    assert huading["receivable_total_cents"] == 25_000_000
    assert huading["received_cents"] == 12_000_000
    assert huading["receivable_remaining_cents"] == 13_000_000
    assert huading["alert_count"] == 1

    # 9. 校验 3 张台账的 Excel (.xlsx) 导出均可被 openpyxl 正常读取
    for ledger_name in ("contracts", "cashflow", "counterparties"):
        exp = client.get(f"/api/v1/reports/export?ledger={ledger_name}")
        assert exp.status_code == 200
        assert "spreadsheetml.sheet" in exp.headers["content-type"]
        wb = load_workbook(io.BytesIO(exp.content))
        ws = wb.active
        assert ws.max_row >= 2

    # 10. 校验首页工作台 KPI 与 30 天主动预警
    dash = client.get("/api/v1/dashboard/summary?warning_days=30").json()
    assert dash["active_contract_count"] == 3
    assert dash["active_effective_total_cents"] == 55_000_000
    assert dash["payable_remaining_cents"] == 12_000_000
    assert dash["receivable_remaining_cents"] == 13_000_000
    assert dash["payment_alert_count"] == 1
    assert len(dash["upcoming_alerts"]) >= 2

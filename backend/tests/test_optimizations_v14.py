"""契盾全量优化回归测试：
1. AI 长合同分批审查、覆盖率统计、部分批次失败与刷新持久化
2. 付款智能匹配置信度、依据与低分/平分不盲选
3. 付款四重防线逐项状态（已通过 / 待补充 / 免检 / 异常）
4. 分期收款核销闭环、部分到账剩余提醒、未分配回款及跨合同节点阻断
5. 台账筛选与 Excel 导出口径严格一致
6. 批量 SQL 聚合性能验证（查询次数恒定，彻底消除 5N+1）
7. 连续录单隔离回归
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.database import db_session, init_db
from app.main import app
from app.schemas.review import ContractReviewLlmOutput, LlmRiskItem
from app.services import report_svc
from app.services.llm_gateway import llm_gateway


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LCM_DATA_DIR", str(tmp_path / "data"))
    init_db()
    with TestClient(app) as tc:
        yield tc


def _make_docx(lines: list[str]) -> bytes:
    doc = DocxDocument()
    for line in lines:
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _docx_file(lines: list[str], name: str = "sample.docx") -> dict:
    return {
        "file": (
            name,
            _make_docx(lines),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    }


def _our_party(client: TestClient) -> dict:
    entity = client.get("/api/v1/settings/our-entities").json()[0]
    return {
        "party_role": "甲方",
        "party_name_raw": entity["name"],
        "our_entity_id": entity["id"],
        "is_our_entity": True,
    }


def _archive_contract(
    client: TestClient,
    contract_no: str,
    *,
    title: str | None = None,
    vendor: str = "示例供应商有限公司",
    bank_account: str = "6222021001123456789",
    schedules: list[dict] | None = None,
    direction: str = "payable",
    pricing_mode: str = "fixed_amount",
    amount_cents: int = 10_000_000,
) -> dict:
    own = _our_party(client)
    parties = [
        own,
        {
            "party_role": "乙方",
            "party_name_raw": vendor,
            "is_our_entity": False,
            "is_designated_payee": True,
            "bank_name": "中国工商银行北京分行",
            "bank_account": bank_account,
        },
    ]
    ctitle = title or f"测试合同{contract_no}"
    lines = [
        ctitle,
        f"合同编号：{contract_no}",
        f"合同金额：{amount_cents // 100}元",
        *[f"{p['party_role']}：{p['party_name_raw']}" for p in parties],
    ]
    insp = client.post("/api/v1/archive/inspect", files=_docx_file(lines))
    assert insp.status_code == 200
    sid = insp.json()["staging_id"]
    ext = client.post(f"/api/v1/archive/staging/{sid}/extract", json={"skip_ai": True})
    assert ext.status_code == 200
    commit = client.post(
        f"/api/v1/archive/staging/{sid}/commit",
        json={
            "title": ctitle,
            "contract_no": contract_no,
            "our_entity_id": own["our_entity_id"],
            "direction": direction,
            "pricing_mode": pricing_mode,
            "original_amount_cents": amount_cents,
            "parties": parties,
            "schedules": schedules or [],
        },
    )
    assert commit.status_code == 201
    return commit.json()


# ==================== 1. AI 长合同分批审查与状态持久化 ====================
def test_01_long_contract_batched_llm_review_and_persistence(client: TestClient):
    lines = ["长合同分批测试协议", "甲方：星辰科技有限公司", "乙方：远景供应商有限公司"]
    for i in range(1, 46):
        lines.append(f"第{i}条 履约约定第{i}项，双方应按合同附件要求严格履行对应义务并保持书面记录。")

    captured_prompts: list[str] = []

    async def fake_invoke(*, schema_cls, system_prompt, user_prompt, **kwargs):
        captured_prompts.append(user_prompt)
        if '"clause_id": "c46"' in user_prompt or "第45条" in user_prompt:
            return ContractReviewLlmOutput(
                risks=[
                    LlmRiskItem(
                        severity="medium",
                        clause_id="c46",
                        clause_ref="第45条",
                        original_excerpt="履约约定第45项",
                        risk_desc="末尾条款责任界定偏宽",
                        suggestion="补充违约责任上限",
                    )
                ]
            )
        return ContractReviewLlmOutput(risks=[])

    with patch.object(llm_gateway, "invoke_structured", new=AsyncMock(side_effect=fake_invoke)):
        resp = client.post(
            "/api/v1/reviews/upload",
            files=_docx_file(lines, name="long_45.docx"),
            data={"direction": "payable", "title": "45条长合同测试"},
        )
    assert resp.status_code == 201
    body = resp.json()
    meta = body["review_meta"]

    # 全部 45 条必须分批覆盖，不能被截断在前 40 条
    assert len(captured_prompts) >= 2
    joined_prompts = "\n".join(captured_prompts)
    assert '"clause_id": "c1"' in joined_prompts
    assert '"clause_id": "c41"' in joined_prompts
    assert '"clause_id": "c46"' in joined_prompts
    assert "第45条" in joined_prompts

    assert body["llm_used"] is True
    assert meta["llm_status"] == "completed"
    assert meta["total_clauses"] >= 45
    assert meta["llm_covered_clauses"] == meta["total_clauses"]
    assert meta["llm_batch_count"] >= 2
    assert meta["llm_failed_batches"] == []
    assert any(r["clause_id"] == "c46" and r["source"] == "llm" for r in body["risks"])

    # 刷新重查 GET /reviews/{id} 时 review_meta 与 llm_used 必须持久化保留
    reloaded = client.get(f"/api/v1/reviews/{body['contract_id']}")
    assert reloaded.status_code == 200
    reloaded_body = reloaded.json()
    assert reloaded_body["llm_used"] is True
    assert reloaded_body["review_meta"]["llm_status"] == "completed"
    assert reloaded_body["review_meta"]["llm_covered_clauses"] == meta["total_clauses"]


def test_02_long_contract_partial_batch_failure_and_offline_persistence(client: TestClient):
    lines = ["长合同部分失败测试协议"]
    for i in range(1, 46):
        lines.append(f"第{i}条 商业条款第{i}项，本条款用于验证分批调用部分失败时的未覆盖区间披露。")

    call_idx = 0

    async def partial_fail_invoke(*, schema_cls, system_prompt, user_prompt, **kwargs):
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return ContractReviewLlmOutput(risks=[])
        raise RuntimeError("模拟第二批超时")

    with patch.object(llm_gateway, "invoke_structured", new=AsyncMock(side_effect=partial_fail_invoke)):
        resp = client.post(
            "/api/v1/reviews/upload",
            files=_docx_file(lines, name="partial_45.docx"),
            data={"direction": "payable", "title": "部分失败长合同"},
        )
    assert resp.status_code == 201
    body = resp.json()
    meta = body["review_meta"]
    assert body["llm_used"] is False  # 仅完整覆盖时 llm_used 才为 True
    assert meta["llm_status"] == "partial"
    assert 0 < meta["llm_covered_clauses"] < meta["total_clauses"]
    assert len(meta["llm_failed_batches"]) >= 1
    assert "模拟第二批超时" in meta["llm_failed_batches"][0]["error"]

    reloaded = client.get(f"/api/v1/reviews/{body['contract_id']}").json()
    assert reloaded["review_meta"]["llm_status"] == "partial"
    assert reloaded["review_meta"]["llm_covered_clauses"] == meta["llm_covered_clauses"]
    assert len(reloaded["review_meta"]["llm_failed_batches"]) == len(meta["llm_failed_batches"])

    # 未配置/离线大模型：快速失败并持久化 llm_status=failed、llm_used=False
    async def offline_invoke(*args, **kwargs):
        raise RuntimeError("尚未配置 API Key，请前往系统设置配置大模型")

    with patch.object(llm_gateway, "invoke_structured", new=AsyncMock(side_effect=offline_invoke)) as m_off:
        resp_off = client.post(
            "/api/v1/reviews/upload",
            files=_docx_file(["极简合同", "第一条 含税价，双方友好协商解决。"], name="offline.docx"),
            data={"direction": "payable", "title": "离线仅规则合同"},
        )
    assert resp_off.status_code == 201
    assert m_off.await_count == 1  # fail-fast，不逐批无意义重试
    off_body = resp_off.json()
    assert off_body["llm_used"] is False
    assert off_body["review_meta"]["llm_status"] == "failed"
    assert off_body["review_meta"]["llm_covered_clauses"] == 0

    off_reloaded = client.get(f"/api/v1/reviews/{off_body['contract_id']}").json()
    assert off_reloaded["llm_used"] is False
    assert off_reloaded["review_meta"]["llm_status"] == "failed"


# ==================== 2. 付款智能匹配可信度 & 不盲选 ====================
def test_03_payment_matching_confidence_and_no_blind_selection(client: TestClient):
    c1 = _archive_contract(
        client,
        "HT-MATCH-001",
        title="服务器采购合同A",
        vendor="华东算力有限公司",
        bank_account="6222021001000000111",
        amount_cents=10_000_000,
    )
    c2 = _archive_contract(
        client,
        "HT-MATCH-002",
        title="网络设备采购合同B",
        vendor="华东算力有限公司",
        bank_account="6222021001000000111",
        amount_cents=10_000_000,
    )

    with patch.object(llm_gateway, "invoke_structured", new=AsyncMock(side_effect=RuntimeError("offline"))):
        # 场景 A：仅含金额，无合同号、无收款方、无账号 -> 0 分，严禁自动选中任何合同
        zero_scan = client.post(
            "/api/v1/payments/scan",
            files=_docx_file(["付款申请单", "付款金额：30000元"], name="zero_score.docx"),
        )
        assert zero_scan.status_code == 200
        z = zero_scan.json()
        assert z["matched_contract_id"] is None
        assert z["match_confidence"] == "none"
        assert z["guardrail"] is None
        assert len(z["candidates"]) >= 2
        assert z["candidates"][0]["score"] == 0.0
        assert len(z["candidates"][0]["match_reasons"]) >= 1

        # 场景 B：同供应商两份合同并列平分（无合同编号区分）-> 不盲选，交由人工确认
        tie_scan = client.post(
            "/api/v1/payments/scan",
            files=_docx_file(
                ["付款申请单", "收款单位：华东算力有限公司", "付款金额：30000元"],
                name="tie_score.docx",
            ),
        )
        assert tie_scan.status_code == 200
        t = tie_scan.json()
        assert t["matched_contract_id"] is None
        assert t["match_confidence"] == "low"
        assert "相近" in t["match_status_message"] or "手动" in t["match_status_message"]

        # 场景 C：合同编号 + 收款单位精准命中 -> 高置信度自动匹配
        exact_scan = client.post(
            "/api/v1/payments/scan",
            files=_docx_file(
                [
                    "付款申请单",
                    "合同编号：HT-MATCH-002",
                    "收款单位：华东算力有限公司",
                    "银行账号：6222021001000000111",
                    "付款金额：30000元",
                ],
                name="exact_match.docx",
            ),
        )
        assert exact_scan.status_code == 200
        ex = exact_scan.json()
        assert ex["matched_contract_id"] == c2["id"]
        assert ex["match_confidence"] == "high"
        assert any("合同编号" in r for r in ex["candidates"][0]["match_reasons"])
        assert c1["id"] != ex["matched_contract_id"]


# ==================== 3. 付款四重防线逐项状态 ====================
def test_04_payment_guardrail_per_check_breakdown(client: TestClient):
    c = _archive_contract(
        client,
        "HT-GRD-001",
        vendor="明月供应链有限公司",
        bank_account="6222021001888888888",
        amount_cents=10_000_000,
        schedules=[
            {
                "seq_no": 1,
                "milestone_name": "首付款",
                "planned_amount_cents": 3_000_000,
                "due_date": (date.today() + timedelta(days=5)).isoformat(),
            }
        ],
    )
    detail = client.get(f"/api/v1/contracts/{c['id']}").json()
    sched_id = detail["schedules"][0]["id"]

    # 场景 A：仅填金额（未填收款单位/银行账号，未选节点）-> 2 通过 + 2 待补充，绝不能是 4/4 全通过
    partial = client.post(
        "/api/v1/payments/check-guardrails",
        json={
            "contract_id": c["id"],
            "schedule_id": None,
            "amount_cents": 2_000_000,
            "payee_name_raw": "",
            "bank_account_raw": "",
            "apply_date": date.today().isoformat(),
        },
    )
    assert partial.status_code == 200
    p = partial.json()
    assert p["has_risk_alert"] is False
    assert p["passed_check_count"] == 2
    assert p["pending_check_count"] == 2
    assert p["total_check_count"] == 4
    by_key = {ch["key"]: ch for ch in p["checks"]}
    assert by_key["contract_limit"]["status"] == "passed"
    assert by_key["duplicate_check"]["status"] == "passed"
    assert by_key["schedule_limit"]["status"] == "pending_input"
    assert by_key["payee_account"]["status"] == "pending_input"

    # 场景 B：补齐节点 + 收款单位 + 银行账号 -> 4/4 全通过
    full = client.post(
        "/api/v1/payments/check-guardrails",
        json={
            "contract_id": c["id"],
            "schedule_id": sched_id,
            "amount_cents": 2_000_000,
            "payee_name_raw": "明月供应链有限公司",
            "bank_account_raw": "6222021001888888888",
            "apply_date": date.today().isoformat(),
        },
    )
    assert full.status_code == 200
    f = full.json()
    assert f["has_risk_alert"] is False
    assert f["passed_check_count"] == 4
    assert f["pending_check_count"] == 0
    assert all(ch["status"] == "passed" for ch in f["checks"])


# ==================== 4. 收款核销闭环（分期/部分到账/剩余提醒/未分配回款） ====================
def test_05_receipt_installment_reconciliation_and_remaining_alerts(client: TestClient):
    due = (date.today() + timedelta(days=5)).isoformat()
    c_rec = _archive_contract(
        client,
        "HT-REC-001",
        title="年度软件销售合同",
        vendor="大客户集团股份有限公司",
        direction="receivable",
        amount_cents=10_000_000,
        schedules=[
            {
                "seq_no": 1,
                "milestone_name": "首期到货款",
                "planned_amount_cents": 5_000_000,
                "due_date": due,
            }
        ],
    )
    c_other = _archive_contract(
        client,
        "HT-REC-002",
        title="另一份销售合同",
        vendor="另一家客户有限公司",
        direction="receivable",
        amount_cents=5_000_000,
    )
    sched_id = client.get(f"/api/v1/contracts/{c_rec['id']}").json()["schedules"][0]["id"]

    # 跨合同节点核销必须被拒绝（HTTP 400）
    cross_err = client.post(
        "/api/v1/receipts",
        json={
            "contract_id": c_other["id"],
            "schedule_id": sched_id,
            "amount_cents": 1_000_000,
            "received_at": date.today().isoformat(),
        },
    )
    assert cross_err.status_code == 400

    # 初始工作台预警：显示计划 50,000 元
    dash0 = client.get("/api/v1/dashboard/summary").json()
    rec_alerts0 = [a for a in dash0["upcoming_alerts"] if a["contract_id"] == c_rec["id"] and a["schedule_id"] == sched_id]
    assert len(rec_alerts0) == 1
    assert rec_alerts0[0]["amount_cents"] == 5_000_000
    assert rec_alerts0[0]["direction"] == "receivable"

    # 第 1 笔分期回款 20,000 元 -> 节点变为 partial，预警金额降为剩余 30,000 元
    r1 = client.post(
        "/api/v1/receipts",
        json={
            "contract_id": c_rec["id"],
            "schedule_id": sched_id,
            "amount_cents": 2_000_000,
            "received_at": date.today().isoformat(),
            "note": "分期第1笔",
        },
    )
    assert r1.status_code == 201
    assert r1.json()["schedule_name"] == "首期到货款"

    det1 = client.get(f"/api/v1/contracts/{c_rec['id']}").json()
    assert det1["schedules"][0]["status"] == "partial"
    assert det1["schedules"][0]["executed_amount_cents"] == 2_000_000
    assert det1["schedules"][0]["remaining_amount_cents"] == 3_000_000

    dash1 = client.get("/api/v1/dashboard/summary").json()
    rec_alerts1 = [a for a in dash1["upcoming_alerts"] if a["contract_id"] == c_rec["id"] and a["schedule_id"] == sched_id]
    assert len(rec_alerts1) == 1
    assert rec_alerts1[0]["amount_cents"] == 3_000_000
    assert "已到账" in rec_alerts1[0]["description"]
    assert "剩余" in rec_alerts1[0]["description"]

    # 第 2 笔分期回款 30,000 元 -> 节点变为 paid，预警消失
    r2 = client.post(
        "/api/v1/receipts",
        json={
            "contract_id": c_rec["id"],
            "schedule_id": sched_id,
            "amount_cents": 3_000_000,
            "received_at": date.today().isoformat(),
            "note": "分期第2笔结清",
        },
    )
    assert r2.status_code == 201
    det2 = client.get(f"/api/v1/contracts/{c_rec['id']}").json()
    assert det2["schedules"][0]["status"] == "paid"
    assert det2["schedules"][0]["remaining_amount_cents"] == 0

    dash2 = client.get("/api/v1/dashboard/summary").json()
    rec_alerts2 = [a for a in dash2["upcoming_alerts"] if a["contract_id"] == c_rec["id"] and a["schedule_id"] == sched_id]
    assert len(rec_alerts2) == 0

    # 第 3 笔未指定节点的回款 10,000 元 -> 单列为未分配回款，合同总实收 60,000 元
    r3 = client.post(
        "/api/v1/receipts",
        json={
            "contract_id": c_rec["id"],
            "schedule_id": None,
            "amount_cents": 1_000_000,
            "received_at": date.today().isoformat(),
            "note": "暂未指定节点",
        },
    )
    assert r3.status_code == 201
    det3 = client.get(f"/api/v1/contracts/{c_rec['id']}").json()
    assert det3["unallocated_receipt_cents"] == 1_000_000

    ledger = client.get("/api/v1/reports/contracts").json()
    row = next(x for x in ledger if x["id"] == c_rec["id"])
    assert row["executed_cents"] == 6_000_000
    assert row["unallocated_receipt_cents"] == 1_000_000

    dash3 = client.get("/api/v1/dashboard/summary").json()
    assert dash3["unallocated_receipt_total_cents"] == 1_000_000


# ==================== 5. 台账筛选与 Excel 导出严格一致 ====================
def test_06_excel_export_matches_active_filters(client: TestClient):
    c_pay = _archive_contract(
        client,
        "HT-EXP-PAY",
        title="采购设备合同",
        vendor="华南硬件供应商",
        bank_account="6222021001999999999",
        direction="payable",
        amount_cents=5_000_000,
    )
    c_rec = _archive_contract(
        client,
        "HT-EXP-REC",
        title="技术服务销售合同",
        vendor="华北软件客户公司",
        direction="receivable",
        amount_cents=8_000_000,
    )

    # 1 笔正常付款 + 1 笔带风控特批的付款（故意改错账号）+ 1 笔收款 => 总计 3 条流水，仅 1 条异常预警
    p_ok = client.post(
        "/api/v1/payments",
        json={
            "contract_id": c_pay["id"],
            "apply_date": date.today().isoformat(),
            "amount_cents": 1_000_000,
            "payee_name_raw": "华南硬件供应商",
            "bank_account_raw": "6222021001999999999",
        },
    )
    assert p_ok.status_code == 201

    p_alert = client.post(
        "/api/v1/payments",
        json={
            "contract_id": c_pay["id"],
            "apply_date": date.today().isoformat(),
            "amount_cents": 2_000_000,
            "payee_name_raw": "华南硬件供应商",
            "bank_account_raw": "6222021001000000000",  # 故意篡改账号触发风控预警
            "override_reason": "测试特批留痕",
        },
    )
    assert p_alert.status_code == 201
    assert p_alert.json()["has_risk_alert"] is True

    r_ok = client.post(
        "/api/v1/receipts",
        json={
            "contract_id": c_rec["id"],
            "amount_cents": 3_000_000,
            "received_at": date.today().isoformat(),
        },
    )
    assert r_ok.status_code == 201

    # 校验 cashflow only_alerts=true：屏幕 1 条，Excel 也必须是 1 条（不再导出全部 3 条）
    cf_screen = client.get("/api/v1/reports/cashflow?only_alerts=true").json()
    assert len(cf_screen) == 1
    cf_xlsx = client.get("/api/v1/reports/export?ledger=cashflow&only_alerts=true")
    assert cf_xlsx.status_code == 200
    wb_cf = load_workbook(io.BytesIO(cf_xlsx.content))
    ws_cf = wb_cf.active
    assert ws_cf.max_row == 2  # 1 行表头 + 1 行数据

    # 校验 cashflow cf_type=receipt：Excel 仅导 1 条收款
    cf_rec_xlsx = client.get("/api/v1/reports/export?ledger=cashflow&cf_type=receipt")
    assert cf_rec_xlsx.status_code == 200
    ws_cf_rec = load_workbook(io.BytesIO(cf_rec_xlsx.content)).active
    assert ws_cf_rec.max_row == 2

    # 校验 counterparties role=vendor：Excel 仅导供应商 1 行（不含客户）
    cp_screen = client.get("/api/v1/reports/counterparties?role=vendor").json()
    assert len(cp_screen) == 1
    cp_xlsx = client.get("/api/v1/reports/export?ledger=counterparties&role=vendor")
    assert cp_xlsx.status_code == 200
    ws_cp = load_workbook(io.BytesIO(cp_xlsx.content)).active
    assert ws_cp.max_row == 2
    assert ws_cp.cell(row=2, column=1).value == "华南硬件供应商"

    # 校验 contracts direction=payable：Excel 仅导付款合同 1 行
    ct_xlsx = client.get("/api/v1/reports/export?ledger=contracts&direction=payable")
    assert ct_xlsx.status_code == 200
    ws_ct = load_workbook(io.BytesIO(ct_xlsx.content)).active
    assert ws_ct.max_row == 2
    assert ws_ct.cell(row=2, column=1).value == "HT-EXP-PAY"


# ==================== 6. 批量聚合查询性能验证（消除 5N+1） ====================
def test_07_batch_sql_query_count_is_constant_o1(client: TestClient):
    own = _our_party(client)
    our_id = own["our_entity_id"]
    today_s = date.today().isoformat()
    due_s = (date.today() + timedelta(days=10)).isoformat()

    def _seed_contracts(start_idx: int, count: int) -> None:
        with db_session() as conn:
            for i in range(start_idx, start_idx + count):
                cp_cur = conn.execute(
                    "INSERT INTO counterparties (name, normalized_name) VALUES (?, ?)",
                    (f"批量测试供应商{i}", f"批量测试供应商{i}"),
                )
                cp_id = int(cp_cur.lastrowid)
                c_cur = conn.execute(
                    """
                    INSERT INTO contracts (
                        contract_no, title, our_entity_id, contract_category, status,
                        direction, pricing_mode, original_amount_cents, effective_amount_cents,
                        expiry_date
                    ) VALUES (?, ?, ?, 'main', 'archived', 'payable', 'fixed_amount', 1000000, 1000000, ?)
                    """,
                    (f"BATCH-{i:04d}", f"批量合同{i}", our_id, due_s),
                )
                cid = int(c_cur.lastrowid)
                conn.execute(
                    """
                    INSERT INTO contract_parties (
                        contract_id, party_role, party_name_raw, is_our_entity, counterparty_id, is_designated_payee
                    ) VALUES (?, '乙方', ?, 0, ?, 1)
                    """,
                    (cid, f"批量测试供应商{i}", cp_id),
                )
                s_cur = conn.execute(
                    """
                    INSERT INTO payment_schedules (
                        contract_id, seq_no, milestone_name, planned_amount_cents, due_date, status
                    ) VALUES (?, 1, '首款', 500000, ?, 'unpaid')
                    """,
                    (cid, due_s),
                )
                sid = int(s_cur.lastrowid)
                conn.execute(
                    """
                    INSERT INTO payment_applications (
                        apply_no, contract_id, schedule_id, apply_date, amount_cents,
                        payee_name_raw, status, has_risk_alert
                    ) VALUES (?, ?, ?, ?, 200000, ?, 'paid', 0)
                    """,
                    (f"PAY-B-{i:04d}", cid, sid, today_s, f"批量测试供应商{i}"),
                )

    def _count_queries(fn) -> tuple[int, object]:
        with db_session() as conn:
            stmts: list[str] = []
            conn.set_trace_callback(stmts.append)
            try:
                result = fn(conn)
            finally:
                conn.set_trace_callback(None)
            return len(stmts), result

    _seed_contracts(1, 5)
    q_ledger_5, rows_5 = _count_queries(lambda conn: report_svc.get_contract_ledger(conn))
    q_cp_5, cps_5 = _count_queries(lambda conn: report_svc.get_counterparty_ledger(conn))
    q_dash_5, dash_5 = _count_queries(lambda conn: report_svc.get_dashboard_summary(conn))
    assert len(rows_5) == 5
    assert len(cps_5) == 5
    assert dash_5.active_contract_count == 5

    _seed_contracts(6, 45)  # 扩增 10 倍至 50 份合同
    q_ledger_50, rows_50 = _count_queries(lambda conn: report_svc.get_contract_ledger(conn))
    q_cp_50, cps_50 = _count_queries(lambda conn: report_svc.get_counterparty_ledger(conn))
    q_dash_50, dash_50 = _count_queries(lambda conn: report_svc.get_dashboard_summary(conn))

    assert len(rows_50) == 50
    assert len(cps_50) == 50
    assert dash_50.active_contract_count == 50
    # 查询次数必须与合同数 N 无关（O(1) 恒定，绝不随 N 增长）
    assert q_ledger_50 == q_ledger_5 <= 12
    assert q_cp_50 == q_cp_5 <= 12
    assert q_dash_50 == q_dash_5 <= 18
    # 聚合结果准确性校验：每份合同 10,000 元已付 2,000 元，剩余 8,000 元
    assert all(r.executed_cents == 200_000 and r.remaining_cents == 800_000 for r in rows_50)
    assert dash_50.payable_remaining_cents == 50 * 800_000


# ==================== 7. 连续录单隔离回归 ====================
def test_08_consecutive_payment_scans_isolated(client: TestClient):
    due = (date.today() + timedelta(days=7)).isoformat()
    ca = _archive_contract(
        client,
        "HT-SEQ-A",
        title="甲项目合同",
        vendor="甲供应商有限公司",
        bank_account="6222021001111111111",
        schedules=[{"seq_no": 1, "milestone_name": "首付款", "planned_amount_cents": 3_000_000, "due_date": due}],
    )
    cb = _archive_contract(
        client,
        "HT-SEQ-B",
        title="乙项目合同",
        vendor="乙供应商有限公司",
        bank_account="6222021001222222222",
        schedules=[],
    )
    sa_id = client.get(f"/api/v1/contracts/{ca['id']}").json()["schedules"][0]["id"]

    with patch.object(llm_gateway, "invoke_structured", new=AsyncMock(side_effect=RuntimeError("offline"))):
        res_a = client.post(
            "/api/v1/payments/scan",
            files=_docx_file(
                [
                    "付款申请单",
                    "合同编号：HT-SEQ-A",
                    "收款单位：甲供应商有限公司",
                    "银行账号：6222021001111111111",
                    "付款金额：30000元",
                    "付款事由：首付款",
                ],
                name="pay_a.docx",
            ),
        ).json()
        res_b = client.post(
            "/api/v1/payments/scan",
            files=_docx_file(
                [
                    "付款申请单",
                    "合同编号：HT-SEQ-B",
                    "收款单位：乙供应商有限公司",
                    "银行账号：6222021001222222222",
                    "付款金额：20000元",
                ],
                name="pay_b.docx",
            ),
        ).json()

    assert res_a["matched_contract_id"] == ca["id"]
    assert res_a["matched_schedule_id"] == sa_id
    assert res_b["matched_contract_id"] == cb["id"]
    assert res_b["matched_schedule_id"] is None

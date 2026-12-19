"""契盾核心业务回归测试（覆盖盖章件表格比对、风险反弹复核、补充协议调减、跨合同节点归属与多方客商归集）。"""

from __future__ import annotations

import io
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.database import db_session, init_db
from app.main import app
from app.schemas.archive import ArchiveCommitRequest, DiffTriageLlmOutput, TriageDecisionItem
from app.schemas.review import RecheckItemResult, RevisionRecheckLlmOutput
from app.services.diff_engine import compute_clause_diff
from app.services.llm_gateway import llm_gateway


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LCM_DATA_DIR", str(tmp_path / "data"))
    init_db()
    with TestClient(app) as tc:
        yield tc


def _make_docx(lines: list[str], rows: list[tuple[str, ...]] | None = None) -> bytes:
    doc = DocxDocument()
    for line in lines:
        doc.add_paragraph(line)
    if rows:
        table = doc.add_table(rows=len(rows), cols=len(rows[0]))
        for row, values in zip(table.rows, rows):
            for cell, value in zip(row.cells, values):
                cell.text = value
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _docx_file(lines: list[str], rows: list[tuple[str, ...]] | None = None, name: str = "sample.docx") -> dict:
    return {
        "file": (
            name,
            _make_docx(lines, rows),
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
    vendor: str = "示例供应商",
    vendor_designated: bool = True,
    extra_parties: list[dict] | None = None,
    schedules: list[dict] | None = None,
    direction: str = "payable",
    amount_cents: int = 10_000_000,
) -> dict:
    own = _our_party(client)
    parties = [
        own,
        {
            "party_role": "乙方",
            "party_name_raw": vendor,
            "is_our_entity": False,
            "is_designated_payee": vendor_designated,
        },
        *(extra_parties or []),
    ]
    title = f"测试合同{contract_no}"
    lines = [
        title,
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
            "title": title,
            "contract_no": contract_no,
            "our_entity_id": own["our_entity_id"],
            "direction": direction,
            "original_amount_cents": amount_cents,
            "parties": parties,
            "schedules": schedules or [],
        },
    )
    assert commit.status_code == 201
    return commit.json()


# ==================== 1. 盖章件防篡改表格比对 ====================
def test_01_table_payment_swap_reorder_and_ocr_protection(client: TestClient):
    lines = [
        "示例采购合同",
        "合同编号：REG-TABLE-01",
        "第一条 含税价，争议由人民法院管辖。",
        "第二条 付款安排",
    ]
    original_rows = [("节点", "金额"), ("首款", "30000元"), ("尾款", "70000元")]
    swapped_rows = [("节点", "金额"), ("首款", "70000元"), ("尾款", "30000元")]
    reordered_rows = [("节点", "金额"), ("尾款", "70000元"), ("首款", "30000元")]

    rev = client.post(
        "/api/v1/reviews/upload",
        files=_docx_file(lines, original_rows),
        data={"direction_hint": "payable"},
    )
    assert rev.status_code == 201
    cid = rev.json()["contract_id"]
    assert client.post(f"/api/v1/reviews/{cid}/approve", json={}).status_code == 200

    # 1A. 首款/尾款金额互换 -> 必须列出两个实质变更且无强存说明时拦截返回 409
    insp_swap = client.post(
        "/api/v1/archive/inspect",
        files=_docx_file(lines, swapped_rows),
        data={"manual_pre_seal_contract_id": cid},
    )
    assert insp_swap.status_code == 200
    rep_swap = insp_swap.json()["diff_report"]
    assert rep_swap["has_substantive_diff"] is True
    assert rep_swap["substantive_count"] == 2
    assert len(rep_swap["items"]) == 2
    assert any("首款" in it["ref"] for it in rep_swap["items"])
    assert any("尾款" in it["ref"] for it in rep_swap["items"])
    blocked = client.post(
        f"/api/v1/archive/staging/{insp_swap.json()['staging_id']}/extract",
        json={"skip_ai": True},
    )
    assert blocked.status_code == 409

    # 1B. 即使大模型误将表格金额变动判为 noise，安全兜底仍强制升级为 substantive
    bad_triage = DiffTriageLlmOutput(
        summary="看似排版差异",
        decisions=[
            TriageDecisionItem(block_id="b1", category="noise", title="误判1", reason="测试"),
            TriageDecisionItem(block_id="b2", category="noise", title="误判2", reason="测试"),
        ],
    )
    with patch.object(llm_gateway, "invoke_structured", AsyncMock(return_value=bad_triage)):
        insp_guard = client.post(
            "/api/v1/archive/inspect",
            files=_docx_file(lines, swapped_rows),
            data={"manual_pre_seal_contract_id": cid},
        )
    assert insp_guard.status_code == 200
    assert insp_guard.json()["diff_report"]["has_substantive_diff"] is True
    assert insp_guard.json()["diff_report"]["substantive_count"] == 2

    # 1C. 整行调序且每行对应关系完全不变 -> 判为排版差异（noise），不误报实质篡改
    insp_reorder = client.post(
        "/api/v1/archive/inspect",
        files=_docx_file(lines, reordered_rows),
        data={"manual_pre_seal_contract_id": cid},
    )
    assert insp_reorder.status_code == 200
    rep_reorder = insp_reorder.json()["diff_report"]
    assert rep_reorder["has_substantive_diff"] is False
    assert rep_reorder["substantive_count"] == 0
    assert rep_reorder["noise_count"] == 1
    allow_extract = client.post(
        f"/api/v1/archive/staging/{insp_reorder.json()['staging_id']}/extract",
        json={"skip_ai": True},
    )
    assert allow_extract.status_code == 200

    # 1D. Word 表格 vs 扁平 OCR 金额互换（无 `|`） -> 绝不走词袋判等，必须检出差异
    old_cl = [{"clause_id": "c1", "ref": "第二条 付款安排", "text": "第二条 付款安排\n首款 | 30000元\n尾款 | 70000元"}]
    ocr_swapped = [{"clause_id": "c1", "ref": "第二条 付款安排", "text": "第二条 付款安排\n首款\n70000元\n尾款\n30000元"}]
    diff_ocr = compute_clause_diff(old_cl, ocr_swapped)
    assert diff_ocr["changed_clause_count"] == 1


# ==================== 2. 已解决风险重新出现后阻断审批 ====================
def test_02_reintroduced_risk_reopens_and_blocks_approval(client: TestClient):
    def draft(payment_clause: str) -> dict:
        return _docx_file(
            [
                "示例设备采购合同",
                "第一条 含税价格，争议由人民法院管辖。",
                f"第二条 付款安排：{payment_clause}。",
            ]
        )

    # v1 命中 R05，标记去修改
    v1 = client.post("/api/v1/reviews/upload", files=draft("签约后预付100%"), data={"direction_hint": "payable"})
    assert v1.status_code == 201
    cid = v1.json()["contract_id"]
    r05_v1 = next(r for r in v1.json()["risks"] if r["rule_code"] == "R05")
    assert client.patch(f"/api/v1/reviews/{cid}/risks/{r05_v1['id']}", json={"user_action": "modify"}).status_code == 200

    # v2 消除 R05 -> 正常 resolved 且可审批
    v2 = client.post(f"/api/v1/reviews/{cid}/revisions", files=draft("验收通过后付款"))
    assert v2.status_code == 200
    assert v2.json()["can_approve"] is True
    v2_ver_id = v2.json()["latest_version_id"]
    assert [r["user_action"] for r in v2.json()["risks"] if r["rule_code"] == "R05"] == ["resolved"]

    # v3 重新加入 100% 预付 -> 必须重新显示为 pending，can_approve=False，审批返回 409
    v3 = client.post(f"/api/v1/reviews/{cid}/revisions", files=draft("签约后预付100%"))
    assert v3.status_code == 200
    v3_body = v3.json()
    assert [r["user_action"] for r in v3_body["risks"] if r["rule_code"] == "R05"] == ["pending"]
    assert v3_body["can_approve"] is False
    assert client.post(f"/api/v1/reviews/{cid}/approve", json={}).status_code == 409

    # 历史版本 v2 的 resolved 处置记录应保留在原版本中
    with db_session() as conn:
        v2_rows = conn.execute(
            "SELECT user_action FROM review_risks WHERE version_id = ? AND rule_code = 'R05'",
            (v2_ver_id,),
        ).fetchall()
        assert [r["user_action"] for r in v2_rows] == ["resolved"]

    # v3 再次标记去修改，即使 LLM 误判已解决，只要确定性规则仍命中也必须阻止审批
    r05_v3 = next(r for r in v3_body["risks"] if r["rule_code"] == "R05")
    assert client.patch(f"/api/v1/reviews/{cid}/risks/{r05_v3['id']}", json={"user_action": "modify"}).status_code == 200
    fake_resolved = RevisionRecheckLlmOutput(
        summary="误判已改",
        recheck_results=[RecheckItemResult(risk_id=r05_v3["id"], is_resolved=True, recheck_comment="误判")],
        new_risks=[],
    )
    with patch.object(llm_gateway, "invoke_structured", AsyncMock(return_value=fake_resolved)):
        v4_still_bad = client.post(f"/api/v1/reviews/{cid}/revisions", files=draft("签约后预付100%"))
    assert v4_still_bad.status_code == 200
    assert v4_still_bad.json()["can_approve"] is False
    assert client.post(f"/api/v1/reviews/{cid}/approve", json={}).status_code == 409

    # 再次彻底修改后应正常恢复可审批
    r05_v4 = next(r for r in v4_still_bad.json()["risks"] if r["rule_code"] == "R05")
    client.patch(f"/api/v1/reviews/{cid}/risks/{r05_v4['id']}", json={"user_action": "modify"})
    v5_fixed = client.post(f"/api/v1/reviews/{cid}/revisions", files=draft("验收合格后 15 日内付款"))
    assert v5_fixed.status_code == 200
    assert v5_fixed.json()["can_approve"] is True
    assert client.post(f"/api/v1/reviews/{cid}/approve", json={}).status_code == 200


# ==================== 3. 补充协议调减/调增/冲突识别 ====================
@pytest.mark.parametrize(
    ("clause_text", "expected_delta", "expected_eff", "expected_conflict"),
    [
        ("本次减少金额：20,000元。", -2_000_000, 8_000_000, False),
        ("本次减少金额：−2万元。", -2_000_000, 8_000_000, False),
        ("本次减少金额：-20,000元。", -2_000_000, 8_000_000, False),
        ("原合同金额 100,000 元，现因缩减配置扣减合同价款 2 万元。", -2_000_000, 8_000_000, False),
        ("本次增加金额：2万元。", 2_000_000, 12_000_000, False),
        ("将合同总金额由 100,000 元调整为 80,000 元。", -2_000_000, 8_000_000, False),
        ("本次增加金额：-20,000元。", 2_000_000, None, True),
        ("本次减少金额：+20,000元。", -2_000_000, None, True),
    ],
)
def test_03_supplement_amount_direction_and_conflicts(
    client: TestClient,
    clause_text: str,
    expected_delta: int,
    expected_eff: int | None,
    expected_conflict: bool,
):
    main = _archive_contract(client, "REG-SUP-MAIN")
    sup_src = _docx_file(
        [
            "设备采购补充协议",
            "合同编号：REG-SUP-01",
            "关联主合同 REG-SUP-MAIN",
            clause_text,
        ]
    )
    insp = client.post("/api/v1/archive/inspect", files=sup_src)
    assert insp.status_code == 200
    sid = insp.json()["staging_id"]
    ext = client.post(f"/api/v1/archive/staging/{sid}/extract", json={"skip_ai": True})
    assert ext.status_code == 200
    form = ext.json()

    assert form["contract_category"] == "supplement"
    assert form["parent_contract_id"] == main["id"]
    assert form["original_amount_cents"] == expected_delta
    assert form["amount_direction_conflict"] is expected_conflict

    if not expected_conflict and expected_eff is not None:
        submission = {k: form[k] for k in ArchiveCommitRequest.model_fields}
        cm = client.post(f"/api/v1/archive/staging/{sid}/commit", json=submission)
        assert cm.status_code == 201
        refreshed = client.get(f"/api/v1/contracts/{main['id']}").json()
        assert refreshed["effective_amount_cents"] == expected_eff


# ==================== 4. 跨合同节点归属硬校验（禁特批覆盖） ====================
def test_04_cross_contract_schedule_rejected_for_payments_and_receipts(client: TestClient):
    contract_a = _archive_contract(
        client,
        "REG-PLAN-A",
        vendor="甲供应商",
        schedules=[
            {
                "milestone_name": "甲厂首款",
                "planned_amount_cents": 2_000_000,
                "due_date": date.today().isoformat(),
            }
        ],
    )
    contract_b = _archive_contract(client, "REG-PLAN-B", vendor="乙供应商", schedules=[])
    schedule_a_id = contract_a["schedules"][0]["id"]

    mismatched_payment = {
        "contract_id": contract_b["id"],
        "schedule_id": schedule_a_id,
        "amount_cents": 2_000_000,
        "apply_date": date.today().isoformat(),
        "payee_name_raw": "乙供应商",
    }

    # 预检必须直接报错，不能提示四重防线通过
    check = client.post("/api/v1/payments/check-guardrails", json=mismatched_payment)
    assert check.status_code == 400
    assert check.json()["detail"]["error_code"] == "SCHEDULE_CONTRACT_MISMATCH"

    # 直接提交与带特批理由提交均必须硬拒绝
    create_no_override = client.post("/api/v1/payments", json=mismatched_payment)
    assert create_no_override.status_code == 400

    create_with_override = client.post(
        "/api/v1/payments",
        json={**mismatched_payment, "override_reason": "尝试特批绕过跨合同校验"},
    )
    assert create_with_override.status_code == 400

    # 收款登记同样拒绝跨合同节点
    rec_contract = _archive_contract(client, "REG-REC-C", vendor="丙客户", direction="receivable")
    bad_receipt = client.post(
        "/api/v1/receipts",
        json={
            "contract_id": rec_contract["id"],
            "schedule_id": schedule_a_id,
            "amount_cents": 1_000_000,
            "received_at": date.today().isoformat(),
        },
    )
    assert bad_receipt.status_code == 400

    # 甲合同应付提醒完整保留，乙合同未新增实付记录
    alerts = client.get("/api/v1/dashboard/summary").json()["upcoming_alerts"]
    assert sum(1 for row in alerts if row["contract_id"] == contract_a["id"]) == 1
    assert client.get("/api/v1/payments").json() == []


# ==================== 5. 多方合同参与关系与结算关系分离 ====================
def test_05_multiparty_guarantor_and_unallocated_counterparty_ledger(client: TestClient):
    # 5A. 明确指定收款方 + 担保方：担保方不计结算金额，Excel 汇总与合同台账完全一致
    c1 = _archive_contract(
        client,
        "REG-MULTI-01",
        vendor="示例收款方",
        vendor_designated=True,
        extra_parties=[{"party_role": "丙方（仅担保）", "party_name_raw": "示例担保方"}],
    )
    p1 = client.post(
        "/api/v1/payments",
        json={
            "contract_id": c1["id"],
            "amount_cents": 3_000_000,
            "apply_date": date.today().isoformat(),
            "payee_name_raw": "示例收款方",
        },
    )
    assert p1.status_code == 201
    assert client.patch(f"/api/v1/payments/{p1.json()['id']}/status", json={"status": "paid"}).status_code == 200

    rows = client.get("/api/v1/reports/counterparties").json()
    by_name = {r["name"]: r for r in rows}
    assert by_name["示例收款方"]["payable_total_cents"] == 10_000_000
    assert by_name["示例收款方"]["paid_cents"] == 3_000_000
    assert by_name["示例收款方"]["payable_remaining_cents"] == 7_000_000
    assert by_name["示例收款方"]["roles"] == ["vendor"]
    assert by_name["示例收款方"]["needs_allocation_review"] is False

    assert by_name["示例担保方"]["payable_total_cents"] == 0
    assert by_name["示例担保方"]["paid_cents"] == 0
    assert by_name["示例担保方"]["payable_remaining_cents"] == 0
    assert by_name["示例担保方"]["roles"] == ["participant"]

    # 仅供应商筛选不应包含纯担保方
    vendors_only = client.get("/api/v1/reports/counterparties?role=vendor").json()
    assert [r["name"] for r in vendors_only] == ["示例收款方"]

    exp = client.get("/api/v1/reports/export?ledger=counterparties")
    assert exp.status_code == 200
    ws = load_workbook(io.BytesIO(exp.content), read_only=True).active
    sums = [sum((row[i] or 0) for row in ws.iter_rows(min_row=2, values_only=True)) for i in (3, 4, 5)]
    assert sums == [100000, 30000, 70000]

    # 5B. 多名非担保方且缺少分配规则：禁止重复计入合同总额，标记待核对，实付仅归属实际收款方
    c2 = _archive_contract(
        client,
        "REG-MULTI-02",
        vendor="联合供应A公司",
        vendor_designated=False,
        extra_parties=[{"party_role": "丙方（联合供货）", "party_name_raw": "联合供应B公司", "is_designated_payee": False}],
    )
    p2 = client.post(
        "/api/v1/payments",
        json={
            "contract_id": c2["id"],
            "amount_cents": 2_000_000,
            "apply_date": date.today().isoformat(),
            "payee_name_raw": "联合供应A公司",
        },
    )
    assert p2.status_code == 201
    assert client.patch(f"/api/v1/payments/{p2.json()['id']}/status", json={"status": "paid"}).status_code == 200

    rows2 = {r["name"]: r for r in client.get("/api/v1/reports/counterparties").json()}
    assert rows2["联合供应A公司"]["payable_total_cents"] == 0
    assert rows2["联合供应A公司"]["paid_cents"] == 2_000_000
    assert rows2["联合供应A公司"]["needs_allocation_review"] is True
    assert rows2["联合供应B公司"]["payable_total_cents"] == 0
    assert rows2["联合供应B公司"]["paid_cents"] == 0
    assert rows2["联合供应B公司"]["needs_allocation_review"] is True
    assert sum(r["paid_cents"] for r in rows2.values()) == 5_000_000

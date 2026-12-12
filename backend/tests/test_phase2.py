"""Phase 2 合同归档全链路自动化测试：盖章件召回与三色防篡改比对、撤销/填因强存、多方要素入账、补充协议重算与框架合同。"""

from __future__ import annotations

import io
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.database import db_session, init_db
from app.main import app
from app.schemas.archive import (
    ContractExtractionLlmOutput,
    DiffTriageLlmOutput,
    ExtractedPartyLlm,
    ExtractedScheduleLlm,
    TriageDecisionItem,
)
from app.schemas.review import ContractReviewLlmOutput
from app.services.llm_gateway import llm_gateway


def _make_docx(paragraphs: list[str]) -> bytes:
    doc = DocxDocument()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LCM_DATA_DIR", str(tmp_path / "data"))
    init_db()
    with TestClient(app) as tc:
        # 设为真实主公司名，便于测试自动识别我方主体
        ents = tc.get("/api/v1/settings/our-entities").json()
        tc.put(f"/api/v1/settings/our-entities/{ents[0]['id']}", json={"name": "星辰科技有限公司"})
        yield tc


def _create_approved_pre_seal(client: TestClient, paragraphs: list[str], filename: str = "pre.docx") -> int:
    docx_bytes = _make_docx(paragraphs)
    mock_rev = ContractReviewLlmOutput(
        inferred_title=paragraphs[0],
        inferred_direction="payable",
        inferred_counterparty="上海云帆供应链有限公司",
        executive_summary="无高危风险",
        risks=[],
    )
    with patch.object(llm_gateway, "invoke_structured", AsyncMock(return_value=mock_rev)):
        up = client.post(
            "/api/v1/reviews/upload",
            files={"file": (filename, docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            data={"direction_hint": "payable"},
        )
    assert up.status_code == 201
    cid = up.json()["contract_id"]
    for rk in up.json()["risks"]:
        client.patch(f"/api/v1/reviews/{cid}/risks/{rk['id']}", json={"user_action": "ignore", "ignore_reason": "已确认"})
    ap = client.post(f"/api/v1/reviews/{cid}/approve", json={})
    assert ap.status_code == 200
    assert ap.json()["status"] == "approved_pre_seal"
    return cid


def test_scenario_a_tampered_stamped_contract_cancel_and_force_save(client: TestClient):
    pre_paras = [
        "云帆供应链年度采购合同",
        "合同编号：____  签订日期：____年__月__日",
        "甲方：星辰科技有限公司  乙方：上海云帆供应链有限公司",
        "第一条 采购标的与总价：工业网关 200 台，含 13% 增值税专用发票总价 300,000.00 元。",
        "第二条 付款方式：签约后付 30% 预付款，验收合格后 30 日内付 60%，质保金 10%。",
        "第三条 争议解决：提交甲方所在地人民法院管辖。",
    ]
    pre_cid = _create_approved_pre_seal(client, pre_paras, "yunfan_pre.docx")

    # 模拟盖章件：偷改了第二条付款比例（30%/60% -> 80%/20%），同时正常补填了编号与日期
    tampered_paras = [
        "云帆供应链年度采购合同",
        "合同编号：HT-2026-089  签订日期：2026年11月25日",
        "甲方：星辰科技有限公司  乙方：上海云帆供应链有限公司",
        "第一条 采购标的与总价：工业网关 200 台，含 13% 增值税专用发票总价 300,000.00 元。",
        "第二条 付款方式：签约后 3 日内付 80% 货款，验收合格后付 20%。",
        "第三条 争议解决：提交甲方所在地人民法院管辖。",
    ]
    tampered_bytes = _make_docx(tampered_paras)

    mock_triage = DiffTriageLlmOutput(
        summary="发现 1 处付款比例实质篡改，1 处编号日期正常补填",
        decisions=[
            TriageDecisionItem(block_id="b1", category="fillin", title="合同编号与日期补填", reason="空白处手写补填"),
            TriageDecisionItem(block_id="b2", category="substantive", title="付款比例被偷改", reason="预付款由 30% 改为 80%"),
        ],
    )
    with patch.object(llm_gateway, "invoke_structured", AsyncMock(return_value=mock_triage)):
        insp = client.post(
            "/api/v1/archive/inspect",
            files={"file": ("yunfan_stamped_tampered.docx", tampered_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
    assert insp.status_code == 200
    ib = insp.json()
    assert ib["matched_contract_id"] == pre_cid
    assert ib["diff_report"]["has_substantive_diff"] is True
    assert ib["diff_report"]["substantive_count"] >= 1

    # 未勾选强制保存直接抽取必须返回 409
    blocked = client.post(f"/api/v1/archive/staging/{ib['staging_id']}/extract", json={"override_diff": False})
    assert blocked.status_code == 409

    # 1）先验证「撤销归档」路径
    cancel_res = client.post(f"/api/v1/archive/staging/{ib['staging_id']}/cancel", json={"note": "退回供应商重签"})
    assert cancel_res.status_code == 200
    assert cancel_res.json()["tamper_blocked"] is True

    # 2）重新上传并验证「填因强存」路径
    with patch.object(llm_gateway, "invoke_structured", AsyncMock(return_value=mock_triage)):
        insp2 = client.post(
            "/api/v1/archive/inspect",
            files={"file": ("yunfan_stamped_tampered.docx", tampered_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
    sid2 = insp2.json()["staging_id"]

    mock_extract = ContractExtractionLlmOutput(
        contract_no="HT-2026-089",
        title="云帆供应链年度采购合同",
        contract_category="main",
        direction="payable",
        is_multiparty=False,
        pricing_mode="fixed_amount",
        tax_rate_percent=13.0,
        amount_yuan=Decimal("300000.00"),
        subject_matter="工业网关 200 台",
        effective_date="2026-11-25",
        expiry_date="2027-11-24",
        parties=[
            ExtractedPartyLlm(party_role="甲方", party_name="星辰科技有限公司", is_our_entity=True),
            ExtractedPartyLlm(
                party_role="乙方",
                party_name="上海云帆供应链有限公司",
                is_our_entity=False,
                bank_name="招商银行上海分行",
                bank_account="6222 0210 0198 3321 889",
                is_designated_payee=True,
            ),
        ],
        schedules=[
            ExtractedScheduleLlm(seq_no=1, milestone_name="第1期预付款", ratio_percent=80, planned_amount_yuan=Decimal("240000"), due_date="2026-11-28"),
            ExtractedScheduleLlm(seq_no=2, milestone_name="第2期验收款", ratio_percent=20, planned_amount_yuan=Decimal("60000"), due_date="2027-02-01"),
        ],
    )
    with patch.object(llm_gateway, "invoke_structured", AsyncMock(return_value=mock_extract)):
        ext_res = client.post(
            f"/api/v1/archive/staging/{sid2}/extract",
            json={"override_diff": True, "override_reason": "张总急单特批同意调整付款比例"},
        )
    assert ext_res.status_code == 200
    form = ext_res.json()
    assert form["archived_with_diff_override"] is True
    assert form["original_amount_cents"] == 30_000_000
    assert len(form["schedules"]) == 2

    commit_res = client.post(
        f"/api/v1/archive/staging/{sid2}/commit",
        json={
            "contract_no": form["contract_no"],
            "title": form["title"],
            "our_entity_id": form["our_entity_id"],
            "contract_category": "main",
            "direction": form["direction"],
            "is_multiparty": False,
            "pricing_mode": "fixed_amount",
            "tax_rate_percent": 13.0,
            "original_amount_cents": form["original_amount_cents"],
            "subject_matter": form["subject_matter"],
            "effective_date": form["effective_date"],
            "expiry_date": form["expiry_date"],
            "parties": form["parties"],
            "schedules": form["schedules"],
        },
    )
    assert commit_res.status_code == 201
    committed = commit_res.json()
    assert committed["id"] == pre_cid
    assert committed["status"] == "archived"
    assert committed["has_pre_seal_approval"] is True
    assert committed["archived_with_diff_override"] is True
    assert committed["diff_override_reason"] == "张总急单特批同意调整付款比例"
    assert committed["diff_report"] is not None

    # 验证原件下载端点可用
    dl = client.get(f"/api/v1/contracts/{pre_cid}/versions/{committed['archived_version_id']}/file")
    assert dl.status_code == 200 and len(dl.content) > 100


def test_scenario_c_supplement_recalc_multiparty_and_framework_direct_archive(client: TestClient):
    # 1. 无前置审批直接归档一份三方主合同（总额 ¥200,000.00）
    master_bytes = _make_docx([
        "三方设备采购与物流协议",
        "合同编号：HT-2026-100",
        "甲方：星辰科技有限公司 乙方：苏州华鼎精密制造有限公司 丙方：捷达物流有限公司",
        "第一条 总金额 200,000 元，含 13% 增值税专用发票。",
    ])
    insp_m = client.post(
        "/api/v1/archive/inspect",
        files={"file": ("master_3party.docx", master_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert insp_m.status_code == 200
    assert insp_m.json()["matched_contract_id"] is None  # 无前置审批

    sid_m = insp_m.json()["staging_id"]
    ext_m = client.post(f"/api/v1/archive/staging/{sid_m}/extract", json={}).json()  # 无 API key 自动走兜底抽取
    assert ext_m["has_pre_seal_approval"] is False
    assert ext_m["is_multiparty"] is True

    cm = client.post(
        f"/api/v1/archive/staging/{sid_m}/commit",
        json={
            "contract_no": "HT-2026-100",
            "title": "三方设备采购与物流协议",
            "our_entity_id": ext_m["our_entity_id"],
            "contract_category": "main",
            "direction": "payable",
            "is_multiparty": True,
            "pricing_mode": "fixed_amount",
            "original_amount_cents": 20_000_000,
            "subject_matter": "三方设备采购与配送",
            "effective_date": "2026-11-01",
            "expiry_date": "2027-10-31",
            "parties": ext_m["parties"],
            "schedules": [
                {"seq_no": 1, "milestone_name": "首付款", "planned_amount_cents": 6_000_000, "due_date": "2026-11-10"},
                {"seq_no": 2, "milestone_name": "尾款", "planned_amount_cents": 14_000_000, "due_date": "2027-01-10"},
            ],
        },
    )
    assert cm.status_code == 201
    master_id = cm.json()["id"]
    assert cm.json()["is_multiparty"] is True
    assert len(cm.json()["parties"]) == 3

    # 2. 归档一份补充协议（+¥50,000.00）挂载到主合同，验证主合同生效总额自动变为 ¥250,000.00
    sup_bytes = _make_docx([
        "三方设备采购与物流协议之补充协议",
        "合同编号：HT-2026-100-SUP1",
        "双方同意对主合同 HT-2026-100 增加采购金额 50,000 元。",
    ])
    insp_s = client.post(
        "/api/v1/archive/inspect",
        files={"file": ("sup1.docx", sup_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    sid_s = insp_s.json()["staging_id"]
    ext_s = client.post(f"/api/v1/archive/staging/{sid_s}/extract", json={}).json()
    assert ext_s["contract_category"] == "supplement"
    assert ext_s["parent_contract_id"] == master_id

    cs = client.post(
        f"/api/v1/archive/staging/{sid_s}/commit",
        json={
            "contract_no": "HT-2026-100-SUP1",
            "title": "三方设备采购与物流协议之补充协议",
            "our_entity_id": ext_m["our_entity_id"],
            "contract_category": "supplement",
            "parent_contract_id": master_id,
            "direction": "payable",
            "is_multiparty": True,
            "pricing_mode": "fixed_amount",
            "original_amount_cents": 5_000_000,
            "subject_matter": "增购配件",
            "parties": ext_m["parties"],
            "schedules": [],
        },
    )
    assert cs.status_code == 201

    master_after = client.get(f"/api/v1/contracts/{master_id}").json()
    assert master_after["original_amount_cents"] == 20_000_000
    assert master_after["effective_amount_cents"] == 25_000_000
    assert master_after["supplement_count"] == 1
    assert len(master_after["supplements"]) == 1

    # 3. 归档一份框架单价合同（无固定总额），并验证 FTS5 索引已写入
    fw_bytes = _make_docx([
        "年度铝合金外壳框架采购协议",
        "本协议为框架协议无固定总金额，按单价据实结算。",
    ])
    insp_fw = client.post(
        "/api/v1/archive/inspect",
        files={"file": ("fw.docx", fw_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    sid_fw = insp_fw.json()["staging_id"]
    ext_fw = client.post(f"/api/v1/archive/staging/{sid_fw}/extract", json={}).json()
    assert ext_fw["pricing_mode"] == "framework_open"

    cfw = client.post(
        f"/api/v1/archive/staging/{sid_fw}/commit",
        json={
            "contract_no": "FW-2026-01",
            "title": "年度铝合金外壳框架采购协议",
            "our_entity_id": ext_m["our_entity_id"],
            "contract_category": "main",
            "direction": "payable",
            "is_multiparty": False,
            "pricing_mode": "framework_open",
            "original_amount_cents": 0,
            "subject_matter": "铝合金外壳框架供货",
            "parties": ext_fw["parties"],
            "schedules": [],
        },
    )
    assert cfw.status_code == 201
    assert cfw.json()["pricing_mode"] == "framework_open"
    assert cfw.json()["effective_amount_cents"] == 0

    # 验证 SQLite FTS5 全文检索可用
    with db_session() as conn:
        fts_hits = conn.execute(
            "SELECT contract_id FROM contracts_fts WHERE contracts_fts MATCH '铝合金'"
        ).fetchall()
        assert len(fts_hits) == 1

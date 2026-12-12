"""Phase 1 盖章前合同审批全链路自动化测试：红线规则引擎、多轮修订比对、旧风险复核、Word 批注导出与审批锁定。"""

from __future__ import annotations

import io
from unittest.mock import AsyncMock, patch

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.database import init_db
from app.main import app
from app.schemas.review import (
    ContractReviewLlmOutput,
    LlmRiskItem,
    RecheckItemResult,
    RevisionRecheckLlmOutput,
)
from app.services.llm_gateway import llm_gateway
from app.services.rule_engine import parse_cn_money_to_cents, run_redline_rules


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
        yield tc


def test_rule_engine_money_mismatch_and_redlines():
    assert parse_cn_money_to_cents("贰拾肆万元整") == 24_000_000
    assert parse_cn_money_to_cents("叁拾万伍仟元叁角贰分") == 30_500_032

    clauses = [
        {"clause_id": "c1", "ref": "第一条 金额", "text": "本合同总额人民币 240,000 元（大写：贰拾伍万元整），签约后一次性支付100%费用。"},
        {"clause_id": "c2", "ref": "第二条 期限", "text": "期满前 30 日未提出异议的自动续期 12 个月。"},
    ]
    full = "\n".join(c["text"] for c in clauses)
    hits = run_redline_rules(
        normalized_text=full,
        clauses=clauses,
        direction="payable",
        enabled_rule_ids={"R01", "R02", "R03", "R04", "R05"},
    )
    codes = {h.rule_code for h in hits}
    assert codes == {"R01", "R02", "R03", "R04", "R05"}


def test_full_pre_seal_review_revision_and_approve_loop(client: TestClient):
    v1_docx = _make_docx([
        "云服务器托管与运维服务协议",
        "第一条 服务期限：服务期 12 个月，到期前 30 日未书面解约自动续期 12 个月。",
        "第二条 金额与付款：总费用 240,000 元，甲方签约后一次性支付100%费用。",
        "第三条 违约责任：乙方机房故障不承担任何赔偿责任。",
    ])

    mock_v1_llm = ContractReviewLlmOutput(
        inferred_title="云服务器托管与运维服务协议",
        inferred_direction="payable",
        inferred_counterparty="极光云计算股份有限公司",
        executive_summary="存在高额预付、自动续约与乙方免责三项风险",
        risks=[
            LlmRiskItem(
                severity="high",
                clause_id="c4",
                clause_ref="第三条 违约责任",
                original_excerpt="乙方机房故障不承担任何赔偿责任",
                risk_desc="乙方完全免责，我方业务受损无任何保障。",
                suggestion="补充 SLA 低于 99.9% 时的退费与直接损失赔偿条款。",
            )
        ],
    )

    # 1. 上传 v1（规则引擎 + LLM 混合审查）
    with patch.object(llm_gateway, "invoke_structured", AsyncMock(return_value=mock_v1_llm)):
        r1 = client.post(
            "/api/v1/reviews/upload",
            files={"file": ("cloud_v1.docx", v1_docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            data={"direction_hint": "payable"},
        )
    assert r1.status_code == 201
    d1 = r1.json()
    cid = d1["contract_id"]
    assert d1["status"] == "reviewing"
    assert d1["latest_version_no"] == 1
    assert d1["can_approve"] is False
    assert d1["llm_used"] is True
    assert len(d1["risks"]) >= 4  # 规则命中 R02/R03/R04/R05 + LLM 1条

    # 2. 尚未处置风险时直接审批必须返回 409
    premature = client.post(f"/api/v1/reviews/{cid}/approve", json={})
    assert premature.status_code == 409

    # 3. 逐条处置：前2条标记“去修改”（触发 pending_revision），其余标记“忽略”
    modify_ids = [d1["risks"][0]["id"], d1["risks"][-1]["id"]]
    ignore_ids = [r["id"] for r in d1["risks"] if r["id"] not in modify_ids]

    for rid in modify_ids:
        u = client.patch(f"/api/v1/reviews/{cid}/risks/{rid}", json={"user_action": "modify"})
        assert u.status_code == 200
        assert u.json()["status"] == "pending_revision"

    for rid in ignore_ids:
        u = client.patch(
            f"/api/v1/reviews/{cid}/risks/{rid}",
            json={"user_action": "ignore", "ignore_reason": "业务急单老板已特批接受"},
        )
        assert u.status_code == 200

    # 4. 导出 Word 审阅批注稿 & Markdown 审阅意见单
    exp_docx = client.get(f"/api/v1/reviews/{cid}/export-comments?format=docx")
    assert exp_docx.status_code == 200
    parsed_export = DocxDocument(io.BytesIO(exp_docx.content))
    full_exported = "\n".join(p.text for p in parsed_export.paragraphs)
    assert "合同审阅批注稿" in full_exported and "【批注" in full_exported

    exp_md = client.get(f"/api/v1/reviews/{cid}/export-comments?format=markdown")
    assert exp_md.status_code == 200
    assert "业务急单老板已特批接受" in exp_md.text

    # 5. 上传线下修改后的 v2 修订版，验证自动 Diff + 旧风险复核解决 + 忽略项保留
    v2_docx = _make_docx([
        "云服务器托管与运维服务协议",
        "第一条 服务期限：服务期 12 个月，到期自动终止，续约须另行书面签署。",
        "第二条 金额与付款：含税总费用 240,000 元（含 6% 增值税专用发票），甲方付 30% 预付款，验收合格付 70%。",
        "第三条 违约责任：乙方 SLA 低于 99.9% 应按比例退费并赔偿直接损失；争议提交甲方所在地人民法院管辖。",
    ])

    mock_recheck = RevisionRecheckLlmOutput(
        summary="所要求修改的风险项均已落实到位，未发现新增风险。",
        recheck_results=[
            RecheckItemResult(risk_id=rid, is_resolved=True, recheck_comment="已按建议完成修改")
            for rid in modify_ids
        ],
        new_risks=[],
    )
    with patch.object(llm_gateway, "invoke_structured", AsyncMock(return_value=mock_recheck)):
        r2 = client.post(
            f"/api/v1/reviews/{cid}/revisions",
            files={"file": ("cloud_v2.docx", v2_docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["latest_version_no"] == 2
    assert d2["latest_diff"] is not None
    assert d2["latest_diff"]["changed_clause_count"] >= 2
    assert d2["can_approve"] is True
    assert sum(1 for r in d2["risks"] if r["user_action"] == "resolved") == len(modify_ids)
    assert sum(1 for r in d2["risks"] if r["user_action"] == "ignore") == len(ignore_ids)

    # 6. 确认通过审批，锁定待盖章终稿
    app_res = client.post(f"/api/v1/reviews/{cid}/approve", json={"confirm_note": "复核无误，准予用印"})
    assert app_res.status_code == 200
    d3 = app_res.json()
    assert d3["status"] == "approved_pre_seal"

    # 列表确认状态正确
    q = client.get("/api/v1/reviews?status=approved_pre_seal").json()
    assert any(item["contract_id"] == cid for item in q)


def test_offline_rule_only_graceful_fallback(client: TestClient):
    """未配置 API Key 时，不崩溃并自动降级为纯本地规则引擎完成审查与复核。"""
    v1_docx = _make_docx([
        "简易采购合同",
        "第一条 总价 100,000 元，签约后一次性支付100%全部货款。",
    ])
    r = client.post(
        "/api/v1/reviews/upload",
        files={"file": ("offline.docx", v1_docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["llm_used"] is False
    assert "本地红线规则引擎" in body["llm_notice"]
    assert len(body["risks"]) >= 2  # R02 + R04 + R05

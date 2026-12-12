"""Phase 0 自动化验收测试：SQLite WAL/FTS5、设置管理、我方主体、密码锁、大模型网关、文档解析与去红章 OCR、一键备份恢复。"""

from __future__ import annotations

import io
import zipfile
from unittest.mock import AsyncMock, patch

import cv2
import pymupdf
import numpy as np
import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.database import init_db
from app.main import app
from app.services.llm_gateway import Desensitizer, extract_json_text, llm_gateway


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LCM_DATA_DIR", str(tmp_path / "data"))
    init_db()
    with TestClient(app) as tc:
        yield tc


def test_health_and_default_seed(client: TestClient):
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["db_ok"] is True
    assert body["ocr_engine"] == "rapidocr"
    assert body["password_enabled"] is False
    assert body["authenticated"] is True

    entities = client.get("/api/v1/settings/our-entities").json()
    assert len(entities) == 1
    assert entities[0]["is_default"] is True


def test_our_entities_crud(client: TestClient):
    # 新增第二家关联公司并设为默认
    res = client.post(
        "/api/v1/settings/our-entities",
        json={
            "name": "星辰科技有限公司",
            "short_name": "星辰主公司",
            "tax_id": "91310115MA1K48902X",
            "is_default": True,
        },
    )
    assert res.status_code == 201
    new_ent = res.json()
    assert new_ent["name"] == "星辰科技有限公司"
    assert new_ent["is_default"] is True

    # 列表确认唯一默认主体
    all_ents = client.get("/api/v1/settings/our-entities").json()
    assert len(all_ents) == 2
    defaults = [e for e in all_ents if e["is_default"]]
    assert len(defaults) == 1 and defaults[0]["id"] == new_ent["id"]

    # 不能删除默认主体
    del_default = client.delete(f"/api/v1/settings/our-entities/{new_ent['id']}")
    assert del_default.status_code == 400

    # 可以删除非默认主体
    non_default = [e for e in all_ents if not e["is_default"]][0]
    assert client.delete(f"/api/v1/settings/our-entities/{non_default['id']}").status_code == 200


def test_ai_settings_encryption_and_redlines(client: TestClient):
    res = client.put(
        "/api/v1/settings/ai",
        json={
            "llm_mode": "api",
            "llm_base_url": "https://api.deepseek.com/v1",
            "llm_model": "deepseek-chat",
            "llm_api_key": "sk-secret-1234567890abcd",
            "llm_temperature": 0.1,
            "llm_timeout_sec": 60,
            "mask_pii": True,
            "ocr_engine": "rapidocr",
            "remove_red_stamp": True,
            "detect_seal": True,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["llm_has_key"] is True
    assert body["llm_api_key_masked"] == "sk-***abcd"
    assert body["mask_pii"] is True

    # 再次保存时不传 llm_api_key（None）应保留原密钥
    res2 = client.put(
        "/api/v1/settings/ai",
        json={
            "llm_mode": "local",
            "llm_base_url": "http://127.0.0.1:11434/v1",
            "llm_model": "qwen2.5:14b",
            "ocr_engine": "vlm",
            "vlm_base_url": "http://127.0.0.1:11434/v1",
            "vlm_model": "qwen2.5vl:7b",
        },
    )
    assert res2.status_code == 200
    assert res2.json()["llm_has_key"] is True
    assert res2.json()["llm_mode"] == "local"

    # 红线规则库读写
    rules = client.get("/api/v1/settings/review-rules").json()
    assert len(rules["rules"]) >= 5
    updated_rules = client.put(
        "/api/v1/settings/review-rules",
        json={"enabled_rule_ids": ["R01", "R02"], "custom_preferences_text": "仅接受30天账期"},
    ).json()
    enabled_codes = [r["code"] for r in updated_rules["rules"] if r["enabled"]]
    assert enabled_codes == ["R01", "R02"]
    assert updated_rules["custom_preferences_text"] == "仅接受30天账期"

    # 模型预设列表应包含通用本地（Ollama/LM Studio）及云端 API（DeepSeek）预设并可选中生效
    presets_resp = client.get("/api/v1/settings/ai/presets")
    assert presets_resp.status_code == 200
    presets = presets_resp.json()["presets"]
    deepseek_preset = next((p for p in presets if p["id"] == "api-deepseek"), None)
    assert deepseek_preset is not None
    assert deepseek_preset["llm_base_url"] == "https://api.deepseek.com/v1"
    assert any(p["llm_mode"] == "local" for p in presets)

    switch_res = client.put(
        "/api/v1/settings/ai",
        json={
            "llm_mode": deepseek_preset["llm_mode"],
            "llm_base_url": deepseek_preset["llm_base_url"],
            "llm_model": deepseek_preset["llm_model"],
            "llm_timeout_sec": deepseek_preset["recommended_timeout_sec"],
            "ocr_engine": "rapidocr",
        },
    )
    assert switch_res.status_code == 200
    assert client.get("/api/v1/settings/ai/presets").json()["active_preset_id"] == "api-deepseek"


def test_local_password_lock_middleware(client: TestClient):
    from app.routers import health as health_router

    health_router._LOGIN_FAILURES.clear()
    # 启用本地密码锁
    res = client.put(
        "/api/v1/settings/security",
        json={"password_enabled": True, "new_password": "finance2026"},
    )
    assert res.status_code == 200
    assert res.json()["password_enabled"] is True

    # 登出后访问受保护接口应返回 401，且安全响应头已注入
    client.post("/api/v1/auth/logout")
    blocked = client.get("/api/v1/settings/ai")
    assert blocked.status_code == 401
    assert blocked.json()["error_code"] == "AUTH_REQUIRED"
    assert blocked.headers.get("x-content-type-options") == "nosniff"
    assert blocked.headers.get("x-frame-options") == "SAMEORIGIN"

    # 健康检查放行但未认证时必须隐藏本机 data_dir 与模型名
    h = client.get("/api/v1/health").json()
    assert h["password_enabled"] is True and h["authenticated"] is False
    assert h["data_dir"] == ""
    assert h["llm_model"] == ""

    # 错误密码失败，正确密码解锁
    assert client.post("/api/v1/auth/login", json={"password": "wrong"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"password": "finance2026"}).status_code == 200
    assert client.get("/api/v1/settings/ai").status_code == 200
    h_authed = client.get("/api/v1/health").json()
    assert h_authed["authenticated"] is True and h_authed["data_dir"] != ""

    # 连续 5 次错误密码应触发 429 限流防爆破
    client.post("/api/v1/auth/logout")
    for _ in range(5):
        assert client.post("/api/v1/auth/login", json={"password": "bad"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"password": "finance2026"}).status_code == 429
    health_router._LOGIN_FAILURES.clear()


def test_parser_docx_native_pdf_and_red_stamped_image(client: TestClient):
    # 1. 生成真实 Word (.docx) 合同（含段落 + 表格）
    doc = DocxDocument()
    doc.add_paragraph("星辰科技年度采购合同")
    doc.add_paragraph("第一条 采购标的与金额：本合同含税总额为人民币 300,000.00 元。")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "期次"
    tbl.cell(0, 1).text = "金额"
    tbl.cell(1, 0).text = "第1期预付款"
    tbl.cell(1, 1).text = "90,000元"
    doc.add_paragraph("第二条 争议解决：提交甲方所在地人民法院管辖。")
    docx_buf = io.BytesIO()
    doc.save(docx_buf)

    r_docx = client.post(
        "/api/v1/parser/preview",
        files={"file": ("sample.docx", docx_buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert r_docx.status_code == 200
    d_body = r_docx.json()
    assert d_body["parser_engine"] == "python-docx"
    assert "300,000.00" in d_body["normalized_text_preview"]
    assert "90,000元" in d_body["normalized_text_preview"]
    assert len(d_body["clauses"]) >= 2

    # 2. 生成真实原生 PDF
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text(
        (72, 72),
        "Contract No: HT-2026-001\n1. Total Price: CNY 240,000.00 including VAT 6%.\n2. Payment Term: 30% upfront and 70% upon acceptance.",
        fontsize=12,
    )
    pdf_bytes = pdf.tobytes()
    pdf.close()

    r_pdf = client.post(
        "/api/v1/parser/preview",
        files={"file": ("native.pdf", pdf_bytes, "application/pdf")},
    )
    assert r_pdf.status_code == 200
    p_body = r_pdf.json()
    assert p_body["parser_engine"] == "pymupdf"
    assert "HT-2026-001" in p_body["normalized_text_preview"]

    # 3. 生成带红章的模拟扫描图片，验证红章检测 + RapidOCR 识别
    img = np.full((360, 720, 3), 255, dtype=np.uint8)
    cv2.putText(img, "CONTRACT HT-2026-888", (40, 120), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (15, 15, 15), 3)
    cv2.putText(img, "TOTAL AMOUNT: 300000", (40, 210), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (15, 15, 15), 3)
    # 叠加一个红色公章圆环（压在部分文字上，测试去红章能力）
    cv2.circle(img, (480, 195), 62, (20, 20, 220), 6)
    cv2.circle(img, (480, 195), 42, (20, 20, 220), 2)
    ok, png_buf = cv2.imencode(".png", img)
    assert ok

    r_img = client.post(
        "/api/v1/parser/preview",
        files={"file": ("stamped_scan.png", png_buf.tobytes(), "image/png")},
    )
    assert r_img.status_code == 200
    i_body = r_img.json()
    assert i_body["parser_engine"] == "rapidocr"
    assert i_body["seal_detected"] is True
    assert "300000" in i_body["normalized_text_preview"].replace(" ", "")


def test_desensitizer_and_llm_structured_retry(client: TestClient):
    # 1. 可逆脱敏单元测试
    ds = Desensitizer()
    raw = "账号 6222 0210 0198 3321 889，手机 13812345678，身份证 31011519900101123X。"
    masked = ds.mask_text(raw)
    assert "6222" not in masked and "[BANK_1]" in masked
    assert "13812345678" not in masked and "[PHONE_1]" in masked
    assert "31011519900101123X" not in masked and "[ID_1]" in masked
    restored = ds.restore_obj({"summary": masked})
    assert restored["summary"] == raw

    # 2. JSON 提取兼容推理模型 <think> 标签
    dirty = '<think>让我先思考</think>\n```json\n{"status": "ok", "reply": "通过"}\n```'
    assert extract_json_text(dirty) == '{"status": "ok", "reply": "通过"}'

    # 3. 验证 LLMGateway 校验失败自动重试
    class DummyOut(BaseModel):
        amount: int
        vendor: str

    client.put(
        "/api/v1/settings/ai",
        json={
            "llm_mode": "local",
            "llm_base_url": "http://127.0.0.1:11434/v1",
            "llm_model": "qwen2.5:14b",
            "ocr_engine": "rapidocr",
        },
    )

    mock_chat = AsyncMock(
        side_effect=[
            '{"amount": "not_an_int", "vendor": "云帆公司"}',  # 第1次故意返回错类型
            '{"amount": 300000, "vendor": "云帆公司"}',        # 第2次修复通过
        ]
    )
    with patch.object(llm_gateway, "_raw_chat", mock_chat):
        import asyncio

        out = asyncio.run(
            llm_gateway.invoke_structured(
                schema_cls=DummyOut,
                system_prompt="test",
                user_prompt="extract",
                max_retries=2,
            )
        )
        assert out.amount == 300000
        assert out.vendor == "云帆公司"
        assert mock_chat.call_count == 2


def test_backup_export_and_restore(client: TestClient, tmp_path):
    # 创建一条业务实体用于验证恢复
    client.post(
        "/api/v1/settings/our-entities",
        json={"name": "备份验证专属公司", "tax_id": "91110000TEST0001"},
    )
    # 写入一个模拟附件
    sample_file = tmp_path / "data" / "files" / "pre_seal" / "demo.txt"
    sample_file.write_text("hello contract", encoding="utf-8")

    exp = client.post("/api/v1/backup/export")
    assert exp.status_code == 200
    assert exp.headers["content-type"] == "application/zip"
    zip_bytes = exp.content

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "contract.db" in names
        assert "manifest.json" in names
        assert "files/pre_seal/demo.txt" in names

    # 删除该实体与附件，然后从备份恢复
    ents = client.get("/api/v1/settings/our-entities").json()
    target = [e for e in ents if e["name"] == "备份验证专属公司"][0]
    client.delete(f"/api/v1/settings/our-entities/{target['id']}")
    sample_file.unlink()
    assert not sample_file.exists()

    rest = client.post(
        "/api/v1/backup/restore",
        files={"file": ("backup.zip", zip_bytes, "application/zip")},
    )
    assert rest.status_code == 200
    assert rest.json()["ok"] is True
    assert rest.json()["restored_files_count"] >= 1
    assert sample_file.exists()

    ents_after = client.get("/api/v1/settings/our-entities").json()
    assert any(e["name"] == "备份验证专属公司" for e in ents_after)


def test_security_hardening_zipslip_and_excel_formula_escape(client: TestClient):
    from app.services.report_svc import _safe_excel_cell

    # 1. Excel 公式注入防御
    assert _safe_excel_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert _safe_excel_cell("+1+1") == "'+1+1"
    assert _safe_excel_cell("-2+3") == "'-2+3"
    assert _safe_excel_cell("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert _safe_excel_cell("正常合同标题") == "正常合同标题"
    assert _safe_excel_cell(1234.56) == 1234.56

    # 2. 备份恢复拒绝 ZipSlip 路径穿越
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as zf:
        zf.writestr("../evil.txt", "boom")
    res_slip = client.post(
        "/api/v1/backup/restore",
        files={"file": ("slip.zip", bad_buf.getvalue(), "application/zip")},
    )
    assert res_slip.status_code == 400
    assert "ZipSlip" in res_slip.json()["detail"]["message"]

"""后台异步任务队列（进度条/完成通知/结果直达）与单合同多文件上传（多张扫描图合并 PDF）自动化测试。"""

from __future__ import annotations

import time

import cv2
import numpy as np
import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.database import init_db
from app.main import app


def _make_scan_png(lines: list[str], with_red_seal: bool = False) -> bytes:
    img = np.full((340, 760, 3), 255, dtype=np.uint8)
    y = 85
    for line in lines:
        cv2.putText(img, line, (36, y), cv2.FONT_HERSHEY_SIMPLEX, 0.95, (15, 15, 15), 2)
        y += 75
    if with_red_seal:
        cv2.circle(img, (580, 220), 58, (20, 20, 220), 6)
        cv2.circle(img, (580, 220), 38, (20, 20, 220), 2)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _wait_task_done(client: TestClient, task_id: str, timeout_sec: float = 20.0) -> dict:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        res = client.get(f"/api/v1/tasks/{task_id}")
        assert res.status_code == 200
        body = res.json()
        if body["status"] in ("completed", "failed"):
            return body
        time.sleep(0.15)
    raise TimeoutError(f"Task {task_id} did not finish within {timeout_sec}s")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LCM_DATA_DIR", str(tmp_path / "data"))
    init_db()
    with TestClient(app) as tc:
        yield tc


def test_multifile_scan_images_merge_into_pdf_and_async_review_task(client: TestClient):
    p1 = _make_scan_png(["CONTRACT NO HT-2026-MULTI", "1. TOTAL PRICE 180000"], with_red_seal=False)
    p2 = _make_scan_png(["2. PAYMENT TERM 100% UPFRONT", "SIGNED AND SEALED PAGE 2"], with_red_seal=True)

    # 1. 多图预览接口合并识别（验证两页均被 OCR 识别且第2页红章被检出）
    prev = client.post(
        "/api/v1/parser/preview",
        files=[
            ("files", ("page1.png", p1, "image/png")),
            ("files", ("page2.png", p2, "image/png")),
        ],
    )
    assert prev.status_code == 200
    pb = prev.json()
    assert pb["page_count"] == 2
    assert pb["file_ext"] == "pdf"
    assert pb["seal_detected"] is True
    assert "180000" in pb["normalized_text_preview"].replace(" ", "")

    # 2. 盖章前审批：提交多张扫描图 + async_mode=true -> 立即返回 202
    sub = client.post(
        "/api/v1/reviews/upload?async_mode=true",
        files=[
            ("files", ("scan_01.png", p1, "image/png")),
            ("files", ("scan_02.png", p2, "image/png")),
        ],
        data={"direction_hint": "payable", "title_hint": "多图扫描采购合同"},
    )
    assert sub.status_code == 202
    task = sub.json()
    assert task["task_type"] == "review_upload"
    assert task["result_nav"] == "review"

    # 等待后台任务完成并校验 100% 进度、未读状态及结果直达字段
    done = _wait_task_done(client, task["id"])
    assert done["status"] == "completed", done
    assert done["progress"] == 100
    assert done["is_read"] is False
    cid = int(done["result_data"]["contract_id"])
    assert cid > 0

    # 任务列表可见、确认已读、可跳转查看完整审批详情
    all_tasks = client.get("/api/v1/tasks").json()
    assert any(t["id"] == task["id"] and t["status"] == "completed" for t in all_tasks)
    acked = client.post(f"/api/v1/tasks/{task['id']}/ack").json()
    assert acked["is_read"] is True

    detail = client.get(f"/api/v1/reviews/{cid}").json()
    assert detail["title"] == "多图扫描采购合同"
    assert detail["versions"][0]["page_count"] == 2

    # 3. 合同归档多图上传 + async_mode=true -> 自动合并为多页 PDF 原件并支持下载
    arc_sub = client.post(
        "/api/v1/archive/inspect?async_mode=true",
        files=[
            ("files", ("stamp_1.png", p1, "image/png")),
            ("files", ("stamp_2.png", p2, "image/png")),
        ],
    )
    assert arc_sub.status_code == 202
    arc_done = _wait_task_done(client, arc_sub.json()["id"])
    assert arc_done["status"] == "completed", arc_done
    assert arc_done["result_data"]["page_count"] == 2
    assert arc_done["result_data"]["seal_detected"] is True
    assert arc_done["result_data"]["ocr_char_count"] > 0
    assert "180000" in arc_done["result_data"]["ocr_text_preview"].replace(" ", "")
    # 盖章前合同 cid 仍处于 reviewing 未点确认通过审批，应自动提示为 unapproved_candidates
    unapproved = arc_done["result_data"]["unapproved_candidates"]
    assert any(c["contract_id"] == cid for c in unapproved)
    staging_id = arc_done["result_data"]["staging_id"]

    # GET /api/v1/archive/staging/{staging_id} 应能实时恢复详情与 OCR 预览
    st_live = client.get(f"/api/v1/archive/staging/{staging_id}")
    assert st_live.status_code == 200
    st_body = st_live.json()
    assert st_body["ocr_char_count"] > 0
    assert any(c["contract_id"] == cid for c in st_body["unapproved_candidates"])

    # 支持直接指定该待审合同执行防篡改比对，再切回无前置审批直归档
    rematched = client.post(
        f"/api/v1/archive/staging/{staging_id}/rematch",
        json={"pre_seal_contract_id": cid},
    )
    assert rematched.status_code == 200
    assert rematched.json()["matched_contract_id"] == cid
    assert rematched.json()["diff_report"] is not None

    reset_match = client.post(
        f"/api/v1/archive/staging/{staging_id}/rematch",
        json={"pre_seal_contract_id": None},
    )
    assert reset_match.status_code == 200
    assert reset_match.json()["matched_contract_id"] is None

    # 异步要素抽取
    ext_sub = client.post(f"/api/v1/archive/staging/{staging_id}/extract?async_mode=true", json={})
    assert ext_sub.status_code == 202
    ext_done = _wait_task_done(client, ext_sub.json()["id"])
    assert ext_done["status"] == "completed", ext_done

    # 提交归档并验证下载的原件是 2 页合并 PDF！
    form = ext_done["result_data"]
    committed = client.post(
        f"/api/v1/archive/staging/{staging_id}/commit",
        json={
            "contract_no": "HT-2026-MULTI",
            "title": "多图合并归档合同",
            "our_entity_id": form["our_entity_id"],
            "contract_category": "main",
            "direction": "payable",
            "is_multiparty": False,
            "pricing_mode": "fixed_amount",
            "original_amount_cents": 18_000_000,
            "subject_matter": "测试标的",
            "parties": form["parties"],
            "schedules": [],
        },
    )
    assert committed.status_code == 201
    c_body = committed.json()
    dl = client.get(f"/api/v1/contracts/{c_body['id']}/versions/{c_body['archived_version_id']}/file")
    assert dl.status_code == 200
    merged_pdf = pymupdf.open(stream=dl.content, filetype="pdf")
    try:
        assert len(merged_pdf) == 2
    finally:
        merged_pdf.close()

    # 4. 付款单多图后台扫描
    pay_sub = client.post(
        "/api/v1/payments/scan?async_mode=true",
        files=[
            ("files", ("pay_1.png", p1, "image/png")),
            ("files", ("pay_2.png", p2, "image/png")),
        ],
    )
    assert pay_sub.status_code == 202
    pay_done = _wait_task_done(client, pay_sub.json()["id"])
    assert pay_done["status"] == "completed", pay_done
    assert pay_done["result_nav"] == "finance"


def test_table_layout_diff_denoising_and_skip_ai_fast_extract(client: TestClient):
    from app.services.diff_engine import compute_clause_diff

    old_table_clause = [
        {
            "clause_id": "c1",
            "ref": "1.产品清单",
            "text": (
                "1.产品清单\n"
                "产品平台 | 产品模块 | 许可数 | 价格\n"
                "财务会计 | 总账 | 10 | 235,000.00\n"
                "财务会计 | 现金管理 | 10 | 235,000.00\n"
                "财务会计 | 应收管理 | 10 | 235,000.00"
            ),
        }
    ]
    # 情况 A：扫描件 OCR 把表格拆成多行且顺序微调，但内容和金额完全一致 -> 零误报
    ocr_same = [
        {
            "clause_id": "c1",
            "ref": "1.产品清单",
            "text": (
                "1.产品清单\n"
                "产品平台\n产品模块\n许可数\n价格\n"
                "财务会计\n总账\n现金管理\n应收管理\n10\n235,000.00"
            ),
        }
    ]
    res_same = compute_clause_diff(old_table_clause, ocr_same)
    assert res_same["changed_clause_count"] == 0

    # 情况 B：价格确实从 235,000.00 改为 194,925.00 -> 必须精准检出且不重复打印合并单元格噪点
    ocr_tampered = [
        {
            "clause_id": "c1",
            "ref": "1.产品清单",
            "text": (
                "1.产品清单\n"
                "产品平台\n产品模块\n许可数\n价格\n"
                "财务会计\n总账\n现金管理\n应收管理\n10\n194,925.00"
            ),
        }
    ]
    res_tampered = compute_clause_diff(old_table_clause, ocr_tampered)
    assert res_tampered["changed_clause_count"] == 1
    item = res_tampered["items"][0]
    assert item["status"] == "modified"
    assert item["old_text"].count("财务会计") == 1
    assert "235,000.00" in item["old_text"] and "194,925.00" in item["new_text"]

    # 情况 C：免等 AI 本地规则秒开表单接口（skip_ai=True）
    p1 = _make_scan_png(["CONTRACT NO HT-2026-FAST", "TOTAL PRICE 194925"], with_red_seal=True)
    insp = client.post(
        "/api/v1/archive/inspect",
        files=[("files", ("fast.png", p1, "image/png"))],
    )
    assert insp.status_code == 200
    insp_body = insp.json()
    assert insp_body["prefetch_status"] in ("running", "ready")
    sid = insp_body["staging_id"]

    fast_ext = client.post(
        f"/api/v1/archive/staging/{sid}/extract",
        json={"skip_ai": True},
    )
    assert fast_ext.status_code == 200
    fb = fast_ext.json()
    assert fb["staging_id"] == sid
    assert fb["llm_used"] is False
    assert "本地规则" in fb["llm_notice"]

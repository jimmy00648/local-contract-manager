"""统一文档解析与分级 OCR 引擎：支持单文件与多文件（如多张扫描图片/多份 PDF 自动合并）、去红章 OCR、非阻塞线程执行与实时进度回调。"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import re
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf
from docx import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from openai import AsyncOpenAI

from app.database import DEFAULT_OCR_CONFIG, db_session, get_setting
from app.services.security import decrypt_secret

SUPPORTED_EXTENSIONS = {"docx", "pdf", "png", "jpg", "jpeg", "webp", "bmp"}
IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "bmp"}
_RAPID_OCR_INSTANCE: Any = None

ProgressCallback = Callable[[int, str], None]


@dataclass
class ParsedDocument:
    filename: str
    file_ext: str
    file_size_bytes: int
    file_sha256: str
    parser_engine: str
    page_count: int
    seal_detected: bool | None
    raw_text: str
    normalized_text: str
    clauses: list[dict[str, str]]
    text_simhash: str


def _get_rapidocr() -> Any:
    global _RAPID_OCR_INSTANCE
    if _RAPID_OCR_INSTANCE is None:
        from rapidocr_onnxruntime import RapidOCR

        _RAPID_OCR_INSTANCE = RapidOCR()
    return _RAPID_OCR_INSTANCE


def detect_red_seal(bgr_img: np.ndarray) -> bool:
    """通过 OpenCV HSV 色彩空间检测合同页面上是否存在红色公章。"""
    if bgr_img is None or bgr_img.size == 0:
        return False
    hsv = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2HSV)
    lower_red1 = np.array([0, 70, 70], dtype=np.uint8)
    upper_red1 = np.array([10, 255, 255], dtype=np.uint8)
    lower_red2 = np.array([170, 70, 70], dtype=np.uint8)
    upper_red2 = np.array([180, 255, 255], dtype=np.uint8)
    mask = cv2.bitwise_or(
        cv2.inRange(hsv, lower_red1, upper_red1),
        cv2.inRange(hsv, lower_red2, upper_red2),
    )
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    h, w = bgr_img.shape[:2]
    min_area = max(120, int(h * w * 0.0005))
    for i in range(1, num_labels):
        area = int(stats[i, cv2.CC_STAT_AREA])
        bw = int(stats[i, cv2.CC_STAT_WIDTH])
        bh = int(stats[i, cv2.CC_STAT_HEIGHT])
        if area >= min_area and bw >= 20 and bh >= 20:
            aspect = bw / max(bh, 1)
            if 0.35 <= aspect <= 2.8:
                return True
    return False


def suppress_red_stamp(bgr_img: np.ndarray) -> np.ndarray:
    """利用红色通道抑制红色公章，使被红章压盖的黑色正文清晰还原供 OCR 识别。"""
    if bgr_img is None or bgr_img.size == 0:
        return bgr_img
    _, _, r_channel = cv2.split(bgr_img)
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
    enhanced = clahe.apply(r_channel)
    return cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)


def normalize_text(raw: str) -> str:
    """清洗页眉页脚页码与多余空白，统一换行。"""
    text = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\u3000", " ")
    lines: list[str] = []
    page_num_pat = re.compile(
        r"^\s*(?:第\s*\d+\s*页(?:\s*[/／]?\s*共\s*\d+\s*页)?|[-—–]\s*\d+\s*[-—–]|\d+\s*/\s*\d+)\s*$"
    )
    for line in text.split("\n"):
        stripped = re.sub(r"[ \t]+", " ", line).strip()
        if not stripped:
            continue
        if page_num_pat.match(stripped):
            continue
        lines.append(stripped)
    return "\n".join(lines)


_CLAUSE_HEADING_PAT = re.compile(
    r"^(第[一二三四五六七八九十百零0-9]+[条章节款][\s：:、.．]*[^\n]{0,40}|"
    r"[一二三四五六七八九十]+、[^\n]{1,40}|"
    r"\d{1,2}\.\s*[^\d\n][^\n]{1,40})"
)


def segment_clauses(normalized_text: str) -> list[dict[str, str]]:
    """按中文合同条/章/编号切分为有序条款切片，供前端高亮与精准 Diff 使用。"""
    if not normalized_text.strip():
        return []

    clauses: list[dict[str, str]] = []
    current_ref = "首部与签约主体"
    current_lines: list[str] = []

    for line in normalized_text.split("\n"):
        m = _CLAUSE_HEADING_PAT.match(line)
        if m:
            if current_lines:
                clauses.append(
                    {
                        "clause_id": f"c{len(clauses) + 1}",
                        "ref": current_ref,
                        "text": "\n".join(current_lines).strip(),
                    }
                )
            heading = m.group(1).strip()
            current_ref = heading[:36]
            current_lines = [line]
        else:
            current_lines.append(line)

    if current_lines:
        clauses.append(
            {
                "clause_id": f"c{len(clauses) + 1}",
                "ref": current_ref,
                "text": "\n".join(current_lines).strip(),
            }
        )

    return clauses


def compute_simhash(text: str) -> str:
    """计算确定性 64 位十六进制 SimHash（基于 3-gram），用于盖章前终稿快速召回。"""
    compact = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text.lower())
    if not compact:
        return "0" * 16
    shingles = [compact[i : i + 3] for i in range(max(1, len(compact) - 2))]
    weights = [0] * 64
    for s in shingles:
        digest = hashlib.md5(s.encode("utf-8")).digest()
        val = int.from_bytes(digest[:8], "big")
        for bit in range(64):
            if (val >> bit) & 1:
                weights[bit] += 1
            else:
                weights[bit] -= 1
    fp = 0
    for bit in range(64):
        if weights[bit] > 0:
            fp |= 1 << bit
    return f"{fp:016x}"


def _parse_docx_bytes(content: bytes) -> tuple[str, int]:
    doc = DocxDocument(io.BytesIO(content))
    parts: list[str] = []
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            txt = para.text.strip()
            if txt:
                parts.append(txt)
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            seen_tc_ids: set[int] = set()
            for row in tbl.rows:
                cells: list[str] = []
                for c in row.cells:
                    tc_id = id(c._tc)
                    if tc_id in seen_tc_ids:
                        continue
                    seen_tc_ids.add(tc_id)
                    val = re.sub(r"\s+", " ", c.text.strip())
                    if val:
                        cells.append(val)
                if cells:
                    parts.append(" | ".join(cells))
    return "\n".join(parts), 1


async def _ocr_image_vlm(bgr_img: np.ndarray, ocr_cfg: dict[str, Any]) -> str:
    base_url = (ocr_cfg.get("vlm_base_url") or "").strip()
    model = (ocr_cfg.get("vlm_model") or "").strip()
    api_key = decrypt_secret(ocr_cfg.get("vlm_api_key_enc", "")) or "ollama"
    if not base_url or not model:
        raise ValueError("已选择视觉大模型 OCR，但尚未配置 VLM Base URL 或模型名称")

    ok, enc = cv2.imencode(".jpg", bgr_img, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    if not ok:
        raise ValueError("图像编码失败")
    b64 = base64.b64encode(enc.tobytes()).decode("ascii")
    client = AsyncOpenAI(base_url=base_url.rstrip("/"), api_key=api_key, timeout=120.0)
    resp = await client.chat.completions.create(
        model=model,
        temperature=0.0,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "请逐字精确识别这张中国商事合同/单据图片中的全部文字与表格内容，按原始阅读顺序输出纯文本或 Markdown 表格，不要遗漏数字、金额和日期，不要添加任何解释。",
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    },
                ],
            }
        ],
    )
    return (resp.choices[0].message.content or "").strip()


def _ocr_image_rapidocr(bgr_img: np.ndarray) -> str:
    engine = _get_rapidocr()
    result, _ = engine(bgr_img)
    if not result:
        return ""
    sorted_items = sorted(result, key=lambda item: (item[0][0][1], item[0][0][0]))
    return "\n".join(str(item[1]).strip() for item in sorted_items if item[1])


def _ocr_single_image_sync(
    img: np.ndarray,
    engine_name: str,
    do_remove_red: bool,
    do_detect_seal: bool,
) -> tuple[str, str, bool]:
    seal = detect_red_seal(img) if do_detect_seal else False
    proc_img = suppress_red_stamp(img) if do_remove_red else img
    if engine_name == "paddleocr":
        try:
            from paddleocr import PaddleOCR  # type: ignore

            p_ocr = PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
            res = p_ocr.ocr(proc_img, cls=True)
            lines = [line[1][0] for page in (res or []) for line in (page or [])]
            return "\n".join(lines), "paddleocr", seal
        except ImportError:
            return _ocr_image_rapidocr(proc_img), "rapidocr (paddleocr fallback)", seal
    return _ocr_image_rapidocr(proc_img), "rapidocr", seal


async def _ocr_images(
    images: list[np.ndarray],
    ocr_cfg: dict[str, Any],
    *,
    progress_cb: ProgressCallback | None = None,
    progress_start: int = 10,
    progress_end: int = 55,
    label_prefix: str = "",
) -> tuple[str, str, bool]:
    engine_name = ocr_cfg.get("engine", "rapidocr")
    do_remove_red = bool(ocr_cfg.get("remove_red_stamp", True))
    do_detect_seal = bool(ocr_cfg.get("detect_seal", True))

    seal_found = False
    page_texts: list[str] = []
    actual_engine = engine_name
    total = max(len(images), 1)

    for idx, img in enumerate(images, 1):
        if progress_cb:
            pct = progress_start + int((progress_end - progress_start) * ((idx - 1) / total))
            progress_cb(pct, f"{label_prefix}正在 OCR 识别第 {idx}/{total} 页（去红章）...")

        if engine_name == "vlm":
            if do_detect_seal and await asyncio.to_thread(detect_red_seal, img):
                seal_found = True
            txt = await _ocr_image_vlm(img, ocr_cfg)
            actual_engine = "vlm"
        else:
            txt, used_eng, page_seal = await asyncio.to_thread(
                _ocr_single_image_sync, img, engine_name, do_remove_red, do_detect_seal
            )
            actual_engine = used_eng
            if page_seal:
                seal_found = True

        if txt:
            page_texts.append(txt)

    return "\n\n".join(page_texts), actual_engine, seal_found


def bundle_uploaded_files(files: list[tuple[bytes, str]]) -> tuple[bytes, str]:
    """
    将同一合同上传的多个文件规范化为一份可归档原件：
    - 单文件：原样返回；
    - 多张图片或 PDF+图片：按上传顺序无损合成为单份多页 PDF（方便后续一键预览和下载）；
    - 包含 .docx 的混合多文件：打包为 .zip 完整保留所有原件。
    """
    if len(files) == 1:
        return files[0]

    exts = [Path(name).suffix.lower().lstrip(".") for _, name in files]
    first_stem = Path(files[0][1]).stem[:40] or "contract"

    if all(ext in (IMAGE_EXTENSIONS | {"pdf"}) for ext in exts):
        merged = pymupdf.open()
        try:
            for content, name in files:
                ext = Path(name).suffix.lower().lstrip(".")
                if ext == "pdf":
                    src = pymupdf.open(stream=content, filetype="pdf")
                    try:
                        merged.insert_pdf(src)
                    finally:
                        src.close()
                else:
                    img_doc = pymupdf.open(stream=content, filetype=ext)
                    try:
                        pdf_bytes = img_doc.convert_to_pdf()
                    finally:
                        img_doc.close()
                    src = pymupdf.open(stream=pdf_bytes, filetype="pdf")
                    try:
                        merged.insert_pdf(src)
                    finally:
                        src.close()
            merged_bytes = merged.tobytes(garbage=3, deflate=True)
        finally:
            merged.close()
        return merged_bytes, f"{first_stem}_合并{len(files)}件.pdf"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (content, name) in enumerate(files, 1):
            safe = Path(name).name
            zf.writestr(f"{idx:02d}_{safe}", content)
    return buf.getvalue(), f"{first_stem}_合集{len(files)}件.zip"


class DocumentParser:
    """统一文档解析入口：支持单文件与多文件序列解析，自动路由 Word / 原生 PDF / 扫描件 OCR。"""

    async def parse_bytes(
        self,
        content: bytes,
        filename: str,
        *,
        progress_cb: ProgressCallback | None = None,
        progress_start: int = 10,
        progress_end: int = 55,
        label_prefix: str = "",
    ) -> ParsedDocument:
        ext = Path(filename).suffix.lower().lstrip(".")
        if ext not in SUPPORTED_EXTENSIONS:
            raise ValueError(
                f"不支持的文件格式 .{ext}，当前支持：{', '.join(sorted(SUPPORTED_EXTENSIONS))}"
            )

        sha256 = hashlib.sha256(content).hexdigest()
        size = len(content)

        with db_session() as conn:
            ocr_cfg = get_setting(conn, "ocr_config", DEFAULT_OCR_CONFIG)

        seal_detected: bool | None = None

        if ext == "docx":
            if progress_cb:
                progress_cb(progress_start, f"{label_prefix}正在提取 Word 文档段落与表格...")
            raw_text, page_count = await asyncio.to_thread(_parse_docx_bytes, content)
            parser_engine = "python-docx"
        elif ext == "pdf":
            def _inspect_pdf() -> tuple[int, bool, str, list[np.ndarray]]:
                pdf = pymupdf.open(stream=content, filetype="pdf")
                try:
                    pc = len(pdf)
                    native_pages = [page.get_text("text") or "" for page in pdf]
                    non_ws = sum(len(re.sub(r"\s+", "", p)) for p in native_pages)
                    if non_ws / max(pc, 1) >= 40:
                        return pc, True, "\n\n".join(native_pages), []
                    imgs: list[np.ndarray] = []
                    for page in pdf:
                        pix = page.get_pixmap(dpi=200)
                        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
                            pix.height, pix.width, pix.n
                        )
                        if pix.n == 4:
                            bgr = cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR)
                        elif pix.n == 3:
                            bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
                        else:
                            bgr = cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
                        imgs.append(bgr)
                    return pc, False, "", imgs
                finally:
                    pdf.close()

            if progress_cb:
                progress_cb(progress_start, f"{label_prefix}正在解析 PDF 页面...")
            page_count, is_native, native_txt, scanned_imgs = await asyncio.to_thread(_inspect_pdf)
            if is_native:
                raw_text = native_txt
                parser_engine = "pymupdf"
            else:
                raw_text, parser_engine, seal_detected = await _ocr_images(
                    scanned_imgs,
                    ocr_cfg,
                    progress_cb=progress_cb,
                    progress_start=progress_start,
                    progress_end=progress_end,
                    label_prefix=label_prefix,
                )
        else:
            def _decode_img() -> np.ndarray:
                np_buf = np.frombuffer(content, dtype=np.uint8)
                img = cv2.imdecode(np_buf, cv2.IMREAD_COLOR)
                if img is None:
                    raise ValueError(f"图片文件 {filename} 无法解码，请确认文件未损坏")
                return img

            img = await asyncio.to_thread(_decode_img)
            page_count = 1
            raw_text, parser_engine, seal_detected = await _ocr_images(
                [img],
                ocr_cfg,
                progress_cb=progress_cb,
                progress_start=progress_start,
                progress_end=progress_end,
                label_prefix=label_prefix,
            )

        norm_text = normalize_text(raw_text)
        clauses = segment_clauses(norm_text)
        simhash = compute_simhash(norm_text)

        return ParsedDocument(
            filename=filename,
            file_ext=ext,
            file_size_bytes=size,
            file_sha256=sha256,
            parser_engine=parser_engine,
            page_count=page_count,
            seal_detected=seal_detected,
            raw_text=raw_text,
            normalized_text=norm_text,
            clauses=clauses,
            text_simhash=simhash,
        )

    async def parse_files(
        self,
        files: list[tuple[bytes, str]],
        *,
        progress_cb: ProgressCallback | None = None,
        progress_start: int = 8,
        progress_end: int = 58,
    ) -> tuple[ParsedDocument, bytes, str]:
        """
        解析属于同一合同的 1 个或多个文件（例如 5 张连续扫描件图片），
        返回 (合并后的 ParsedDocument, 合并打包后的原件字节, 合并后的文件名)。
        """
        if not files:
            raise ValueError("请至少上传 1 个文件")

        if len(files) == 1:
            content, filename = files[0]
            parsed = await self.parse_bytes(
                content,
                filename,
                progress_cb=progress_cb,
                progress_start=progress_start,
                progress_end=progress_end,
            )
            return parsed, content, filename

        # 先顺序解析每个文件并汇报细粒度进度
        total_files = len(files)
        span = max(1, progress_end - progress_start)
        raw_parts: list[str] = []
        engines: list[str] = []
        total_pages = 0
        any_seal: bool | None = None

        for idx, (content, filename) in enumerate(files, 1):
            sub_start = progress_start + int(span * ((idx - 1) / total_files))
            sub_end = progress_start + int(span * (idx / total_files))
            part = await self.parse_bytes(
                content,
                filename,
                progress_cb=progress_cb,
                progress_start=sub_start,
                progress_end=sub_end,
                label_prefix=f"[文件 {idx}/{total_files}] ",
            )
            if part.raw_text.strip():
                raw_parts.append(part.raw_text)
            if part.parser_engine not in engines:
                engines.append(part.parser_engine)
            total_pages += part.page_count
            if part.seal_detected is True:
                any_seal = True
            elif part.seal_detected is False and any_seal is None:
                any_seal = False

        if progress_cb:
            progress_cb(progress_end, f"正在合并 {total_files} 份扫描原件并切分合同条款...")

        bundled_bytes, bundled_name = await asyncio.to_thread(bundle_uploaded_files, files)
        bundled_ext = Path(bundled_name).suffix.lower().lstrip(".")
        combined_raw = "\n\n".join(raw_parts)
        norm_text = normalize_text(combined_raw)
        clauses = segment_clauses(norm_text)
        simhash = compute_simhash(norm_text)

        merged_doc = ParsedDocument(
            filename=bundled_name,
            file_ext=bundled_ext,
            file_size_bytes=len(bundled_bytes),
            file_sha256=hashlib.sha256(bundled_bytes).hexdigest(),
            parser_engine="+".join(engines) if engines else "rapidocr",
            page_count=total_pages,
            seal_detected=any_seal,
            raw_text=combined_raw,
            normalized_text=norm_text,
            clauses=clauses,
            text_simhash=simhash,
        )
        return merged_doc, bundled_bytes, bundled_name


document_parser = DocumentParser()

"""文档提取（PDF/DOCX/PPTX/XLSX）与图片压缩读取，内置省额度分页保护。"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image as PILImage

from .sandbox import Sandbox


def extract_document(
    sandbox: Sandbox,
    rel_path: str,
    start_page: int = 1,
    end_page: int | None = None,
    sheet_name: str | None = None,
    max_chars: int = 16000,
) -> dict[str, Any]:
    target = sandbox.resolve(rel_path)
    if not target.is_file():
        raise IsADirectoryError(f"不是文件: {rel_path}")
    sandbox.check_file_size(target)
    ext = target.suffix.lower()

    if ext == ".pdf":
        return _extract_pdf(target, sandbox.rel(target), start_page, end_page, max_chars)
    if ext == ".docx":
        return _extract_docx(target, sandbox.rel(target), max_chars)
    if ext == ".pptx":
        return _extract_pptx(target, sandbox.rel(target), start_page, end_page, max_chars)
    if ext in {".xlsx", ".xlsm"}:
        return _extract_xlsx(target, sandbox.rel(target), sheet_name, max_chars)
    raise ValueError(f"不支持的文档格式: {ext}（支持 .pdf / .docx / .pptx / .xlsx）")


def _extract_pdf(path: Path, rel: str, start_page: int, end_page: int | None, max_chars: int) -> dict[str, Any]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    total = len(reader.pages)
    start = max(1, int(start_page))
    # 默认单次最多提取 10 页，防止超大 PDF 瞬间烧完上下文额度
    default_end = min(total, start + 9)
    end = min(total, max(start, int(end_page))) if end_page is not None else default_end

    chunks: list[str] = []
    chars = 0
    actual_end = start - 1
    truncated = False
    for pno in range(start, end + 1):
        txt = (reader.pages[pno - 1].extract_text() or "").strip()
        block = f"--- 第 {pno}/{total} 页 ---\n{txt}\n"
        if chars + len(block) > max_chars and chunks:
            truncated = True
            break
        chunks.append(block)
        chars += len(block)
        actual_end = pno

    return {
        "path": rel,
        "format": "pdf",
        "total_pages": total,
        "start_page": start,
        "end_page": actual_end,
        "truncated": truncated or actual_end < total,
        "content": "\n".join(chunks),
        "hint": (
            f"已提取第 {start}-{actual_end} 页（共 {total} 页），如需继续请传 start_page={actual_end + 1}。"
            if actual_end < total
            else f"已提取至最后一页（共 {total} 页）。"
        ),
    }


def _extract_docx(path: Path, rel: str, max_chars: int) -> dict[str, Any]:
    from docx import Document

    doc = Document(str(path))
    parts: list[str] = []
    for p in doc.paragraphs:
        if p.text.strip():
            parts.append(p.text.strip())
    for t_idx, table in enumerate(doc.tables, start=1):
        rows = []
        for row in table.rows:
            rows.append(" | ".join(cell.text.strip().replace("\n", " ") for cell in row.cells))
        if rows:
            parts.append(f"\n[表格 {t_idx}]\n" + "\n".join(rows))
    full = "\n".join(parts)
    truncated = len(full) > max_chars
    return {
        "path": rel,
        "format": "docx",
        "paragraphs": len(doc.paragraphs),
        "tables": len(doc.tables),
        "truncated": truncated,
        "content": full[:max_chars],
    }


def _extract_pptx(path: Path, rel: str, start_slide: int, end_slide: int | None, max_chars: int) -> dict[str, Any]:
    from pptx import Presentation

    prs = Presentation(str(path))
    total = len(prs.slides)
    start = max(1, int(start_slide))
    end = min(total, max(start, int(end_slide))) if end_slide is not None else min(total, start + 14)

    chunks: list[str] = []
    chars = 0
    actual_end = start - 1
    truncated = False
    for idx in range(start, end + 1):
        slide = prs.slides[idx - 1]
        texts = []
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                texts.append(shape.text.strip())
        block = f"--- 第 {idx}/{total} 张幻灯片 ---\n" + "\n".join(texts) + "\n"
        if chars + len(block) > max_chars and chunks:
            truncated = True
            break
        chunks.append(block)
        chars += len(block)
        actual_end = idx

    return {
        "path": rel,
        "format": "pptx",
        "total_slides": total,
        "start_slide": start,
        "end_slide": actual_end,
        "truncated": truncated or actual_end < total,
        "content": "\n".join(chunks),
    }


def _extract_xlsx(path: Path, rel: str, sheet_name: str | None, max_chars: int) -> dict[str, Any]:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    sheets = wb.sheetnames
    target_sheet = sheet_name if sheet_name in sheets else sheets[0]
    ws = wb[target_sheet]

    lines: list[str] = []
    chars = 0
    truncated = False
    row_count = 0
    for row in ws.iter_rows(values_only=True):
        row_count += 1
        line = "\t".join("" if v is None else str(v) for v in row)
        if chars + len(line) + 1 > max_chars and lines:
            truncated = True
            break
        lines.append(line)
        chars += len(line) + 1
    wb.close()

    return {
        "path": rel,
        "format": "xlsx",
        "sheets": sheets,
        "active_sheet": target_sheet,
        "rows_returned": len(lines),
        "truncated": truncated,
        "content": "\n".join(lines),
    }


def read_image_compressed(
    sandbox: Sandbox,
    rel_path: str,
    max_edge: int = 1280,
    max_bytes: int = 1024 * 1024,
) -> tuple[bytes, str, dict[str, Any]]:
    """读取图片并自动缩放压缩，节省 Gemini 多模态额度。"""
    target = sandbox.resolve(rel_path)
    if not target.is_file():
        raise IsADirectoryError(f"不是文件: {rel_path}")
    sandbox.check_file_size(target)

    with PILImage.open(target) as img:
        orig_w, orig_h = img.size
        img_copy = img.copy()
        img_copy.thumbnail((max_edge, max_edge))
        new_w, new_h = img_copy.size

        # 优先输出 JPEG（体积小省额度），带透明通道则用 PNG
        has_alpha = img_copy.mode in ("RGBA", "LA") or (img_copy.mode == "P" and "transparency" in img_copy.info)
        buf = io.BytesIO()
        if has_alpha:
            img_copy.save(buf, format="PNG", optimize=True)
            fmt = "png"
        else:
            rgb = img_copy.convert("RGB")
            quality = 85
            while quality >= 40:
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=quality, optimize=True)
                if buf.tell() <= max_bytes:
                    break
                quality -= 15
            fmt = "jpeg"
        data = buf.getvalue()

    meta = {
        "path": sandbox.rel(target),
        "original_size": [orig_w, orig_h],
        "returned_size": [new_w, new_h],
        "format": fmt,
        "bytes": len(data),
    }
    return data, fmt, meta

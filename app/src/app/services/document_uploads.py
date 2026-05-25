from __future__ import annotations

import io
import re
import uuid
from pathlib import PurePath

from src.app.core.config import settings
from src.app.services.minio_service import MinioService


TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".csv",
    ".tsv",
    ".json",
    ".xml",
    ".html",
    ".htm",
    ".log",
    ".rtf",
    ".yaml",
    ".yml",
}


def safe_filename(filename: str) -> str:
    raw_name = PurePath(filename or "document.txt").name
    cleaned = re.sub(r"[^0-9A-Za-zА-Яа-яЁё._ -]+", "_", raw_name).strip(" .")
    return cleaned or "document.txt"


def storage_url_for(bucket: str, object_key: str) -> str:
    return f"s3://{bucket}/{object_key}"


def extract_text_from_upload(filename: str, content_type: str | None, data: bytes) -> str:
    suffix = PurePath(filename).suffix.lower()
    mime = (content_type or "").lower()

    if suffix == ".pdf" or mime == "application/pdf":
        return _extract_pdf_text(data)

    if suffix == ".docx" or mime.endswith("wordprocessingml.document"):
        return _extract_docx_text(data)

    if suffix in TEXT_EXTENSIONS or mime.startswith("text/") or "json" in mime or "xml" in mime:
        return _decode_text(data)

    return _decode_text(data)


def upload_document_bytes(
    *,
    data: bytes,
    filename: str,
    content_type: str | None,
    user_id: str,
) -> dict:
    if not data:
        raise ValueError("Файл пустой")
    if len(data) > settings.upload_max_bytes:
        raise ValueError("Файл слишком большой")

    safe_name = safe_filename(filename)
    extracted_text = extract_text_from_upload(safe_name, content_type, data).strip()
    if not extracted_text:
        raise ValueError("Не удалось извлечь текст из файла")

    object_key = f"user-documents/{user_id}/{uuid.uuid4().hex}-{safe_name}"
    checksum = MinioService().upload_bytes(
        data=data,
        object_key=object_key,
        content_type=content_type or "application/octet-stream",
    )
    return {
        "filename": safe_name,
        "content_type": content_type,
        "size_bytes": len(data),
        "object_key": object_key,
        "storage_url": storage_url_for(settings.minio_bucket, object_key),
        "checksum": checksum,
        "extracted_text": extracted_text,
    }


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1251", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def _extract_pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("Для чтения PDF установите зависимость pypdf") from exc

    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _extract_docx_text(data: bytes) -> str:
    try:
        from docx import Document
    except ImportError as exc:
        raise ValueError("Для чтения DOCX установите зависимость python-docx") from exc

    document = Document(io.BytesIO(data))
    return "\n".join(paragraph.text for paragraph in document.paragraphs if paragraph.text)

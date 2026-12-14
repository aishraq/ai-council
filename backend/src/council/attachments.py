"""Classify uploaded files and extract what the models will see.

Text files and PDFs become text that goes into the shared transcript. Images are
kept as files and handed to each CLI directly (Codex `-i`, Claude image blocks).
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # Claude's per-image limit
MAX_TEXT_CHARS = 100_000  # per file; attachments are resent with every later turn

IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".xml",
    ".html", ".htm", ".css", ".log", ".ini", ".cfg", ".rst", ".tex", ".sql",
    ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".kt", ".go", ".rs", ".rb", ".php", ".c", ".h",
    ".cpp", ".hpp", ".cs", ".swift", ".sh", ".zsh", ".r", ".m", ".scala", ".lua",
}

ACCEPT = ",".join(sorted(set(IMAGE_TYPES) | TEXT_EXTENSIONS | {".pdf"}))


class UnsupportedAttachment(Exception):
    """The file cannot be used: wrong type, too large, or nothing readable in it."""


@dataclass
class Extracted:
    kind: str  # "text" or "image"
    mime: str
    text: Optional[str] = None
    truncated: bool = False


def _truncate(text: str) -> tuple[str, bool]:
    text = text.replace("\r\n", "\n").replace("\x00", "")
    if len(text) <= MAX_TEXT_CHARS:
        return text, False
    return text[:MAX_TEXT_CHARS], True


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise UnsupportedAttachment("This PDF is password-protected")
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
    except PdfReadError as exc:
        raise UnsupportedAttachment(f"Could not read this PDF ({exc})")
    text = "\n\n".join(f"[Page {i}]\n{t}" for i, t in enumerate(pages, 1) if t)
    if not text.strip():
        raise UnsupportedAttachment(
            "This PDF has no extractable text (it may be scanned). Try a screenshot of the pages instead."
        )
    return text


def extract(name: str, data: bytes, content_type: Optional[str]) -> Extracted:
    if len(data) > MAX_UPLOAD_BYTES:
        raise UnsupportedAttachment(f"Files must be under {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    if not data:
        raise UnsupportedAttachment("The file is empty")

    ext = Path(name).suffix.lower()
    if ext in IMAGE_TYPES:
        if len(data) > MAX_IMAGE_BYTES:
            raise UnsupportedAttachment(f"Images must be under {MAX_IMAGE_BYTES // (1024 * 1024)} MB")
        return Extracted(kind="image", mime=IMAGE_TYPES[ext])

    if ext == ".pdf" or content_type == "application/pdf":
        text, truncated = _truncate(_pdf_text(data))
        return Extracted(kind="text", mime="application/pdf", text=text, truncated=truncated)

    if ext in TEXT_EXTENSIONS or (content_type or "").startswith("text/"):
        try:
            decoded = data.decode("utf-8")
        except UnicodeDecodeError:
            decoded = data.decode("latin-1")
        text, truncated = _truncate(decoded)
        return Extracted(kind="text", mime=content_type or "text/plain", text=text, truncated=truncated)

    raise UnsupportedAttachment(
        f"'{ext or name}' files aren't supported yet. Use text, code, CSV, JSON, Markdown, PDF or an image."
    )

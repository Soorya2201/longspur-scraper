"""Load the master resume/CV from resume/ (PDF, DOCX, Markdown, TeX or plain text)."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional, Tuple

log = logging.getLogger(__name__)
EXTS = [".pdf", ".docx", ".md", ".txt", ".tex"]


def find_resume(folder: Path) -> Optional[Path]:
    if not folder.exists():
        return None
    files = [p for p in folder.iterdir() if p.suffix.lower() in EXTS and p.name.lower() != "readme.md"]
    files.sort(key=lambda p: (EXTS.index(p.suffix.lower()), p.name))
    return files[0] if files else None


def load_resume(folder: Path) -> Tuple[str, Optional[str]]:
    path = find_resume(folder)
    if not path:
        return "", None
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            text = "\n".join((page.extract_text() or "") for page in PdfReader(str(path)).pages)
        elif ext == ".docx":
            import docx
            text = "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
        else:
            text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception as exc:  # a broken resume shouldn't stop the scan
        log.warning("could not read resume %s: %s", path, exc)
        return "", None
    return text, path.name

"""Read the text of a Word FDD (.docx) with the standard library only.

Paragraphs become lines; headings get '#'; tables become ' | ' separated rows,
so the LLM sees the document's structure.
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _text(el) -> str:
    return "".join(t.text or "" for t in el.iter(f"{W}t"))


def docx_to_text(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    lines = []
    for el in root.find(f"{W}body"):
        if el.tag == f"{W}p":
            txt = _text(el).strip()
            if not txt:
                continue
            style = el.find(f"{W}pPr/{W}pStyle")
            name = style.get(f"{W}val", "") if style is not None else ""
            if name.lower().startswith("heading"):
                level = "".join(c for c in name if c.isdigit()) or "1"
                txt = "#" * int(level) + " " + txt
            elif el.find(f"{W}pPr/{W}numPr") is not None:
                txt = "- " + txt
            lines.append(txt)
        elif el.tag == f"{W}tbl":
            for tr in el.iter(f"{W}tr"):
                lines.append(" | ".join(_text(tc).strip() for tc in tr.iter(f"{W}tc")))
            lines.append("")
    return "\n".join(lines)

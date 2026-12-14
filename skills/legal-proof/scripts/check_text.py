"""Check literal excerpts and candidate internal references in a local document."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import unicodedata
from collections import defaultdict

NUM = r"[0-9]+(?:\.[0-9]+)*"
HEADING = re.compile(
    rf"^\s*(?:(?:пункт|раздел|статья|section|article|clause|§)\s*({NUM})(?:[.)])?|"
    rf"({NUM})[.)]|([0-9]+(?:\.[0-9]+)+))\s+(?=\S)", re.I)
REFERENCE = re.compile(
    rf"(?<!\w)(?:пункт(?:а|е|у|ом)?|п\.|раздел(?:а|е|у|ом)?|стать(?:я|и|е|ю|ёй)|ст\.|"
    rf"section|article|clause|§)\s*({NUM})(?!\w|\.[0-9])", re.I)


def read_pages(path, raw):
    ext = path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        pdf = PdfReader(io.BytesIO(raw))
        if pdf.is_encrypted:
            raise ValueError("Защищённый PDF. Используйте разрешённую текстовую копию")
        return [p.extract_text() or "" for p in pdf.pages], [
            "Физические листы PDF. Проверьте колонки, переносы, сканы и сноски визуально."]
    if ext == ".docx":
        from zipfile import ZipFile
        from xml.etree import ElementTree as ET
        with ZipFile(io.BytesIO(raw)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > 32000000:
                raise ValueError("Слишком большой XML")
            xml = z.read(info)
        if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
            raise ValueError("Неподдерживаемый XML")
        w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        root = ET.fromstring(xml)
        paragraphs = ["".join(t.text or "" for t in p.iter(w+"t"))
                      for p in root.iter(w+"p")]
        notes = ["DOCX. Только текст основного XML, включая таблицы. Проверьте сноски, колонтитулы, поля и автоматическую нумерацию отдельно."]
        if any(root.find(".//"+w+t) is not None for t in ("ins", "del", "moveFrom", "moveTo")):
            notes.append("Есть записи об изменениях. Уточните согласованную редакцию по оригиналу.")
        return ["\n".join(paragraphs)], notes
    if ext not in (".md", ".txt"):
        raise ValueError("Форматы: PDF, DOCX, TXT, MD")
    return raw.decode("utf-8-sig").split("\f"), ["Текст UTF-8. Символ разрыва страницы U+000C делит листы."]


def norm(s):
    return " ".join(unicodedata.normalize("NFC", s).split())


def find_quotes(pages, requests, extension):
    if not isinstance(requests, list) or not requests:
        raise ValueError("Нужен непустой массив цитат")
    seen, out = set(), []
    flat = [norm(p) for p in pages]
    for q in requests:
        if not isinstance(q, dict) or not {"id", "quote"} <= set(q) <= {"id", "quote", "page"}:
            raise ValueError("Проверьте поля id, quote, page")
        key, quote, page = q["id"], q["quote"], q.get("page")
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("У цитат должны быть разные строковые id")
        seen.add(key)
        if not isinstance(quote, str) or not norm(quote):
            raise ValueError("Пустая цитата")
        if "page" in q and (type(page) is not int or page < 1 or extension == ".docx"):
            raise ValueError("Для page нужен физический лист с 1. DOCX листов не имеет")
        fragment = norm(quote)
        pattern = re.compile((r"(?<!\w)" if fragment[0].isalnum() else "") +
                             re.escape(fragment) + (r"(?!\w)" if fragment[-1].isalnum() else ""))
        hits = {str(i): sum(1 for _ in pattern.finditer(p))
                for i, p in enumerate(flat, 1) if fragment in p}
        hits = {k: v for k, v in hits.items() if v}
        status = "not_found" if not hits else (
            "wrong_page" if page and str(page) not in hits else "matched")
        out.append({"id": key, "status": status, "locations": hits})
    return out


def index(pages):
    labels, refs = defaultdict(list), []
    for i, page in enumerate(pages, 1):
        for j, line in enumerate(page.splitlines(), 1):
            where = f"{i}:{j}"
            h = HEADING.match(line)
            if h:
                labels[next(v for v in h.groups() if v)].append(where)
            for m in REFERENCE.finditer(line, h.end() if h else 0):
                refs.append({"target": m[1], "at": where})
    duplicates = {k: v for k, v in labels.items() if len(v) > 1}
    missing = [r for r in refs if r["target"] not in labels]
    return {"labels": dict(labels), "references": refs, "possible_duplicates": duplicates,
            "unresolved": missing, "scope": "Общие числовые метки. Вручную проверьте область, внешние ссылки, диапазоны и приложения."}


def run(args):
    raw = args.document.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if args.sha256 is not None and digest != args.sha256.lower():
        raise ValueError("SHA-256 не совпадает. Проверьте версию файла")
    pages, notes = read_pages(args.document, raw)
    blank = [i for i, p in enumerate(pages, 1) if not p.strip()]
    if not pages or len(blank) == len(pages):
        raise ValueError("Нет извлечённого текста. Проверьте формат или выполните OCR")
    result = {"sha256": digest, "units": len(pages), "empty_units": blank, "limits": notes}
    review = bool(blank) or (args.document.suffix.lower() == ".docx" and len(notes) > 1)
    if args.quotes:
        requests = json.loads(args.quotes.read_text(encoding="utf-8-sig"))
        matches = find_quotes(pages, requests, args.document.suffix.lower())
        result["quotes"] = matches
        review |= any(q["status"] != "matched" or sum(q["locations"].values()) != 1 for q in matches)
    if args.index:
        idx = result["index"] = index(pages)
        review |= bool(idx["possible_duplicates"] or idx["unresolved"] or not idx["labels"])
    result["review_flags"] = review
    return result


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("document", type=Path)
    ap.add_argument("--quotes", type=Path)
    ap.add_argument("--index", action="store_true")
    ap.add_argument("--sha256")
    args = ap.parse_args()
    try:
        result = run(args)
        print(json.dumps(result, ensure_ascii=(sys.platform == "win32" and not sys.stdout.isatty()), indent=2))
        return int(result["review_flags"])
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=(sys.platform == "win32" and not sys.stdout.isatty())), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

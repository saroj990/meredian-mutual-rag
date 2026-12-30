"""Split a policy PDF into clause-level chunks.

How it works:
1. Read each page with PyMuPDF as lines with font information.
2. Drop running headers and footers (lines repeated on most pages).
3. A larger bold line is a section heading. A line that starts with a bold clause
   number is the start of a clause. Supported numbering styles:
     2.3  /  4.2.1      numeric
     A.1  /  E.2        letter + number
     II.3               Roman section + number
     Clause 5           -> "5"
     Exclusion (d)      -> "EXCL-d"
4. Text under a heading without clause numbers (a preamble, a note) becomes a chunk
   named after the heading.
5. Chunks longer than MAX_CHARS are split into parts: 2.3#1, 2.3#2.

A life policy laid out in Parts A to G is read by parts_parser instead.

If a document has fewer than MIN_CLAUSES numbered clauses, the result is flagged
"fallback" so the upload page can warn that citations will be coarse.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

from .parts_parser import is_parts_layout, parse_parts

MAX_CHARS = 1800
MIN_CLAUSES = 3
MIN_TEXT_CHARS_PER_PAGE = 40  # below this on average, the PDF has no usable text layer

CLAUSE_PATTERNS: list[tuple[re.Pattern, callable]] = [
    (re.compile(r"^(\d+(?:\.\d+)+)\s+"), lambda m: m.group(1)),
    (re.compile(r"^([A-Z]\.\d+(?:\.\d+)*)\s+"), lambda m: m.group(1)),
    (re.compile(r"^([IVX]+\.\d+(?:\.\d+)*)\s+"), lambda m: m.group(1)),
    (re.compile(r"^Clause\s+(\d+)\b\s*"), lambda m: m.group(1)),
    (re.compile(r"^Exclusion\s+\(([a-z])\)\s*"), lambda m: f"EXCL-{m.group(1)}"),
]


@dataclass
class Line:
    text: str
    page: int
    size: float
    bold_start: bool  # first span is bold
    all_bold: bool
    edge: bool = False  # in the top or bottom 8% of the page, where headers and footers sit


@dataclass
class Chunk:
    clause_no: str
    clause_title: str
    section: str
    text: str
    page_start: int
    page_end: int
    numbered: bool = True  # False for text under a heading without a clause number


@dataclass
class ParseResult:
    chunks: list[Chunk]
    numbered_clauses: int
    pages: int
    text_chars: int
    mode: str  # "clauses" or "fallback"
    warnings: list[str] = field(default_factory=list)


def normalise(text: str) -> str:
    # NFKC turns ligatures such as "ﬁ" into "fi".
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip()


def read_lines(doc: pymupdf.Document, on_page=None) -> list[Line]:
    """Lines of text with font info. Pieces on the same baseline (table cells) are
    joined into one line with " | ", so a table row stays together."""
    lines: list[Line] = []
    for pno, page in enumerate(doc, start=1):
        height = page.rect.height
        data = page.get_text("dict", sort=True, flags=pymupdf.TEXTFLAGS_TEXT)
        raw = []
        for block in data["blocks"]:
            for ln in block.get("lines", []):
                spans = [s for s in ln["spans"] if s["text"].strip()]
                if not spans:
                    continue
                text = normalise("".join(s["text"] for s in ln["spans"]))
                if text:
                    raw.append((ln["bbox"], spans, text))
        raw.sort(key=lambda r: (round(r[0][3]), r[0][0]))  # by baseline, then left to right
        rows: list[list] = []
        for item in raw:
            if rows and abs(rows[-1][0][0][3] - item[0][3]) <= 2.0:
                rows[-1].append(item)
            else:
                rows.append([item])
        for row in rows:
            row.sort(key=lambda r: r[0][0])
            spans = [s for _, sp, _ in row for s in sp]
            bold = [bool(s["flags"] & 16) or "Bold" in s["font"] for s in spans]
            y = row[0][0][1] / height
            lines.append(Line(text=" | ".join(t for _, _, t in row), page=pno,
                              size=max(s["size"] for s in spans), bold_start=bold[0],
                              all_bold=all(bold), edge=y < 0.08 or y > 0.92))
        if on_page:
            on_page(pno, doc.page_count)
    return lines


def drop_running_lines(lines: list[Line], pages: int) -> list[Line]:
    """Remove headers and footers: lines near the page edge whose text (digits ignored)
    is found on most pages."""
    if pages < 2:
        return lines
    key = lambda t: re.sub(r"\d+", "#", t)
    per_page: dict[str, set[int]] = {}
    for ln in lines:
        if ln.edge:
            per_page.setdefault(key(ln.text), set()).add(ln.page)
    running = {k for k, pg in per_page.items() if len(pg) >= max(2, int(0.6 * pages))}
    return [ln for ln in lines if not (ln.edge and key(ln.text) in running)]


def match_clause(text: str) -> tuple[str, str] | None:
    """Return (clause_no, rest_of_line) if the line starts with a clause number."""
    for pattern, number in CLAUSE_PATTERNS:
        m = pattern.match(text)
        if m:
            return number(m), text[m.end():]
    return None


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "section"


def split_long(chunk: Chunk) -> list[Chunk]:
    if len(chunk.text) <= MAX_CHARS:
        return [chunk]
    sentences = re.split(r"(?<=[.;:])\s+", chunk.text)
    parts, current = [], ""
    for s in sentences:
        if current and len(current) + len(s) + 1 > MAX_CHARS:
            parts.append(current)
            current = s
        else:
            current = f"{current} {s}".strip()
    if current:
        parts.append(current)
    return [
        Chunk(f"{chunk.clause_no}#{i}", chunk.clause_title, chunk.section,
              text if i == 1 else f"({chunk.clause_no} {chunk.clause_title}, continued) {text}",
              chunk.page_start, chunk.page_end, chunk.numbered)
        for i, text in enumerate(parts, start=1)
    ]


def parse(doc: pymupdf.Document, on_page=None) -> ParseResult:
    raw = read_lines(doc, on_page)
    text_chars = sum(len(l.text) for l in raw)
    lines = drop_running_lines(raw, doc.page_count)
    result = ParseResult(chunks=[], numbered_clauses=0, pages=doc.page_count, text_chars=text_chars, mode="clauses")
    if not lines:
        return result

    if is_parts_layout(raw, doc.page_count):
        for c in parse_parts(doc, raw):
            result.chunks.extend(split_long(Chunk(**c)))
        result.numbered_clauses = len(result.chunks)
        if result.numbered_clauses >= MIN_CLAUSES:
            return result
        result.chunks, result.numbered_clauses = [], 0

    sizes = Counter(round(l.size) for l in lines)
    body_size = sizes.most_common(1)[0][0]
    is_heading = lambda l: l.all_bold and l.size >= body_size + 1.5 and not match_clause(l.text)

    # Titles are much larger than body text; text before the first section heading
    # (cover page, title) is front matter and is not indexed: it is in the documents table.
    seen_section = False
    section = ""
    current: dict | None = None
    chunks: list[Chunk] = []
    used: Counter = Counter()

    def close():
        nonlocal current
        if current and current["text"].strip():
            no = current["no"]
            used[no] += 1
            if used[no] > 1:
                no = f"{no}#dup{used[no]}"
            chunks.append(Chunk(no, current["title"], current["section"], current["text"].strip(),
                                current["p0"], current["p1"], current["numbered"]))
        current = None

    for ln in lines:
        if is_heading(ln):
            close()
            if ln.size >= body_size + 5:  # document or cover title, not a section
                continue
            seen_section = True
            section = ln.text
            # Text right under a heading, before any clause, becomes its own chunk.
            current = {"no": slug(section), "title": section, "section": section, "text": "",
                       "p0": ln.page, "p1": ln.page, "numbered": False}
            continue
        if not seen_section:
            continue
        clause = match_clause(ln.text) if ln.bold_start else None
        if clause:
            close()
            no, rest = clause
            title_m = re.match(r"^([^.]{2,80})\.\s", rest)
            title = title_m.group(1) if title_m else ""
            current = {"no": no, "title": title, "section": section, "text": ln.text,
                       "p0": ln.page, "p1": ln.page, "numbered": True}
            result.numbered_clauses += 1
            continue
        if current is None:
            current = {"no": slug(section), "title": section, "section": section, "text": "",
                       "p0": ln.page, "p1": ln.page, "numbered": False}
        if not current["text"]:
            current["text"] = ln.text
        elif " | " in ln.text or " | " in current["text"].rsplit("\n", 1)[-1]:
            current["text"] += "\n" + ln.text  # keep table rows on their own lines
        elif current["text"].endswith("-"):
            current["text"] += ln.text  # "own-" + "damage" -> "own-damage"
        else:
            current["text"] += " " + ln.text  # join lines wrapped by the PDF layout
        current["p1"] = ln.page
    close()

    for c in chunks:
        result.chunks.extend(split_long(c))

    if result.numbered_clauses < MIN_CLAUSES:
        result.mode = "fallback"
        result.warnings.append(
            f"Only {result.numbered_clauses} clause numbers found: the document was split by headings, "
            "so citations will point to whole sections."
        )
    return result


def has_text_layer(result: ParseResult) -> bool:
    return result.pages > 0 and result.text_chars / result.pages >= MIN_TEXT_CHARS_PER_PAGE

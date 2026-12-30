"""Clauses of a life policy document laid out in Parts, as SBI Life's are.

  Part A  letters, key features, schedule, contents: skipped, it repeats or only points to the clauses
  Part B  definitions, in a table: one chunk for each term
  Part C  I., II. … sections, with bold headings "17. Suicide Claim Provision" and clauses 17.1., 17.1.1.
  Annexures

Everything is in one font size and clause numbers are not bold, so clause_parser's rules find nothing.
Clause numbers are the document's own: "II.17" is Clause II(17). A heading is one chunk if it is short;
otherwise its clauses are grouped, and the number says which: "II.13.1-13.5".
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

PART_RE = re.compile(r"^Part ([A-G])\b")
ANNEXURE_RE = re.compile(r"^(Annexure\s*-?\s*[IVX\d]+)\b", re.I)
ROMAN_RE = re.compile(r"^([IVX]+)\.\s*\|?\s*([A-Z][A-Z ,&/'-]{5,})$")
HEADING_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+\|?\s*(\S.*)$")
LETTER_HEADING_RE = re.compile(r"^[A-Z]\.\s+(\S.*)$")
PAGE_RE = re.compile(r"\bPage \d+ of \d+\b")
ITEM_RE = re.compile(r"^(\d+(?:\.\d+)*)\.(?=[\s|])\s*\|?\s*\S|^(\d+(?:\.\d+)+)\s+\S")
TARGET = 1200  # aim for chunks up to this size
LIMIT = 1700  # a single clause may be this long before its sub-clauses are separated


@dataclass
class Unit:
    """One numbered clause at any depth, with the lines that follow it."""
    no: str
    page: int
    lines: list[str] = field(default_factory=list)
    end: int = 0

    @property
    def text(self) -> str:
        out = ""
        for ln in self.lines:
            table = " | " in ln or " | " in out.rsplit("\n", 1)[-1]
            out += ("\n" if table else "" if out.endswith("-") else " ") + ln if out else ln
        return out


@dataclass
class Heading:
    no: str
    title: str
    section: str
    units: list[Unit]


def is_parts_layout(lines, pages: int) -> bool:
    marked = {l.page for l in lines if l.edge and PART_RE.match(l.text)}
    return pages >= 5 and len(marked) >= 0.5 * pages and any(
        l.edge and re.match(r"^Part [BC]\b", l.text) for l in lines)


def _without_boilerplate(lines, pages: int):
    """Drops lines printed on many pages. Unlike clause_parser, not only at the page edge:
    the product description sits below the header."""
    key = lambda t: re.sub(r"\d+", "#", re.sub(r"[\s,]+", "", t))  # noqa: E731
    on_pages: dict[str, set[int]] = {}
    for l in lines:
        on_pages.setdefault(key(l.text), set()).add(l.page)
    repeated = {k for k, p in on_pages.items() if len(p) >= max(3, 0.25 * pages) and len(k) > 12}
    return [l for l in lines if key(l.text) not in repeated and l.text != "Policy Document"
            and not (l.edge and PAGE_RE.search(l.text))]


def _definitions(doc: pymupdf.Document, pages: list[int]) -> list[tuple[str, str, int]]:
    """(term, meaning, page) from the numbered table. Read from its cells: the term is centred
    beside the meaning, so reading line by line would mix them up."""
    out: list[list] = []
    for pno in pages:
        for table in doc[pno - 1].find_tables().tables:
            for row in table.extract():
                cells = [re.sub(r"\s+", " ", c or "").strip() for c in row]
                cells = [cells[0]] + [c for c in cells[1:] if c] if cells else []
                if cells and (m := re.match(r"(\d+\.)\s+(\S.*)", cells[0])):  # number and term in one cell
                    cells = [m.group(1), m.group(2), *cells[1:]]
                if len(cells) >= 3 and re.fullmatch(r"\d+\.?", cells[0]):
                    out.append([cells[1], " ".join(cells[2:]), pno])
                elif out and cells and not cells[0] and len(cells) > 1:  # continued on the next page
                    out[-1][1] += " " + " ".join(cells[1:])
    return [tuple(d) for d in out]


def _headings(lines) -> list[Heading]:
    part, roman, section = "", "", ""
    out: list[Heading] = []
    last_no = 0

    def open_heading(no: str, title: str, page: int) -> None:
        out.append(Heading(no, title.strip(" :-–"), section or f"Part {part}", [Unit("", page, end=page)]))

    for l in lines:
        if m := ANNEXURE_RE.match(l.text):
            if l.all_bold:
                part, roman, section, last_no = re.sub(r"\s", "", m.group(1)), "", m.group(1), 0
                open_heading(part, m.group(1), l.page)
                continue
        if m := PART_RE.match(l.text):
            if l.edge or l.all_bold:
                if m.group(1) != part and not part.lower().startswith("annexure"):
                    part, roman, section, last_no = m.group(1), "", f"Part {m.group(1)}", 0
                continue
        if part in ("", "A"):
            continue
        if l.all_bold:
            if m := ROMAN_RE.match(l.text):
                roman, section, last_no = m.group(1), m.group(2).strip().capitalize(), 0
                open_heading(roman, section, l.page)
                continue
            m = HEADING_RE.match(l.text)
            if m and "." not in m.group(1):
                last_no = int(m.group(1))
                open_heading(f"{roman or part}.{last_no}", m.group(2), l.page)
                continue
            if m and out and m.group(1).startswith(f"{last_no}."):  # "12.2. Surrender Value"
                open_heading(f"{roman or part}.{m.group(1)}", m.group(2), l.page)
                continue
            if (m := LETTER_HEADING_RE.match(l.text)) and out and part.lower().startswith("annexure"):
                out[-1].title = m.group(1)
                continue
            if l.text.isupper() or l.text.startswith("[Disclaimer") or not out:
                continue  # group titles such as "POLICY BENEFITS"
        elif last_no and (m := HEADING_RE.match(l.text)) and m.group(1) == str(last_no + 1) and l.text.endswith(":"):
            last_no += 1  # a heading that is not bold: "18. Exclusions for Better Half Benefit:"
            open_heading(f"{roman or part}.{last_no}", m.group(2), l.page)
            continue
        if not out:
            continue
        units = out[-1].units
        if m := ITEM_RE.match(l.text):
            units.append(Unit(m.group(1) or m.group(2), l.page, end=l.page))
        units[-1].lines.append(l.text)
        units[-1].end = l.page
    return out


def _pack(h: Heading) -> list[tuple[str, list[Unit]]]:
    """Groups a heading's clauses into chunks, breaking between clauses and not inside them."""
    units = [u for u in h.units if u.lines]
    size = lambda us: sum(len(u.text) + 1 for u in us)  # noqa: E731
    if not units:
        return []
    if size(units) <= TARGET:
        return [(h.no, units)]
    depth = min((u.no.count(".") for u in units if u.no), default=0)
    groups: list[list[Unit]] = []
    for u in units:
        if groups and u.no.count(".") > depth or (groups and not u.no):
            groups[-1].append(u)
        else:
            groups.append([u])
    pieces: list[list[Unit]] = []
    for g in groups:  # a very long clause is separated into its sub-clauses
        pieces += [g] if size(g) <= LIMIT else [[u] for u in g]
    packed: list[list[Unit]] = []
    for g in pieces:
        if packed and size(packed[-1]) + size(g) <= TARGET:
            packed[-1] = packed[-1] + g
        else:
            packed.append(g)
    prefix = h.no.split(".")[0]
    out = []
    for i, us in enumerate(packed):
        following = packed[i + 1][0].no if i + 1 < len(packed) else ""
        numbers = [u.no for u in us if u.no]
        tops = [n for n in numbers if n.count(".") == depth] or numbers
        if following.count(".") > depth:  # the last clause goes on in the next chunk
            tops = numbers
        if not numbers:
            no = h.no
        else:
            no = f"{prefix}.{numbers[0]}" + (f"-{tops[-1]}" if tops[-1] != numbers[0] else "")
        out.append((no, us))
    return out


def parse_parts(doc: pymupdf.Document, lines) -> list[dict]:
    """Chunks as keyword arguments for clause_parser.Chunk."""
    page_part = {l.page: m.group(1) for l in lines if l.edge and (m := PART_RE.match(l.text))}
    kept = _without_boilerplate([l for l in lines if not (l.edge and PART_RE.match(l.text) and l.text.count(" ") > 3)],
                                doc.page_count)
    # The page header is dropped as text; put the Part back as a marker line where it changes.
    marked, seen = [], None
    for l in kept:
        if (p := page_part.get(l.page)) and p != seen:
            seen = p
            marked.append(type(l)(text=f"Part {p}", page=l.page, size=l.size, bold_start=True, all_bold=True, edge=True))
        marked.append(l)

    chunks: list[dict] = []
    terms = _definitions(doc, [p for p, part in page_part.items() if part == "B"])
    for i, (term, meaning, page) in enumerate(terms, start=1):
        chunks.append(dict(clause_no=f"B.1({i})", clause_title=term, section="Definitions",
                           text=f"Definition of {term}: {meaning}", page_start=page, page_end=page))
    used: Counter = Counter()
    for h in _headings(marked):
        if terms and h.no == "B.1":
            continue
        for no, units in _pack(h):
            used[no] += 1
            if used[no] > 1:
                no = f"{no}#dup{used[no]}"
            chunks.append(dict(clause_no=no, clause_title=h.title, section=h.section,
                               text=f"{h.title}\n" + "\n".join(u.text for u in units),
                               page_start=units[0].page, page_end=units[-1].end))
    return chunks

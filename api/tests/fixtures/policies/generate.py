"""Generate the sample policy PDFs from the Markdown sources.

Usage:  python api/tests/fixtures/policies/generate.py

Writes:
  api/tests/fixtures/policies/<doc_id>_<version>.pdf     the 10 sample policies
  api/tests/fixtures/policies/edge_cases/*.pdf           files for the upload error tests
  api/tests/fixtures/policies/metadata.csv               metadata for `make ingest`

Each PDF carries its metadata in the document properties (keywords field), so the
upload form can pre-fill it. Every page has a header and a "sample document" footer.
"""

from __future__ import annotations

import csv
import shutil
from pathlib import Path

import markdown
import pymupdf
import yaml

HERE = Path(__file__).resolve().parent
SRC = HERE / "src"
EDGE = HERE / "edge_cases"

PAGE = pymupdf.paper_rect("a4")
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 56, 70, 70
CONTENT = pymupdf.Rect(MARGIN_X, MARGIN_TOP, PAGE.width - MARGIN_X, PAGE.height - MARGIN_BOTTOM)
FOOTER_TEXT = "Sample document for a proof of concept. Not a real insurance policy."
METADATA_FIELDS = ["doc_id", "title", "product_line", "branch", "uin", "version", "effective_from", "effective_to"]

CSS = """
* { font-family: sans-serif; }
body { font-size: 10pt; line-height: 1.35; }
h1 { font-size: 17pt; margin-bottom: 10pt; }
h2 { font-size: 12pt; margin-top: 14pt; margin-bottom: 6pt; }
p { margin-top: 0; margin-bottom: 7pt; text-align: justify; }
table { border-collapse: collapse; margin-bottom: 8pt; }
th, td { border: 0.5pt solid #555; padding: 3pt 6pt; font-size: 9pt; text-align: left; }
th { background-color: #e6e6e6; }
.cover-title { font-size: 24pt; font-weight: bold; margin-top: 160pt; }
.cover-line { font-size: 11pt; margin-bottom: 4pt; }
.cover-note { font-size: 10pt; margin-top: 40pt; color: #a00; }
"""


def read_source(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    _, front, body = text.split("---", 2)
    meta = yaml.safe_load(front)
    meta = {k: ("" if meta.get(k) is None else str(meta[k])) for k in METADATA_FIELDS}
    return meta, body.strip()


def cover_html(meta: dict) -> str:
    branch = "All branches" if meta["branch"] == "ALL" else f"{meta['branch']} branch only"
    to = meta["effective_to"] or "until replaced"
    return f"""
    <p class="cover-line">Meridian Mutual General Insurance</p>
    <p class="cover-title">{meta['title']}</p>
    <p class="cover-line">Product line: {meta['product_line']}</p>
    <p class="cover-line">UIN: {meta['uin']}</p>
    <p class="cover-line">Version: {meta['version']}</p>
    <p class="cover-line">Effective from {meta['effective_from']} to {to}</p>
    <p class="cover-line">Applies to: {branch}</p>
    <p class="cover-note">{FOOTER_TEXT} Meridian Mutual is a fictional insurer.
    The UIN above is not an IRDAI-registered number.</p>
    """


def place_story(writer: pymupdf.DocumentWriter, html: str) -> None:
    story = pymupdf.Story(html=html, user_css=CSS)
    more = True
    while more:
        device = writer.begin_page(PAGE)
        more, _ = story.place(CONTENT)
        story.draw(device)
        writer.end_page()


def keywords(meta: dict) -> str:
    return "meridian-poc; " + "; ".join(f"{k}={meta[k]}" for k in METADATA_FIELDS)


def render_pdf(meta: dict, body_md: str, out: Path) -> int:
    body_html = markdown.markdown(body_md, extensions=["tables"])
    tmp = out.with_suffix(".tmp.pdf")
    writer = pymupdf.DocumentWriter(str(tmp))
    place_story(writer, cover_html(meta))
    place_story(writer, body_html)
    writer.close()

    doc = pymupdf.open(tmp)
    header = f"Meridian Mutual - {meta['title']} - {meta['uin']}"
    total = doc.page_count
    for i, page in enumerate(doc, start=1):
        page.insert_text((MARGIN_X, 40), header, fontsize=7.5, color=(0.35, 0.35, 0.35))
        page.insert_text((MARGIN_X, PAGE.height - 36), FOOTER_TEXT, fontsize=7.5, color=(0.6, 0, 0))
        page.insert_text((PAGE.width - MARGIN_X - 50, PAGE.height - 36), f"Page {i} of {total}",
                         fontsize=7.5, color=(0.35, 0.35, 0.35))
    doc.set_metadata({
        "title": meta["title"],
        "author": "Meridian Mutual (fictional)",
        "subject": FOOTER_TEXT,
        "keywords": keywords(meta),
        "creator": "api/tests/fixtures/policies/generate.py",
    })
    # Fixed dates so re-running the generator produces identical files.
    doc.save(out, garbage=4, deflate=True, no_new_id=True)
    doc.close()
    tmp.unlink()
    return total


def make_scanned_copy(src: Path, out: Path) -> None:
    """Image-only copy: no text layer, like a scanned paper document."""
    src_doc = pymupdf.open(src)
    out_doc = pymupdf.open()
    for page in src_doc:
        pix = page.get_pixmap(dpi=110, colorspace=pymupdf.csGRAY)
        new_page = out_doc.new_page(width=page.rect.width, height=page.rect.height)
        new_page.insert_image(new_page.rect, pixmap=pix)
    out_doc.save(out, garbage=4, deflate=True, no_new_id=True)


def main() -> None:
    rows = []
    for path in sorted(SRC.glob("*.md")):
        meta, body = read_source(path)
        out = HERE / f"{meta['doc_id']}_{meta['version']}.pdf"
        pages = render_pdf(meta, body, out)
        rows.append({**meta, "file": out.name})
        print(f"{out.name:32} {pages:>2} pages")

    with open(HERE / "metadata.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["file", *METADATA_FIELDS])
        w.writeheader()
        w.writerows(rows)

    EDGE.mkdir(exist_ok=True)
    meta, body = read_source(SRC / "edge_cases" / "MM-NOTES_2024-05.md")
    render_pdf(meta, body, EDGE / "MM-NOTES_unstructured.pdf")
    make_scanned_copy(HERE / "MM-HOME_2023-10.pdf", EDGE / "MM-HOME_2023-10_scanned.pdf")
    shutil.copyfile(HERE / "MM-TW_2024-01.pdf", EDGE / "MM-TW_2024-01_copy.pdf")
    (EDGE / "not_a_policy.pdf").write_text(
        "This is a plain text file with a .pdf name. It is used to test upload validation.\n",
        encoding="utf-8",
    )
    print("edge cases:", ", ".join(sorted(p.name for p in EDGE.glob("*.pdf"))))


if __name__ == "__main__":
    main()

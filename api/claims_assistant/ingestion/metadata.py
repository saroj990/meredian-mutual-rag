"""Document metadata: validation, and suggestions read from an uploaded PDF."""

from __future__ import annotations

import re
from datetime import date

import pymupdf

from ..acl import load_users
from ..rules import PRODUCT_LINES

FIELDS = ("doc_id", "title", "product_line", "branch", "uin", "version", "effective_from", "effective_to")
UIN_PATTERNS = [
    re.compile(r"\b111[A-Z]\d{3}V\d{2}\b"),  # SBI Life: 111 is its IRDAI registration number
    re.compile(r"\b\d{3}[A-Z]\d{3}V\d{2}\b"),  # any life insurer
]
DOC_ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,39}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9.\-]{1,20}$")


def known_branches() -> set[str]:
    return {b for u in load_users().values() for b in u.branches}


def validate(meta: dict) -> tuple[dict, list[str]]:
    """Returns the cleaned metadata and a list of problems (empty when valid)."""
    m = {k: (str(meta.get(k) or "").strip()) for k in FIELDS}
    errors = []
    m["doc_id"] = m["doc_id"].upper()
    if not DOC_ID_RE.match(m["doc_id"]):
        errors.append("Document ID: use capital letters, digits and hyphens (e.g. 111N000).")
    if not m["title"]:
        errors.append("Title is required.")
    if m["product_line"] not in PRODUCT_LINES:
        errors.append(f"Product line must be one of {', '.join(PRODUCT_LINES)}.")
    m["branch"] = m["branch"].upper() or "ALL"
    if m["branch"] != "ALL" and m["branch"] not in known_branches():
        errors.append(f"Branch must be ALL or one of {', '.join(sorted(known_branches()))}.")
    if not VERSION_RE.match(m["version"]):
        errors.append("Version is required (e.g. V01 or 2024-04).")
    try:
        start = date.fromisoformat(m["effective_from"])
    except ValueError:
        errors.append("Effective from must be a date (YYYY-MM-DD).")
        start = None
    if m["effective_to"]:
        try:
            end = date.fromisoformat(m["effective_to"])
            if start and end < start:
                errors.append("Effective to is before effective from.")
        except ValueError:
            errors.append("Effective to must be a date (YYYY-MM-DD) or empty.")
    return m, errors


def suggest(data: bytes, filename: str) -> dict:
    """Pre-fill values for the upload form, from the PDF's properties and text."""
    stem = re.sub(r"\.pdf$", "", filename, flags=re.I)
    out = {k: "" for k in FIELDS}
    out["branch"] = "ALL"
    if not data.startswith(b"%PDF"):
        return {"valid": False, "reason": "Not a valid PDF file.", "metadata": out}
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        return {"valid": False, "reason": "The file could not be read as a PDF.", "metadata": out}
    if doc.needs_pass:
        return {"valid": False, "reason": "The PDF is password-protected.", "metadata": out}

    props = doc.metadata or {}
    keywords = props.get("keywords") or ""
    if "claims-poc" in keywords:
        for part in keywords.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                if k.strip() in out:
                    out[k.strip()] = v.strip()

    text = "".join(doc[i].get_text() for i in range(min(2, doc.page_count)))
    if not out["title"]:
        out["title"] = props.get("title") or stem.replace("_", " ")
    if not out["uin"]:
        for p in UIN_PATTERNS:
            if m := p.search(text):
                out["uin"] = m.group(0)
                break
    # A life UIN is the product code plus its version: 111N000V01.
    if m := re.fullmatch(r"(\d{3}[A-Z]\d{3})(V\d{2})", out["uin"]):
        out["doc_id"] = out["doc_id"] or m.group(1)
        out["version"] = out["version"] or m.group(2)
    if not out["doc_id"]:
        out["doc_id"] = re.sub(r"[^A-Z0-9-]", "-", stem.split("_")[0].upper())[:40]
    if not out["version"]:
        if m := re.search(r"(\d{4}-\d{2})", stem):
            out["version"] = m.group(1)
    if not out["product_line"]:
        low = text.lower()
        scores = {
            "Term": sum(low.count(w) for w in ("pure risk", "term insurance", "term assurance")),
            "ULIP": sum(low.count(w) for w in ("unit linked", "unit-linked", "fund value", "nav")),
            "Pension": sum(low.count(w) for w in ("pension", "annuity", "vesting")),
            "Child": sum(low.count(w) for w in ("child plan", "child's", "education")),
            "Group": sum(low.count(w) for w in ("master policy", "group insurance", "member")),
            "Savings": sum(low.count(w) for w in ("endowment", "savings", "bonus", "maturity benefit")),
        }
        best = max(scores, key=scores.get)
        out["product_line"] = best if scores[best] > 0 else ""
    has_text = sum(len(doc[i].get_text().strip()) for i in range(doc.page_count)) > 40 * doc.page_count
    return {
        "valid": True,
        "pages": doc.page_count,
        "has_text": has_text,
        "from_properties": "claims-poc" in keywords,
        "metadata": out,
    }

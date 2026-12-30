"""Citation labels and the check after streaming (plan Section 5).

The model sees clauses as C1…C6 and must write [C#] after each statement.
After the answer is complete:
  - a label that was not given                      -> unverified
  - no citation at all (and not a "not found" reply) -> unverified
  - a paragraph without a citation                   -> partly_cited
  - otherwise                                        -> verified
"""

from __future__ import annotations

import re
from dataclasses import dataclass

LABEL_GROUP_RE = re.compile(r"\[\s*(C\d+(?:\s*[,;]\s*C\d+)*)\s*\]")
LABEL_RE = re.compile(r"C\d+")
NOT_FOUND_RE = re.compile(
    r"(couldn'?t|could not|can'?t|cannot|unable to) (find|locate|see)|not (covered|stated|mentioned|found) in the (clauses|policy wordings|documents)"
    r"|(clauses|documents|wordings) (provided )?do not (say|mention|cover|address|state)"
    r"|नहीं मिल",  # Hindi: "could not find"
    re.I,
)


@dataclass
class CheckResult:
    status: str  # verified | partly_cited | unverified | refused
    used_labels: list[str]  # in order of first use
    invalid_labels: list[str]
    uncited_paragraphs: int


def labels_in(text: str) -> list[str]:
    """Labels in order of first use, e.g. ["C2", "C1"]."""
    seen: list[str] = []
    for group in LABEL_GROUP_RE.findall(text):
        for label in LABEL_RE.findall(group):
            if label not in seen:
                seen.append(label)
    return seen


def paragraphs(text: str) -> list[str]:
    """Paragraphs and list items that make a statement (short headings are ignored)."""
    out = []
    for block in re.split(r"\n\s*\n|\n(?=\s*(?:[-*•]|\d+\.)\s)", text):
        b = block.strip()
        if len(b) >= 40 and not b.endswith(":"):
            out.append(b)
    return out


def check(answer: str, given: set[str]) -> CheckResult:
    used = labels_in(answer)
    invalid = [l for l in used if l not in given]
    if invalid:
        return CheckResult("unverified", used, invalid, 0)
    if not used:
        status = "refused" if NOT_FOUND_RE.search(answer) else "unverified"
        return CheckResult(status, used, [], len(paragraphs(answer)))
    uncited = sum(1 for p in paragraphs(answer) if not LABEL_GROUP_RE.search(p) and not NOT_FOUND_RE.search(p))
    return CheckResult("partly_cited" if uncited else "verified", used, [], uncited)


def citation_records(used: list[str], label_map: dict[str, dict]) -> list[dict]:
    """What is saved with the message: full chunk IDs and versions, numbered by first use."""
    records = []
    for n, label in enumerate((l for l in used if l in label_map), start=1):
        h = label_map[label]
        records.append({
            "label": label, "n": n, "chunk_id": h["chunk_id"], "doc_id": h["doc_id"], "version": h["version"],
            "clause_no": h["clause_no"], "clause_title": h.get("clause_title"), "title": h["title"],
            "page": h["page"], "breadcrumb": h["breadcrumb"],
            **{k: h[k] for k in ("kind", "claim_id", "instructions_removed") if h.get(k)},
        })
    return records


def strip_labels(text: str) -> str:
    """Remove [C#] labels from earlier answers before they go back into the prompt as history:
    labels are only meaningful for the clauses of their own turn."""
    return LABEL_GROUP_RE.sub("", text)

"""Hybrid search over policy chunks, always limited to what the user may see.

keyword top-N (Postgres full-text) + vector top-N (pgvector, cosine)
  → reciprocal rank fusion → top-K
  → retrieval gate: if nothing is relevant enough, answer "I don't know" without the model.

Version selection:
  - a life policy keeps the terms it was issued with, so versions are picked by the policy's
    start date, never by the date of death, maturity or surrender;
  - with only a month or year ("bought in 2026"): the versions on sale at any time in it;
  - without one: the latest version of each document.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from .acl import UserContext, scope_filter
from .config import settings
from .db import pool
from .llm import LLMClient

RRF_K = 60

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"], start=1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
DATE_PATTERNS = [
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
    re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r")[a-z]*,?\s+(\d{4})\b", re.I),
    re.compile(r"\b(" + "|".join(MONTHS) + r")[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.I),
]


MONTH_YEAR_RE = re.compile(r"\b(" + "|".join(MONTHS) + r")\b\.?,?\s+(20\d{2})\b", re.I)
# A year alone counts only where it reads as a time ("for 2026?", "in 2023 for a car"), so that
# "a 2022 Honda City" and "for 2000 cc" are not taken as dates.
YEAR_RE = re.compile(
    r"\b(?:in|for|from|during|of|since|year)\s+(?:the\s+)?(?:year\s+)?(20\d{2})"
    r"(?=\s*(?:$|[?.,;:!)]|(?:for|on|in|under|the|to|and|or|if|is|was|what|does|did|when)\b))", re.I)


@dataclass(frozen=True)
class Period:
    """When the policy started: one day, or a whole month or year if that is all the user gave."""
    start: date
    end: date

    @classmethod
    def day(cls, d: date) -> Period:
        return cls(d, d)

    @property
    def is_day(self) -> bool:
        return self.start == self.end

    def __str__(self) -> str:
        """"20 December 2026", "December 2026" or "2026"."""
        if self.is_day:
            return long_date(self.start)
        return f"{self.start:%B %Y}" if self.start.month == self.end.month else str(self.start.year)


def long_date(d: date) -> str:
    return f"{d.day} {d:%B %Y}"


def period_in_text(text: str) -> Period | None:
    """The first date written in the text: a full date, else a month and year, else a year."""
    if d := date_in_text(text):
        return Period.day(d)
    if m := MONTH_YEAR_RE.search(text):
        year, month = int(m.group(2)), MONTHS[m.group(1).lower()]
        return Period(date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1]))
    if m := YEAR_RE.search(text):
        return Period(date(int(m.group(1)), 1, 1), date(int(m.group(1)), 12, 31))
    return None


# Words that say a date is when the policy began. Other dates ("death on 10 January 2024") are ignored.
START_RE = re.compile(r"\b(?:issued?|bought|purchased?|sold|taken|took|started?|starting|commenc\w+|inception|"
                      r"policy (?:start )?date)\b", re.I)


def start_period_in_text(text: str) -> Period | None:
    """The policy start date written in the question, e.g. "a policy bought in 2023"."""
    for m in START_RE.finditer(text):
        # Up to the next event word, so "bought by a man who died in 2024" gives no start date.
        after = re.split(r"\b(?:died|death|dies|matur\w+|surrender\w*|lapsed?|revived?|claim\w*)\b",
                         text[m.end():m.end() + 45], maxsplit=1, flags=re.I)[0]
        if p := period_in_text(after):
            return p
    return None


def date_in_text(text: str) -> date | None:
    """Find a full date in the text, e.g. "on 10 January 2024"."""
    for i, p in enumerate(DATE_PATTERNS):
        m = p.search(text)
        if not m:
            continue
        try:
            if i == 0:
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if i == 1:
                return date(int(m.group(3)), MONTHS[m.group(2).lower()[:3]], int(m.group(1)))
            return date(int(m.group(3)), MONTHS[m.group(1).lower()[:3]], int(m.group(2)))
        except ValueError:
            continue
    return None


@dataclass
class Hit:
    chunk_id: str
    doc_id: str
    version: str
    title: str
    product_line: str
    branch: str
    clause_no: str
    clause_title: str | None
    breadcrumb: str
    page_start: int
    page_end: int
    text: str
    effective_from: date
    effective_to: date | None
    similarity: float = 0.0
    vec_rank: int | None = None
    kw_rank: int | None = None
    score: float = 0.0


@dataclass
class OutOfForce:
    doc_id: str
    version: str
    title: str
    effective_from: date
    effective_to: date | None


@dataclass
class Retrieval:
    hits: list[Hit]
    gate_passed: bool
    best_similarity: float
    as_of: Period | None
    searched: list[str] = field(default_factory=list)  # documents in scope, for "here is where I looked"
    versions: set[str] = field(default_factory=set)  # the same documents, as "doc_id:version"
    # Documents that match the question but have no version in force on the policy start date.
    not_in_force: list[OutOfForce] = field(default_factory=list)


COLUMNS = """c.chunk_id, c.doc_id, c.version, c.title, c.product_line, c.branch, c.clause_no, c.clause_title,
             c.breadcrumb, c.page_start, c.page_end, c.text, c.effective_from, c.effective_to"""


def _version_filter(as_of: Period | None) -> tuple[str, dict]:
    if as_of:
        return ("(c.effective_from <= %(start_to)s AND (c.effective_to IS NULL OR c.effective_to >= %(start_from)s))",
                {"start_from": as_of.start, "start_to": as_of.end})
    return ("""(c.doc_id, c.version) IN (
                 SELECT DISTINCT ON (doc_id) doc_id, version FROM documents
                 WHERE status = 'active' ORDER BY doc_id, effective_from DESC)""", {})


async def _ranked(conn, where: str, params: dict) -> tuple[list[Hit], float]:
    """Vector top-N and keyword top-N under `where`, fused by reciprocal rank.
    Returns all candidates best first, and the best vector similarity among them."""
    vec_rows = await (await conn.execute(
        f"""SELECT {COLUMNS}, 1 - (c.embedding <=> %(qvec)s::vector) AS similarity
            FROM chunks c JOIN documents d USING (doc_id, version)
            WHERE {where}
            ORDER BY c.embedding <=> %(qvec)s::vector LIMIT %(n)s""",
        params,
    )).fetchall()
    # Keyword search with OR between words, so natural questions still match. A word counts for more the
    # fewer clauses have it ("suicide" against "life" or "assured"), and double in the clause title.
    kw_rows = await (await conn.execute(
        f"""WITH scope AS MATERIALIZED (
                SELECT {COLUMNS}, c.tsv, to_tsvector('english', coalesce(c.clause_title, '')) AS title_tsv,
                       length(c.text) / avg(length(c.text)) OVER () AS rel_length, count(*) OVER () AS total
                FROM chunks c JOIN documents d USING (doc_id, version) WHERE {where}),
            words AS (SELECT quote_literal(w)::tsquery AS w
                      FROM unnest(tsvector_to_array(to_tsvector('english', %(q)s))) AS w),
            weights AS (SELECT w, ln(1 + max(total)::float / count(*)) AS weight
                        FROM words JOIN scope ON tsv @@ w GROUP BY w)
            SELECT {COLUMNS.replace('c.', '')},
                   sum(weight * CASE WHEN title_tsv @@ w THEN 2 ELSE 1 END) / (0.75 + 0.25 * max(rel_length)) AS kw
            FROM scope JOIN weights ON tsv @@ w
            GROUP BY {COLUMNS.replace('c.', '')}
            ORDER BY kw DESC, chunk_id LIMIT %(n)s""",
        params,
    )).fetchall()

    hits: dict[str, Hit] = {}
    for rank, r in enumerate(vec_rows, start=1):
        h = Hit(**{k: r[k] for k in Hit.__dataclass_fields__ if k in r})
        h.similarity, h.vec_rank = float(r["similarity"]), rank
        hits[h.chunk_id] = h
    for rank, r in enumerate(kw_rows, start=1):
        h = hits.get(r["chunk_id"])
        if h is None:
            h = Hit(**{k: r[k] for k in Hit.__dataclass_fields__ if k in r})
            hits[h.chunk_id] = h
        h.kw_rank = rank
    for h in hits.values():
        h.score = sum(1 / (RRF_K + r) for r in (h.vec_rank, h.kw_rank) if r)

    best = max((h.similarity for h in hits.values()), default=0.0)
    return sorted(hits.values(), key=lambda h: h.score, reverse=True), best


# A document none of whose versions is in force on the policy start date.
NO_VERSION_IN_FORCE = """NOT EXISTS (
    SELECT 1 FROM documents d2 WHERE d2.doc_id = c.doc_id AND d2.status = 'active'
      AND d2.effective_from <= %(start_to)s AND (d2.effective_to IS NULL OR d2.effective_to >= %(start_from)s))"""


async def search(user: UserContext, query: str, llm: LLMClient, as_of: Period | None = None,
                 top_k: int | None = None, docs: list[str] | None = None) -> Retrieval:
    """docs: optional "doc_id:version" list, to search only the policy of one claim."""
    top_k = top_k or settings.top_k
    acl_sql, params = scope_filter(user, "c")
    if docs is not None:
        ver_sql, ver_params = "(c.doc_id || ':' || c.version) = ANY(%(docs)s)", {"docs": docs}
    else:
        ver_sql, ver_params = _version_filter(as_of)
    params |= ver_params
    params |= {"q": query, "n": settings.candidates, "qvec": await llm.embed_query(query)}
    where = f"d.status = 'active' AND {acl_sql} AND {ver_sql}"

    not_in_force: list[OutOfForce] = []
    async with pool().connection() as conn:
        ranked, best = await _ranked(conn, where, params)
        ranked = ranked[:top_k]
        if as_of and docs is None:
            # Search again with the documents the start date left out entirely, and
            # report those that would have made the top results.
            wide, _ = await _ranked(
                conn, f"d.status = 'active' AND {acl_sql} AND ({ver_sql} OR {NO_VERSION_IN_FORCE})", params)
            for h in wide[:top_k]:
                if (h.similarity >= settings.gate_min_similarity and not _in_force(h, as_of)
                        and h.doc_id not in {o.doc_id for o in not_in_force}):
                    not_in_force.append(OutOfForce(h.doc_id, h.version, h.title, h.effective_from, h.effective_to))
        scope_rows = await (await conn.execute(
            f"""SELECT DISTINCT c.title, c.version, c.doc_id FROM chunks c JOIN documents d USING (doc_id, version)
                WHERE {where} ORDER BY 1, 2""",
            {k: v for k, v in params.items() if k not in ("q", "n", "qvec")},
        )).fetchall()

    return Retrieval(
        hits=ranked,
        gate_passed=bool(ranked) and best >= settings.gate_min_similarity,
        best_similarity=round(best, 4),
        as_of=as_of,
        searched=[f"{r['title']} (v{r['version']})" for r in scope_rows],
        versions={f"{r['doc_id']}:{r['version']}" for r in scope_rows},
        not_in_force=not_in_force,
    )


def _in_force(h: Hit, during: Period) -> bool:
    return h.effective_from <= during.end and (h.effective_to is None or h.effective_to >= during.start)


def parse_as_of(value: str | None, question: str) -> Period | None:
    if value:
        try:
            return Period.day(datetime.strptime(value, "%Y-%m-%d").date())
        except ValueError:
            pass
    return start_period_in_text(question)

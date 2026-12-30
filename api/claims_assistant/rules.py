"""Policy facts and rules shared by the claim checks and the benefit calculator.

Everything here is plain arithmetic on the claim record. The model never works out a date
or an amount; it only reports what this code found.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache

import yaml

from .config import settings

PRODUCT_LINES = ("Term", "Savings", "ULIP", "Pension", "Child", "Group")
CLAIM_TYPES = ("Death", "Maturity", "Surrender", "Rider")
PER_YEAR = {"monthly": 12, "quarterly": 4, "half_yearly": 2, "yearly": 1}
PAID_UP_LINES = ("Savings", "Child", "Pension")  # stay in force with reduced benefits when premiums stop


@lru_cache(maxsize=1)
def _file() -> dict:
    return yaml.safe_load((settings.data_dir / "product_rules.yaml").read_text(encoding="utf-8"))


def rules_for(doc_id: str | None) -> dict:
    raw = _file()
    return {**raw["defaults"], **((raw.get("products") or {}).get(doc_id or "") or {}),
            **{k: raw[k] for k in ("required_documents", "unnatural_death_documents", "early_claim_documents")}}


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def parse_date(v: str | None) -> date | None:
    return date.fromisoformat(v) if v else None


@dataclass
class PolicyFacts:
    start: date  # risk commencement
    issued: date
    revived: date | None
    maturity: date
    single: bool
    instalments_paid: int
    instalments_total: int
    premiums_paid: int  # total amount, without taxes
    next_due: date | None  # None when all premiums are paid
    grace_end: date | None

    @property
    def clock_start(self) -> date:
        """The latest of issue, start of risk and revival: three-year and suicide periods run from here."""
        return max(d for d in (self.issued, self.start, self.revived) if d)


def policy_facts(claim: dict, rules: dict) -> PolicyFacts:
    p = claim["policy"]
    issued = date.fromisoformat(p["issue_date"])
    start = parse_date(p.get("risk_start_date")) or issued
    single = p["premium_frequency"] == "single"
    per_year = PER_YEAR.get(p["premium_frequency"], 1)
    total = 1 if single else p["premium_term_years"] * per_year
    paid = p["instalments_paid"]
    next_due = grace_end = None
    if paid < total:
        next_due = add_months(issued, paid * 12 // per_year)
        grace = rules["grace_days"]["monthly" if p["premium_frequency"] == "monthly" else "other"]
        grace_end = next_due + timedelta(days=grace)
    return PolicyFacts(start, issued, parse_date(p.get("revival_date")), add_months(issued, 12 * p["term_years"]),
                       single, paid, total, paid * p["instalment_premium"], next_due, grace_end)


def policy_state(claim: dict, f: PolicyFacts, rules: dict) -> str:
    """The state on the event date: in_force, grace, paid_up, discontinued, lapsed, not_started or ended."""
    event = date.fromisoformat(claim["event_date"])
    if event < f.start:
        return "not_started"
    if event > f.maturity:
        return "ended"
    if f.revived and f.revived > event:  # the premiums that revived it were paid after the event
        return "lapsed"
    if f.next_due is None or event < f.next_due:
        return "in_force"
    if event <= f.grace_end:
        return "grace"
    if claim["product_line"] == "ULIP":
        return "discontinued"
    per_year = PER_YEAR.get(claim["policy"]["premium_frequency"], 1)
    if claim["product_line"] in PAID_UP_LINES and f.instalments_paid / per_year >= rules["paid_up_after_years"]:
        return "paid_up"
    return "lapsed"


def within_suicide_period(claim: dict, f: PolicyFacts, rules: dict) -> bool:
    return (claim["claim_type"] == "Death" and claim.get("manner_of_death") == "suicide"
            and date.fromisoformat(claim["event_date"]) < add_months(f.clock_start, rules["suicide_months"]))


def inr(n: int) -> str:
    """Indian digit grouping, as the documents use: 134000 -> 1,34,000."""
    s, sign = str(abs(n)), "-" if n < 0 else ""
    if len(s) <= 3:
        return sign + s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return sign + ",".join([head, *groups] if head else groups) + "," + tail


def long_date(d: date) -> str:
    return f"{d.day} {d:%B %Y}"

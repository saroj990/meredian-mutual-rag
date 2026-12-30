"""Claim checks a handler would otherwise do by hand. Each result is a prompt to look, not a decision."""

from __future__ import annotations

from datetime import date, timedelta

from .rules import add_months, long_date, policy_facts, policy_state, rules_for, within_suicide_period

DONE = ("Payment released", "Closed", "Rejected")


def _check(id_: str, title: str, result: str, detail: str, basis: str) -> dict:
    return {"id": id_, "title": title, "result": result, "detail": detail, "basis": basis}


def doc_name(doc_type: str) -> str:
    return {"fir": "FIR", "nominee_id": "nominee ID proof", "id_proof": "ID proof"}.get(doc_type, doc_type.replace("_", " "))


def is_early(claim: dict, rules: dict) -> bool:
    f = policy_facts(claim, rules)
    return (claim["claim_type"] in ("Death", "Rider")
            and date.fromisoformat(claim["event_date"]) < add_months(f.clock_start, 12 * rules["early_claim_years"]))


def missing_documents(claim: dict, rules: dict | None = None) -> list[str]:
    rules = rules or rules_for(claim["policy"].get("doc_id"))
    needed = list(rules["required_documents"][claim["claim_type"]])
    if claim.get("manner_of_death") in ("accident", "suicide"):
        needed += rules["unnatural_death_documents"]
    if claim["claim_type"] == "Death" and is_early(claim, rules):
        needed += rules["early_claim_documents"]
    have = {d["type"] for d in claim["documents"]}
    return [doc_name(d) for d in dict.fromkeys(needed) if d not in have]


def run_checks(claim: dict, today: date) -> list[dict]:
    """result: ok, attention, or info (nothing to act on, but worth knowing)."""
    rules = rules_for(claim["policy"].get("doc_id"))
    f = policy_facts(claim, rules)
    event = date.fromisoformat(claim["event_date"])
    reported = date.fromisoformat(claim["reported_on"])
    kind = claim["claim_type"]
    out = []

    # 1. Was the policy in force?
    state = policy_state(claim, f, rules)
    paid = f"{f.instalments_paid} of {f.instalments_total} premiums paid"
    due = f" The next was due on {long_date(f.next_due)}, with grace until {long_date(f.grace_end)}." if f.next_due else ""
    text = {
        "in_force": ("ok", f"In force on {long_date(event)}: {paid}."),
        "grace": ("ok", f"In the grace period on {long_date(event)}, so cover continues: {paid}.{due}"),
        "paid_up": ("attention", f"Paid-up on {long_date(event)}, with reduced benefits: {paid}.{due}"),
        "discontinued": ("attention", f"Premiums had stopped before {long_date(event)}: {paid}.{due}"),
        "lapsed": ("attention", f"Lapsed on {long_date(event)}: {paid}.{due}"),
        "not_started": ("attention", f"The event is before cover started on {long_date(f.start)}."),
        "ended": ("attention", f"The event is after the policy term ended on {long_date(f.maturity)}."),
    }[state]
    detail = text[1]
    if f.revived and f.revived > event:
        detail = f"Lapsed on {long_date(event)}. It was revived on {long_date(f.revived)}, after the event."
    out.append(_check("in_force", "Policy status on the event date", text[0], detail,
                      "Premium record and grace period"))

    # 2. Early claim
    if kind in ("Death", "Rider"):
        years = rules["early_claim_years"]
        limit = add_months(f.clock_start, 12 * years)
        since = "revival" if f.revived and f.clock_start == f.revived else "the start of the policy"
        if event < limit:
            out.append(_check("early_claim", f"Within {years} years", "attention",
                              f"The event is within {years} years of {since} ({long_date(f.clock_start)}). "
                              "Consider whether the proposal answers need checking.", "Insurance Act 1938, Section 45"))
        else:
            out.append(_check("early_claim", f"Within {years} years", "ok",
                              f"More than {years} years since {since} ({long_date(f.clock_start)}).",
                              "Insurance Act 1938, Section 45"))

    # 3. Suicide clause
    if claim.get("manner_of_death") == "suicide":
        months = rules["suicide_months"]
        inside = within_suicide_period(claim, f, rules)
        out.append(_check("suicide", "Suicide clause", "attention" if inside else "ok",
                          f"The death is {'within' if inside else 'more than'} {months} months "
                          f"{'of' if inside else 'after'} {long_date(f.clock_start)}. "
                          + ("The benefit is limited." if inside else "The clause does not limit the benefit."),
                          "General rule; confirm in the policy wording"))

    # 4. Lock-in and maturity date
    if claim["product_line"] == "ULIP" and kind == "Surrender":
        years = rules["ulip_lock_in_years"]
        end = add_months(f.issued, 12 * years)
        out.append(_check("lock_in", "Lock-in period", "attention" if event < end else "ok",
                          f"The {years}-year lock-in {'ends' if event < end else 'ended'} on {long_date(end)}."
                          + (" The proceeds cannot be paid before then." if event < end else ""), "Unit-linked product rules"))
    if kind == "Maturity":
        early = today < f.maturity
        out.append(_check("maturity", "Maturity date", "info" if early else "ok",
                          f"The policy {'matures' if early else 'matured'} on {long_date(f.maturity)}.", "Policy record"))

    # 5. Documents
    missing = missing_documents(claim, rules)
    out.append(_check("documents", "Documents", "attention" if missing else "ok",
                      f"Missing: {', '.join(missing)}." if missing else "All expected documents are on file.",
                      "Generic checklist; replace with SBI Life's own"))

    # 6. Nominees
    if kind == "Death":
        problems = []
        nominees = claim.get("nominees") or []
        if not nominees:
            problems.append("No nominee is recorded.")
        elif (total := sum(n["share_pct"] for n in nominees)) != 100:
            problems.append(f"The nominee shares add up to {total}%, not 100%.")
        for n in nominees:
            if event < add_months(date.fromisoformat(n["date_of_birth"]), 18 * 12) and not n.get("appointee"):
                problems.append(f"{n['name']} was a minor on the event date and no appointee is recorded.")
        out.append(_check("nominee", "Nominee", "attention" if problems else "ok",
                          " ".join(problems) or "Nominee details are complete.", "Policy record"))

    # 7. Turnaround
    t = rules["turnaround_days"]
    if claim["status"] not in DONE and kind in ("Death", "Surrender"):
        days = t["surrender"] if kind == "Surrender" else t["death_investigation" if claim.get("under_investigation") else "death"]
        deadline = reported + timedelta(days=days)
        left = (deadline - today).days
        when = "due today" if left == 0 else f"{abs(left)} day{'' if abs(left) == 1 else 's'} {'left' if left > 0 else 'overdue'}"
        out.append(_check("turnaround", "Settlement deadline", "attention" if left < 0 else "ok",
                          f"{days} days from {long_date(reported)} is {long_date(deadline)}: {when}.",
                          "IRDAI Master Circular on Protection of Policyholders' Interests, 2024"))
    return out

"""Indicative benefit for one claim, worked out in code from the policy record.

If a product-specific figure is not known, the result says what is missing and gives no amount.
"""

from __future__ import annotations

from .rules import PER_YEAR, add_months, inr, long_date, policy_facts, policy_state, rules_for, within_suicide_period

STATE_TEXT = {"paid_up": "paid-up", "discontinued": "discontinued", "lapsed": "lapsed",
              "not_started": "not yet started", "ended": "past its term"}


def calculate(claim: dict) -> dict:
    """{amount, formula, lines: [{label, amount}], notes, missing}. amount is None if it cannot be worked out."""
    rules = rules_for(claim["policy"].get("doc_id"))
    p, line, kind = claim["policy"], claim["product_line"], claim["claim_type"]
    f = policy_facts(claim, rules)
    state = policy_state(claim, f, rules)
    sa, bonus, fund, paid = p["sum_assured"], p.get("accrued_bonus") or 0, p.get("fund_value"), f.premiums_paid
    lines: list[dict] = []
    notes: list[str] = []
    missing: list[str] = []

    def add(label: str, amount: int) -> int:
        lines.append({"label": label, "amount": amount})
        return amount

    def result(amount: int | None, formula: str) -> dict:
        loan = p.get("loan_outstanding") or 0
        if amount and loan:
            add("Less loan and interest outstanding", -loan)
            amount = max(0, amount - loan)
        return {"amount": amount, "formula": formula, "lines": lines, "notes": notes, "missing": missing}

    def unavailable(*what: str) -> dict:
        missing.extend(what)
        return result(None, "Not calculated")

    def premium_pct(pct: int) -> int:
        return add(f"{pct}% of premiums paid (Rs. {inr(paid)})", round(paid * pct / 100))

    def surrender_factor() -> int | None:
        table = rules["guaranteed_surrender_pct"]
        if not table:
            return None
        years = f.instalments_paid / PER_YEAR.get(p["premium_frequency"], 1)
        done = [y for y in table if y <= years]
        return table[max(done)] if done else 0

    if state in ("not_started", "ended") and kind != "Maturity":
        notes.append(f"The policy was {STATE_TEXT[state]} on the event date.")
        return result(0, "No cover on the event date")

    if state == "grace":
        notes.append(f"In the grace period: the premium due on {long_date(f.next_due)} may be deducted.")

    if kind == "Rider":
        if state not in ("in_force", "grace"):
            notes.append(f"The policy was {STATE_TEXT[state]} on the event date.")
            return result(0, "Rider cover had stopped")
        notes.append("Assumes the event meets the rider's definition. Check the rider wording.")
        return result(add(f"{claim['rider']['name']} sum assured", claim["rider"]["sum_assured"]), "Rider sum assured")

    if kind == "Death":
        if state == "lapsed":
            notes.append("The policy had lapsed. Check whether the wording gives any reduced benefit.")
            return result(0, "Lapsed policy")
        if line in ("ULIP", "Pension") and fund is None:
            return unavailable("fund value on the date of intimation")
        if within_suicide_period(claim, f, rules):
            notes.append("Limited by the suicide clause.")
            if fund is not None:
                return result(add("Fund value", fund), "Fund value")
            amount = premium_pct(rules["suicide_premium_pct"])
            if line in ("Savings", "Child"):
                return unavailable("surrender value, because the higher of it and the premiums above is payable")
            return result(amount, f"{rules['suicide_premium_pct']}% of premiums paid")
        if state == "discontinued":
            notes.append("Premiums had stopped, so only the fund value is counted. Check the discontinuance terms.")
            return result(add("Fund value", fund), "Fund value")
        if line in ("Term", "Group"):
            return result(add("Sum assured", sa), "Sum assured")
        floor = rules["death_floor_pct"]
        if line in ("ULIP", "Pension"):
            options = [add("Fund value", fund), premium_pct(floor)]
            if line == "ULIP":
                options.append(add("Sum assured", sa))
                notes.append("Any partial withdrawals that reduce the sum assured are not counted.")
            return result(max(options), "Highest of the amounts below")
        if state == "paid_up":
            reduced = add(f"Paid-up sum assured ({f.instalments_paid} of {f.instalments_total} premiums)",
                          round(sa * f.instalments_paid / f.instalments_total))
            return result(reduced + add("Bonuses added so far", bonus), "Paid-up sum assured plus bonuses")
        with_bonus = add("Sum assured", sa) + add("Bonuses added so far", bonus)
        if line == "Child":
            notes.append("Child plans may also waive future premiums and pay later benefits. Those are not counted.")
        return result(max(with_bonus, premium_pct(floor)), f"Sum assured plus bonuses, or {floor}% of premiums if higher")

    if kind == "Maturity":
        if line in ("Term", "Group"):
            notes.append("Pure protection plans pay nothing at maturity unless they return premiums.")
            return result(0, "No maturity benefit")
        if line in ("ULIP", "Pension"):
            return result(add("Fund value", fund), "Fund value") if fund is not None else unavailable("fund value")
        if state == "lapsed":
            notes.append("The policy had lapsed.")
            return result(0, "Lapsed policy")
        base = add("Sum assured", sa) if state != "paid_up" else add(
            "Paid-up sum assured", round(sa * f.instalments_paid / f.instalments_total))
        notes.append("Any terminal bonus is not counted.")
        return result(base + add("Bonuses added so far", bonus), "Sum assured plus bonuses")

    # Surrender
    if line in ("Term", "Group"):
        notes.append("Pure protection plans normally have no surrender value.")
        return result(0, "No surrender value")
    if fund is not None:
        end = add_months(f.issued, 12 * rules["ulip_lock_in_years"])
        if claim["event_date"] < end.isoformat():
            notes.append(f"In the lock-in period: payable after {long_date(end)}, less any discontinuance charge.")
        return result(add("Fund value", fund), "Fund value")
    if line == "Pension":
        return unavailable("fund value")
    pct = surrender_factor()
    if pct is None:
        return unavailable("the product's surrender value factors")
    notes.append("Guaranteed surrender value only. The special surrender value may be higher; bonuses are not counted.")
    return result(premium_pct(pct), "Guaranteed surrender value")

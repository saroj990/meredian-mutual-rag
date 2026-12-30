"""Claim checks and benefit calculator, on hand-worked cases."""

from __future__ import annotations

import copy
import json
from datetime import date

import pytest

from claims_assistant import rules
from claims_assistant.benefits import calculate
from claims_assistant.checks import missing_documents, run_checks

from .conftest import DATA

CLAIMS = {c["claim_id"]: c for c in json.loads((DATA / "claims" / "claims.json").read_text())["claims"]}
TODAY = date(2026, 12, 25)


def claim(claim_id: str, policy: dict | None = None, **changes) -> dict:
    c = copy.deepcopy(CLAIMS[claim_id])
    c["policy"].update(policy or {})
    c.update(changes)
    return c


def results(c: dict, today: date = TODAY) -> dict[str, dict]:
    return {x["id"]: x for x in run_checks(c, today)}


@pytest.mark.parametrize("claim_id,amount", [
    ("CLM-MUM-1001", 5000000),              # term: sum assured
    ("CLM-MUM-1003", 3000000),              # in the grace period: still covered
    ("CLM-MUM-1005", 12800),                # suicide in the first year: 80% of one premium of 16,000
    ("CLM-MUM-1007", 1000000),              # rider sum assured
    ("CLM-MUM-1008", 0),                    # lapsed
    ("CLM-MUM-3001", 1236000),              # 8,00,000 + 4,36,000 bonus
    ("CLM-MUM-3002", None),                 # needs surrender factors
    ("CLM-MUM-3003", 1384000),              # fund value beats sum assured and 105% of 9,00,000
    ("CLM-MUM-3004", 331000),               # fund value, inside the lock-in
    ("CLM-MUM-3005", 450000),               # paid-up: 6/20 of 10,00,000 + 1,50,000 bonus
    ("CLM-DEL-4001", 1712000),              # pension fund value beats 105% of 12,00,000
])
def test_benefit(claim_id, amount):
    assert calculate(CLAIMS[claim_id])["amount"] == amount


def test_unknown_factors_are_named_not_guessed():
    b = calculate(CLAIMS["CLM-MUM-3002"])
    assert b["amount"] is None and "surrender value factors" in b["missing"][0]


def test_surrender_with_product_factors_deducts_the_loan(monkeypatch):
    base = rules.rules_for(None)
    monkeypatch.setattr("claims_assistant.benefits.rules_for", lambda _: {**base, "guaranteed_surrender_pct": {2: 30, 4: 50}})
    b = calculate(CLAIMS["CLM-MUM-3002"])  # 7 premiums of 64,000: 50% of 4,48,000 less a loan of 1,20,000
    assert b["amount"] == 104000


def test_premium_floor_applies_when_it_is_higher():
    c = claim("CLM-DEL-4004", {"sum_assured": 100000, "accrued_bonus": 0})
    assert calculate(c)["amount"] == round(13 * 47000 * 1.05)


@pytest.mark.parametrize("event,result", [("2026-11-28", "ok"), ("2026-12-13", "ok"), ("2026-12-14", "attention")])
def test_grace_period_ends_on_its_last_day(event, result):
    # Monthly policy from 28 January 2021 with 70 premiums paid: next due 28 November 2026, 15 days of grace.
    assert results(claim("CLM-MUM-1003", event_date=event))["in_force"]["result"] == result


def test_early_claim_boundary_and_revival():
    c = lambda d: claim("CLM-MUM-1002", event_date=d)  # issued 2025-09-10  # noqa: E731
    assert results(c("2028-09-09"))["early_claim"]["result"] == "attention"
    assert results(c("2028-09-10"))["early_claim"]["result"] == "ok"
    assert "revival" in results(CLAIMS["CLM-DEL-2001"])["early_claim"]["detail"]


def test_revival_after_the_event_is_a_lapse():
    c = claim("CLM-DEL-2001", {"revival_date": "2026-11-25"})
    assert "after the event" in results(c)["in_force"]["detail"] and calculate(c)["amount"] == 0


def test_suicide_after_the_period_pays_in_full():
    c = claim("CLM-MUM-1005", {"issue_date": "2024-04-02", "instalments_paid": 3})
    assert results(c)["suicide"]["result"] == "ok" and calculate(c)["amount"] == 5000000


def test_nominee_problems():
    assert "minor" in results(CLAIMS["CLM-DEL-2004"])["nominee"]["detail"]
    assert "90%" in results(CLAIMS["CLM-DEL-4004"])["nominee"]["detail"]
    assert results(CLAIMS["CLM-MUM-1001"])["nominee"]["result"] == "ok"


def test_missing_documents():
    assert missing_documents(CLAIMS["CLM-MUM-1001"]) == []
    assert missing_documents(CLAIMS["CLM-MUM-1002"]) == ["medical records"]  # early claim
    assert missing_documents(CLAIMS["CLM-MUM-1003"]) == ["post mortem report"]  # accident


def test_deadline():
    c = CLAIMS["CLM-MUM-1001"]  # reported 16 December 2026, 15 days
    assert results(c)["turnaround"]["result"] == "ok"
    assert "1 day overdue" in results(c, date(2027, 1, 1))["turnaround"]["detail"]
    assert results(c, date(2027, 1, 1))["turnaround"]["result"] == "attention"
    assert "45 days" in results(CLAIMS["CLM-MUM-1002"])["turnaround"]["detail"]
    assert "turnaround" not in results(CLAIMS["CLM-MUM-1004"])  # already paid


def test_every_claim_can_be_assessed():
    for c in CLAIMS.values():
        assert run_checks(c, TODAY) and calculate(c)["formula"]

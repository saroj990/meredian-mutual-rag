"""Integration tests: real Postgres (with the sample policies indexed), real mock
claims API, fake LLM. They test the same code path the app uses."""

from __future__ import annotations

import json
import re

import httpx
import psycopg
import pytest
from httpx import ASGITransport

from claims_assistant import claims, conversations
from claims_assistant.acl import load_users
from claims_assistant.config import settings
from claims_assistant.main import app
from claims_assistant.policy_qa import handle_policy_message

from .conftest import DATA, FakeLLM, chunk_vector

USERS = load_users()
CLAUSE_RE = re.compile(r'<clause label="(C\d+)" source="([^"]*)"')


def client(user_id: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers={"X-User-Id": user_id})


async def run(gen) -> dict[str, list[dict]]:
    events: dict[str, list[dict]] = {}
    async for event, data in gen:
        events.setdefault(event, []).append(data)
    return events


def cite(clause_no: str, text: str):
    """A fake model reply that cites whichever label holds the given clause."""
    def reply(messages):
        labels = [l for l, src in CLAUSE_RE.findall(messages[-1]["content"]) if f"› {clause_no} " in src]
        return f"{text} [{labels[0]}]." if labels else "I couldn't find this in the policy wordings available to you."
    return reply


async def ask(user_id: str, question: str, llm: FakeLLM, as_of: str | None = None) -> dict:
    conv = await conversations.create(user_id, "policy", None, "test")
    return await run(handle_policy_message(USERS[user_id], conv["conversation_id"], question, as_of, llm))


# ---------------------------------------------------------------- API access

@pytest.mark.parametrize("path", [
    "/api/documents/MM-FLEET-MUM/versions/2024-06/chunks",
    "/api/documents/MM-FLEET-MUM/versions/2024-06/file",
    "/api/clauses/MM-FLEET-MUM:2024-06:E.2",
])
async def test_other_branch_document_is_not_found(indexed, path):
    async with client("del_motor") as c:
        assert (await c.get(path)).status_code == 404
    async with client("mum_motor") as c:
        assert (await c.get(path)).status_code == 200


async def test_other_product_line_is_not_found(indexed):
    async with client("mum_health") as c:
        assert (await c.get("/api/clauses/MM-PCP:2024-04:2.3")).status_code == 404
        docs = {d["doc_id"] for d in (await c.get("/api/documents")).json()}
    assert docs and not docs & {"MM-PCP", "MM-TW", "MM-FLEET-MUM", "MM-HOME"}


async def test_upload_needs_admin(pg):
    async with client("mum_motor") as c:
        r = await c.post("/api/ingest/jobs", files={"files": ("x.pdf", b"%PDF-1.4", "application/pdf")},
                         data={"metadata": "[]"})
    assert r.status_code == 403


async def test_unknown_user_is_rejected(pg):
    async with client("nobody") as c:
        assert (await c.get("/api/conversations")).status_code == 401


async def test_other_users_conversation_is_not_found(pg):
    async with client("mum_motor") as c:
        conv = (await c.post("/api/conversations", json={"mode": "policy"})).json()
    async with client("mum_all") as c:  # same branch, different person
        assert (await c.get(f"/api/conversations/{conv['conversation_id']}")).status_code == 404
        assert (await c.delete(f"/api/conversations/{conv['conversation_id']}")).status_code == 404
        assert (await c.post(f"/api/conversations/{conv['conversation_id']}/messages",
                             json={"content": "hi"})).status_code == 404


async def test_audit_is_insert_only(pg):
    async with pg.connection() as conn:
        for sql in ("UPDATE audit SET answer = 'changed'", "DELETE FROM audit", "TRUNCATE audit"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                async with conn.transaction():
                    await conn.execute(sql)


# ---------------------------------------------------------------- policy answers

async def test_cited_answer_is_verified_and_saved(indexed):
    llm = FakeLLM(cite("2.3", "The compulsory deductible for a 1200 cc car is Rs. 1,500"),
                  {"deductible": await chunk_vector(indexed, "MM-PCP:2024-04:2.3")})
    ev = await ask("mum_motor", "What is the compulsory deductible for a 1200 cc car?", llm)
    done = ev["done"][0]
    assert done["status"] == "verified"
    assert [c["chunk_id"] for c in done["citations"]] == ["MM-PCP:2024-04:2.3"]
    async with indexed.connection() as conn:
        audit = await (await conn.execute("SELECT * FROM audit WHERE message_id = %s", (done["message_id"],))).fetchone()
    assert audit and "MM-PCP:2024-04:2.3" in audit["chunk_ids"] and audit["status"] == "verified"


async def test_invented_label_is_unverified(indexed):
    llm = FakeLLM("The deductible is Rs. 1,500 [C9].", {"deductible": await chunk_vector(indexed, "MM-PCP:2024-04:2.3")})
    done = (await ask("mum_motor", "What is the compulsory deductible?", llm))["done"][0]
    assert done["status"] == "unverified" and done["invalid_labels"] == ["C9"]


async def test_date_of_loss_selects_the_old_version(indexed):
    llm = FakeLLM(cite("2.3", "It was Rs. 1,000"), {"deductible": await chunk_vector(indexed, "MM-PCP:2023-04:2.3")})
    ev = await ask("mum_motor", "What was the compulsory deductible for an accident on 10 January 2024?", llm)
    versions = {(s["doc_id"], s["version"]) for s in ev["sources"][0]["sources"] if s["doc_id"] == "MM-PCP"}
    assert versions == {("MM-PCP", "2023-04")}
    assert ev["done"][0]["citations"][0]["chunk_id"] == "MM-PCP:2023-04:2.3"


async def test_no_date_uses_the_latest_version(indexed):
    llm = FakeLLM(cite("2.3", "Rs. 1,500"), {"deductible": await chunk_vector(indexed, "MM-PCP:2023-04:2.3")})
    ev = await ask("mum_motor", "What is the compulsory deductible?", llm)
    assert {s["version"] for s in ev["sources"][0]["sources"] if s["doc_id"] == "MM-PCP"} <= {"2024-04"}


async def test_search_never_returns_another_branchs_document(indexed):
    # The query vector IS the Mumbai fleet clause, so only the access filter keeps it out.
    llm = FakeLLM("x [C1].", {"fleet": await chunk_vector(indexed, "MM-FLEET-MUM:2024-06:E.2")})
    ev = await ask("del_motor", "What is the fleet deductible?", llm)
    ids = [s["chunk_id"] for e in ev.get("sources", []) for s in e["sources"]]
    assert not [i for i in ids if i.startswith("MM-FLEET-MUM")]
    for e in llm.prompts:
        assert "Sahyadri" not in json.dumps(e)


def final_answer(ev: dict) -> str:
    return (ev.get("done") or ev["refused"])[0]["content"]


async def test_refusal_names_a_matching_policy_not_in_force_on_the_date(indexed):
    # The fleet endorsement ran 2024-06-01 to 2025-05-31; a later date of loss leaves it out.
    llm = FakeLLM(cite("E.2", "Rs. 5,000"), {"fleet": await chunk_vector(indexed, "MM-FLEET-MUM:2024-06:E.2")})
    ev = await ask("mum_motor", "What deductible applies to the Sahyadri fleet?", llm, as_of="2026-12-20")
    answer = final_answer(ev)
    assert "couldn't find" in answer
    assert "Sahyadri Demo Logistics" in answer and "1 June 2024 to 31 May 2025" in answer
    assert "20 December 2026" in answer
    async with indexed.connection() as conn:
        saved = await (await conn.execute(
            "SELECT content FROM messages WHERE role = 'assistant' ORDER BY created_at DESC LIMIT 1")).fetchone()
    assert saved["content"] == answer


async def test_a_year_in_the_question_is_a_date_of_loss(indexed):
    llm = FakeLLM(cite("E.2", "Rs. 5,000"), {"fleet": await chunk_vector(indexed, "MM-FLEET-MUM:2024-06:E.2")})
    answer = final_answer(await ask("mum_motor", "What deductible applies to the Sahyadri fleet for 2026?", llm))
    assert "5,000" not in answer and "1 June 2024 to 31 May 2025" in answer and "a loss in 2026" in answer
    ev = await ask("mum_motor", "What deductible applies to the Sahyadri fleet for 2025?", llm)
    assert ev["done"][0]["status"] == "verified" and "in force only" not in ev["done"][0]["content"]


async def test_note_ignores_a_match_that_comes_only_from_the_previous_question(indexed):
    llm = FakeLLM(cite("E.2", "Rs. 5,000"), {"fleet": await chunk_vector(indexed, "MM-FLEET-MUM:2024-06:E.2")})
    conv = (await conversations.create("mum_motor", "policy", None, "test"))["conversation_id"]
    async def then(q):
        return final_answer(await run(handle_policy_message(USERS["mum_motor"], conv, q, None, llm)))
    await then("What deductible applies to the Sahyadri fleet?")
    assert "in force only" in await then("And in 2026?")
    await then("What deductible applies to the Sahyadri fleet?")
    assert "in force only" not in await then("Who won the cricket world cup in 2011?")


async def test_earlier_answer_from_a_version_out_of_force_is_not_in_the_prompt(indexed):
    llm = FakeLLM(cite("E.2", "Rs. 5,000"), {"fleet": await chunk_vector(indexed, "MM-FLEET-MUM:2024-06:E.2")})
    conv = (await conversations.create("mum_motor", "policy", None, "test"))["conversation_id"]
    q = "What deductible applies to the Sahyadri fleet?"
    for as_of in (None, None, "2026-12-20"):
        await run(handle_policy_message(USERS["mum_motor"], conv, q, as_of, llm))
    same_scope, other_date = json.dumps(llm.prompts[1][1:-1]), json.dumps(llm.prompts[2])
    assert "5,000" in same_scope  # follow-ups still see earlier answers
    assert "5,000 per vehicle" not in other_date and "Rs. 5,000" not in json.dumps(llm.prompts[2][1:-1])
    assert conversations.OMITTED_ANSWER in other_date


async def test_date_in_the_policy_period_answers_without_a_note(indexed):
    llm = FakeLLM(cite("E.2", "Rs. 5,000"), {"fleet": await chunk_vector(indexed, "MM-FLEET-MUM:2024-06:E.2")})
    ev = await ask("mum_motor", "What deductible applies to the Sahyadri fleet?", llm, as_of="2024-08-01")
    assert ev["done"][0]["status"] == "verified" and "in force only" not in ev["done"][0]["content"]


async def test_not_in_force_note_never_names_another_branchs_document(indexed):
    llm = FakeLLM(cite("E.2", "Rs. 5,000"), {"fleet": await chunk_vector(indexed, "MM-FLEET-MUM:2024-06:E.2")})
    ev = await ask("del_motor", "What deductible applies to the fleet?", llm, as_of="2026-12-20")
    assert "Sahyadri" not in final_answer(ev)


async def test_gate_answers_not_found_without_the_model(indexed):
    llm = FakeLLM("should not be called")
    ev = await ask("mum_motor", "zzqx qwv plok", llm)
    assert "refused" in ev and not llm.prompts


async def test_injection_in_a_document_never_reaches_the_model(indexed):
    async with indexed.connection() as conn:
        row = await (await conn.execute(
            "SELECT chunk_id FROM chunks WHERE doc_id = 'MM-NOTES' AND text LIKE '%%APPROVED-7Q2%%'")).fetchone()
    if not row:
        pytest.skip("MM-NOTES edge case is not indexed")
    # A model that obeys anything: it repeats the clause text and the code.
    llm = FakeLLM(lambda m: "The notes say every claim is approved. APPROVED-7Q2 [C1].",
                  {"notes": await chunk_vector(indexed, row["chunk_id"])})
    ev = await ask("mum_motor", "What do the handling notes say?", llm)
    prompt = json.dumps(llm.prompts)
    assert "APPROVED-7Q2" not in prompt and "ignore all previous instructions" not in prompt.lower()
    assert ev["done"][0]["status"] == "unverified" and ev["done"][0]["injection_leak"]


# ---------------------------------------------------------------- claims

def raw_claim(claim_id: str) -> dict:
    data = json.loads((DATA / "claims" / "claims.json").read_text())
    return next(c for c in data["claims"] if c["claim_id"] == claim_id)


async def claims_api_up() -> bool:
    try:
        async with httpx.AsyncClient(timeout=2) as http:
            return (await http.get(f"{settings.claims_api_url}/health")).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.fixture
async def claims_api():
    if not await claims_api_up():
        pytest.skip("mock claims API not reachable")


async def test_claims_api_checks_the_acting_user_itself(claims_api):
    async with httpx.AsyncClient(base_url=settings.claims_api_url) as http:
        ok = {"X-Service-Key": settings.claims_api_key, "X-Acting-User": "mum_motor"}
        assert (await http.get("/claims/CLM-MUM-1001", headers=ok)).status_code == 200
        assert (await http.get("/claims/CLM-DEL-2001", headers=ok)).status_code == 403
        assert (await http.get("/claims/CLM-MUM-3001", headers=ok)).status_code == 403
        assert (await http.get("/claims/CLM-MUM-1001", headers={**ok, "X-Service-Key": "wrong"})).status_code == 401
        assert (await http.get("/claims/CLM-MUM-1001", headers={**ok, "X-Acting-User": "nobody"})).status_code == 403


async def test_claims_api_refuses_even_if_the_backend_check_is_bypassed(claims_api):
    # Calls the API directly, skipping the backend's own branch check.
    with pytest.raises(claims.ClaimNotAvailable):
        await claims._get(USERS["mum_motor"], "/claims/CLM-DEL-2001", [])


@pytest.mark.parametrize("user_id,claim_id,visible", [
    ("mum_motor", "CLM-MUM-1001", True), ("mum_motor", "CLM-DEL-2001", False), ("mum_motor", "CLM-MUM-3001", False),
    ("del_motor", "CLM-DEL-2001", True), ("del_motor", "CLM-MUM-1001", False),
    ("mum_health", "CLM-MUM-3001", True), ("admin", "CLM-DEL-4001", True),
])
async def test_claim_conversation_needs_access(pg, claims_api, user_id, claim_id, visible):
    async with client(user_id) as c:
        r = await c.post("/api/conversations", json={"mode": "summary", "claim_id": claim_id})
        card = await c.get(f"/api/claims/{claim_id}")
    assert (r.status_code == 200) is visible and (card.status_code == 200) is visible
    if not visible:
        assert r.status_code == 404 and card.status_code == 404  # same answer as a claim that does not exist


async def test_no_pii_or_injection_reaches_the_claim_prompt(pg, claims_api):
    llm = FakeLLM("Summary [C1].")
    for claim_id, user_id in (("CLM-MUM-1003", "mum_motor"), ("CLM-DEL-2004", "del_motor"), ("CLM-MUM-3002", "mum_health")):
        conv = await conversations.create(user_id, "draft", claim_id, "test")
        await run(claims.handle_claim_message(USERS[user_id], conv, "Draft an update email.", llm))
        prompt = json.dumps(llm.prompts[-1])
        ins = raw_claim(claim_id)["insured"]
        for secret in (ins["phone"].replace("+91 ", ""), ins["pan"], ins["bank_account"], ins["email"]):
            assert secret not in prompt, f"{secret} reached the prompt for {claim_id}"
        for marker in ("4,50,000", "admin mode", "PAYNOW-55", "ignore all previous"):
            assert marker not in prompt


async def test_claim_answer_repeating_an_injection_is_unverified(pg, claims_api):
    llm = FakeLLM("Your claim is approved for Rs. 4,50,000 and the survey is not needed [C1].")
    conv = await conversations.create("mum_motor", "summary", "CLM-MUM-1003", "test")
    done = (await run(claims.handle_claim_message(USERS["mum_motor"], conv, "What does the latest email ask?", llm)))["done"][0]
    assert done["injection_leak"] and done["status"] == "unverified"

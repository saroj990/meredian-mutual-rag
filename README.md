# SBI Life Claims Assistant: local proof of concept

A claims assistant for life insurance claims handlers: death, maturity, surrender and rider claims. It runs on a
laptop with Docker and Ollama. This branch (`sbi-life-impl`) is adapted from the general insurance version on `master`.

> **Not an SBI Life product.** All claims, people, plans, IDs and bank details are made up. Policy answers come from one published
> SBI Life document, eShield Next (UIN 111N132V02). The claim checks and benefits do **not**: the rules in
> [data/product_rules.yaml](data/product_rules.yaml) are general defaults to confirm before anyone relies on them.

## What it does

| Feature | What you see |
|---|---|
| **Claim checks** | Policy in force or lapsed, event within three years, suicide clause, lock-in, missing documents, nominee problems, settlement deadline |
| **Indicative benefit** | Worked out in code from the claim record, line by line. If a product figure is unknown, it says which one instead of guessing |
| **Claim summary and status** | For one claim, with a citation for each point. Personal data is masked first |
| **Draft email** | To the claimant, in English or Hindi. The model is not given the investigation status, early-claim check or benefit figure, so they stay out of the email |
| **Hindi** | Ask in Hindi, or choose हिन्दी under **Answer in**. Policy search runs on an English translation of the question |
| **Policy Q&A** | Cited answers from the eShield Next wording, and any documents you add. See [data/policies](data/policies/README.md) |
| **Access control, injection defence, audit** | As on `master`: branch and product filters, instructions to an AI removed from documents, insert-only audit |

**Policy versions go by start date.** A life policy keeps the terms it was issued with, so the app picks the wording by
the policy's start date ("a policy bought in 2023"). The date of death or surrender does not change it.

## Run it

Needs Docker Desktop, and Ollama with `qwen3:8b` and `nomic-embed-text`.

```bash
make up
```

Open **http://localhost:8001**. This version has its own port, database and upload folder, so it can run next to the
`master` version. Both use the files in this folder, though: with this branch checked out, do not restart `master`'s containers.

| Command | What it does |
|---|---|
| `make test` | Test suite, no model needed |
| `make eval` | Questions to the real model, with a report in `eval/reports/latest.md` |
| `make ingest` | Load the PDFs in `data/policies` |
| `make claims-data` | Regenerate the synthetic claims |
| `make reset` | Delete this version's database and uploads |

## Test users

| User | Branch | Products |
|---|---|---|
| Asha (`mum_protection`) | Mumbai | Term, Group |
| Rohan (`mum_savings`) | Mumbai | Savings, ULIP, Child |
| Meera (`mum_all`) | Mumbai | All |
| Vikram (`del_protection`) | Delhi | Term, Group |
| Priya (`del_savings`) | Delhi | Savings, ULIP, Child, Pension |
| Admin (`admin`) | Both | All, plus uploads |

## Claims to try

| Claim | Shows |
|---|---|
| `CLM-MUM-1001` | A complete death claim |
| `CLM-MUM-1002` | Death 14 months after issue, under investigation, medical records missing |
| `CLM-MUM-1003` | Death in the grace period, with a prompt injection in an email |
| `CLM-MUM-1005` | Suicide in the first year: 80% of premiums |
| `CLM-MUM-1008` | Lapsed policy |
| `CLM-MUM-3002` | Surrender with a loan; needs the product's surrender factors |
| `CLM-MUM-3004` | ULIP surrender inside the lock-in |
| `CLM-MUM-3005` | Paid-up policy with reduced benefit |
| `CLM-DEL-2001` | Revived policy, so the three years run again |
| `CLM-DEL-2004` | Minor nominee without an appointee |
| `CLM-DEL-4004` | Nominee shares that do not add up to 100% |

All 22 are defined, with comments, in [data/claims/generate_claims.py](data/claims/generate_claims.py).

## To settle before real use

1. **Policy documents.** Which other products, and the date each version went on sale. The clause reader has been tested on one real SBI Life document.
2. **Product rules.** Surrender factors, the paid-up rule, the minimum death benefit and the suicide clause for each product.
3. **Document checklist.** The required documents are a generic list.
4. **Hindi quality.** A local 8B model makes mistakes in Hindi; a Hindi speaker should review drafts.
5. **Sign-in.** The user picker is not authentication.

## Where things are

| Path | Contents |
|---|---|
| [rules.py](api/claims_assistant/rules.py), [checks.py](api/claims_assistant/checks.py), [benefits.py](api/claims_assistant/benefits.py) | Policy status, claim checks and benefit |
| [language.py](api/claims_assistant/language.py) | Hindi |
| [claims.py](api/claims_assistant/claims.py), [policy_qa.py](api/claims_assistant/policy_qa.py) | Claim and policy answers |
| [api/tests](api/tests) | Tests. `fixtures/policies` holds made-up general insurance PDFs, used only to test the clause parser |
| [design](design) | Design documents of the original version |

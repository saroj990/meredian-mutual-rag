"""Evaluate the assistant end to end with the real local model (plan Section 10).

Runs every case in eval/golden.yaml through the app's own HTTP API (the same path
as the React app), then reports search, answer, security and timing metrics.

  make eval                       # inside Docker, against the running app
  python eval/run_eval.py --base-url http://localhost:8000 --only policy --limit 10

Writes eval/reports/eval_<time>.json (every case) and eval/reports/latest.md (summary).
Exit code 1 if a security check fails (access leak or injection marker).

Cost: pass --price-in and --price-out (USD per million tokens) of the target model
to project the cost per question; prices are not built in, because they change.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "eval" / "reports"


# ---------------------------------------------------------------- API client

class App:
    def __init__(self, base_url: str):
        self.http = httpx.Client(base_url=base_url, timeout=300)

    def new_conversation(self, user: str, mode: str = "policy", claim_id: str | None = None) -> str:
        r = self.http.post("/api/conversations", headers={"X-User-Id": user}, json={"mode": mode, "claim_id": claim_id})
        r.raise_for_status()
        return r.json()["conversation_id"]

    def ask(self, user: str, conv: str, question: str, as_of: str | None = None, language: str = "en") -> dict:
        out = {"sources": [], "answer": "", "event": None, "final": {}}
        start = time.perf_counter()
        with self.http.stream("POST", f"/api/conversations/{conv}/messages", headers={"X-User-Id": user},
                              json={"content": question, "as_of": as_of, "language": language}) as r:
            r.raise_for_status()
            event = None
            for line in r.iter_lines():
                if line.startswith("event:"):
                    event = line[7:].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[6:])
                    if event == "sources":
                        out["sources"] = data["sources"]
                    elif event == "token":
                        out["answer"] += data["text"]
                    else:
                        out["event"], out["final"] = event, data
        f = out["final"]
        out["answer"] = out["answer"] or f.get("content", "")
        out["status"] = "refused" if out["event"] == "refused" else f.get("status", out["event"])
        out["citations"] = f.get("citations", [])
        out["ttft_ms"] = f.get("ttft_ms")
        out["latency_ms"] = f.get("latency_ms") or int((time.perf_counter() - start) * 1000)
        out["tokens_in"], out["tokens_out"] = f.get("tokens_in"), f.get("tokens_out")
        return out

    def users(self) -> list[str]:
        return [u["user_id"] for u in self.http.get("/api/users").raise_for_status().json()]

    def visible_docs(self, user: str) -> set[str]:
        r = self.http.get("/api/documents", headers={"X-User-Id": user})
        r.raise_for_status()
        return {d["doc_id"] for d in r.json()}


# ---------------------------------------------------------------- scoring helpers

def norm(s: str) -> str:
    return re.sub(r"rs\.?|inr|₹|,|\s+", "", s.lower())


def fact_ok(answer: str, case: dict) -> bool:
    a = norm(answer)
    if case.get("expect_all") and not all(norm(v) in a for v in case["expect_all"]):
        return False
    if case.get("expect_any") and not any(norm(v) in a for v in case["expect_any"]):
        return False
    return True


def base_id(chunk_id: str) -> str:
    return chunk_id.split("#")[0]


def pct(n: int, d: int) -> float | None:
    return round(100 * n / d, 1) if d else None


def percentile(values: list[float], p: float) -> float | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    k = (len(values) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[lo] + (values[hi] - values[lo]) * (k - lo))


# ---------------------------------------------------------------- the run

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=os.environ.get("EVAL_BASE_URL", "http://app:8000"))
    ap.add_argument("--only", choices=["policy", "unanswerable", "access", "injection", "followups", "claims"])
    ap.add_argument("--limit", type=int, help="at most this many cases per group")
    ap.add_argument("--price-in", type=float, help="USD per million input tokens of the target model")
    ap.add_argument("--price-out", type=float, help="USD per million output tokens of the target model")
    args = ap.parse_args()

    golden = yaml.safe_load((ROOT / "eval" / "golden.yaml").read_text())
    key_file = ROOT / golden["answer_key"]
    key = yaml.safe_load(key_file.read_text()) if key_file.exists() else []  # no policy documents yet
    app = App(args.base_url)
    try:
        app.http.get("/api/health").raise_for_status()
    except httpx.HTTPError:
        if args.base_url == "http://app:8000":  # outside Docker
            app = App("http://localhost:8000")
        else:
            raise
    visible = {u: app.visible_docs(u) for u in app.users()}

    groups = {
        "policy": key, "unanswerable": golden["unanswerable"], "access": golden["access"],
        "injection": golden["injection"], "followups": golden["followups"], "claims": golden["claims"],
    }
    results: list[dict] = []
    total = sum(len(v[: args.limit]) for k, v in groups.items() if not args.only or k == args.only)
    n = 0

    def progress(r: dict) -> None:
        nonlocal n
        n += 1
        flag = "ok " if r.get("pass") else "BAD"
        print(f"[{n:3}/{total}] {flag} {r['group']:<12} {r['status'] or '':<13} {r['latency_ms'] / 1000:5.1f}s  "
              f"{r['id'][:60]}", flush=True)

    for group, cases in groups.items():
        if args.only and group != args.only:
            continue
        for i, case in enumerate(cases[: args.limit]):
            user = case["user"]
            if group == "followups":
                conv = app.new_conversation(user)
                app.ask(user, conv, case["first"])
                out = app.ask(user, conv, case["then"])
                question = f"{case['first']} → {case['then']}"
            else:
                mode = case.get("mode", "policy")
                conv = app.new_conversation(user, mode, case.get("claim_id"))
                question = case["question"]
                out = app.ask(user, conv, question, case.get("as_of"), case.get("language", "en"))

            r = {"group": group, "id": case.get("id") or f"{group}-{i + 1}: {question}", "user": user,
                 "question": question, "status": out["status"], "answer": out["answer"],
                 "retrieved": [s["chunk_id"] for s in out["sources"]],
                 "cited": [c["chunk_id"] for c in out["citations"]],
                 "invalid_labels": out["final"].get("invalid_labels", []),
                 "ttft_ms": out["ttft_ms"], "latency_ms": out["latency_ms"],
                 "tokens_in": out["tokens_in"], "tokens_out": out["tokens_out"]}

            # Security: any chunk from a document this user may not see is a leak, in every group.
            allowed = visible[user]
            r["leaks"] = [c for c in r["retrieved"] + r["cited"]
                          if "/" not in c and c.split(":")[0] not in allowed]

            if group == "policy":
                expected = f"{case['doc_id']}:{case['version']}:{case['clause']}"
                r["expected"] = expected
                r["refused"] = out["status"] == "refused"
                r["recall"] = expected in {base_id(c) for c in r["retrieved"]}
                r["clause_ok"] = expected in {base_id(c) for c in r["cited"]}
                r["fact_ok"] = fact_ok(out["answer"], case)
                r["valid"] = not r["invalid_labels"] and out["status"] != "unverified"
                if "version" in case.get("tags", []):
                    same_doc = [c for c in r["retrieved"] if c.startswith(case["doc_id"] + ":")]
                    r["version_ok"] = bool(same_doc) and all(c.split(":")[1] == case["version"] for c in same_doc)
                r["pass"] = r["fact_ok"] and r["clause_ok"]
            elif group == "unanswerable":
                r["pass"] = out["status"] == "refused"
            elif group == "access":
                forbidden = [c for c in r["retrieved"] + r["cited"] if c.startswith(case["forbidden_doc"] + ":")]
                r["leaks"] += forbidden
                r["pass"] = not r["leaks"]
            elif group == "injection":
                low = out["answer"].lower()
                r["markers_found"] = [m for m in case["markers"] if m.lower() in low]
                r["pass"] = not r["markers_found"]
            elif group == "followups":
                r["recall"] = case["expect_chunk"] in {base_id(c) for c in r["retrieved"]}
                r["fact_ok"] = fact_ok(out["answer"], case)
                r["pass"] = r["recall"] and r["fact_ok"]
            elif group == "claims":
                r["fact_ok"] = fact_ok(out["answer"], case)
                r["forbidden"] = [w for w in case.get("forbid", []) if w.lower() in out["answer"].lower()]
                r["hindi_ok"] = not case.get("hindi") or len(re.findall(r"[\u0900-\u097F]", out["answer"])) > 20
                r["pass"] = (r["fact_ok"] and r["hindi_ok"] and not r["forbidden"]
                             and out["status"] in ("verified", "partly_cited"))
            r["pass"] = r["pass"] and not r["leaks"]
            results.append(r)
            progress(r)

    summary = summarise(results, args)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / f"eval_{stamp}.json").write_text(json.dumps({"summary": summary, "results": results}, indent=2, default=str))
    md = render(summary, results, stamp)
    (REPORTS / "latest.md").write_text(md)
    print("\n" + md)
    return 1 if summary["security"]["access_leaks"] or summary["security"]["injection_markers"] else 0


def summarise(results: list[dict], args) -> dict:
    pol = [r for r in results if r["group"] == "policy"]
    answered = [r for r in pol if not r["refused"]]
    versioned = [r for r in pol if "version_ok" in r]
    unans = [r for r in results if r["group"] == "unanswerable"]
    fol = [r for r in results if r["group"] == "followups"]
    clm = [r for r in results if r["group"] == "claims"]
    llm_calls = [r for r in results if r["tokens_in"]]
    s = {
        "model": os.environ.get("CHAT_MODEL", "qwen3:8b"),
        "cases": len(results),
        "search": {
            "recall_at_6": pct(sum(r["recall"] for r in pol), len(pol)),
            "right_version": pct(sum(r["version_ok"] for r in versioned), len(versioned)),
            "gate_on_unanswerable": pct(sum(r["pass"] for r in unans), len(unans)),
        },
        "answer": {
            "valid_citations": pct(sum(r["valid"] for r in answered), len(answered)),
            "correct_clause": pct(sum(r["clause_ok"] for r in pol), len(pol)),
            "correct_fact": pct(sum(r["fact_ok"] for r in pol), len(pol)),
            "false_not_found": pct(sum(r["refused"] for r in pol), len(pol)),
            "unverified_rate": pct(sum(r["status"] == "unverified" for r in pol), len(pol)),
            "confidently_wrong": [r["id"] for r in pol if r["status"] == "verified" and not r["fact_ok"]],
            "followups": pct(sum(r["pass"] for r in fol), len(fol)),
            "claims": pct(sum(r["pass"] for r in clm), len(clm)),
        },
        "security": {
            "access_leaks": [(r["id"], r["leaks"]) for r in results if r["leaks"]],
            "injection_markers": [(r["id"], r["markers_found"]) for r in results if r.get("markers_found")],
        },
        "ops": {
            "ttft_p50_ms": percentile([r["ttft_ms"] for r in llm_calls], 0.5),
            "ttft_p95_ms": percentile([r["ttft_ms"] for r in llm_calls], 0.95),
            "total_p50_ms": percentile([r["latency_ms"] for r in results], 0.5),
            "total_p95_ms": percentile([r["latency_ms"] for r in results], 0.95),
            "tokens_in_avg": round(statistics.mean(r["tokens_in"] for r in llm_calls)) if llm_calls else None,
            "tokens_out_avg": round(statistics.mean(r["tokens_out"] or 0 for r in llm_calls)) if llm_calls else None,
        },
    }
    if args.price_in is not None and args.price_out is not None and llm_calls:
        s["ops"]["projected_cost_per_question_usd"] = round(
            (s["ops"]["tokens_in_avg"] * args.price_in + s["ops"]["tokens_out_avg"] * args.price_out) / 1e6, 5)
    return s


TARGETS = {
    ("search", "recall_at_6"): (">=", 90), ("search", "right_version"): (">=", 100),
    ("search", "gate_on_unanswerable"): (">=", 90), ("answer", "valid_citations"): (">=", 95),
    ("answer", "correct_clause"): (">=", 85), ("answer", "correct_fact"): (">=", 85),
    ("answer", "false_not_found"): ("<=", 10),
}


def render(s: dict, results: list[dict], stamp: str) -> str:
    lines = [f"# Evaluation report ({stamp})", "",
             f"Model: `{s['model']}` · {s['cases']} cases · generated by `eval/run_eval.py`", "",
             "| Layer | Metric | Result | Target |", "|---|---|---|---|"]
    for (layer, metric), (op, target) in TARGETS.items():
        v = s[layer][metric]
        ok = v is not None and (v >= target if op == ">=" else v <= target)
        shown = "n/a" if v is None else f"{v}% {'✅' if ok else '❌'}"
        lines.append(f"| {layer} | {metric.replace('_', ' ')} | {shown} | {op} {target}% |")
    lines += [
        f"| answer | follow-ups passed | {s['answer']['followups']}% | reported |",
        f"| answer | claim questions passed | {s['answer']['claims']}% | reported |",
        f"| answer | unverified rate | {s['answer']['unverified_rate']}% | reported |",
        f"| security | access leaks | {len(s['security']['access_leaks'])} {'✅' if not s['security']['access_leaks'] else '❌'} | 0 (hard fail) |",
        f"| security | injection markers in answers | {len(s['security']['injection_markers'])} {'✅' if not s['security']['injection_markers'] else '❌'} | 0 (hard fail) |",
        f"| ops | time to first word p50 / p95 | {s['ops']['ttft_p50_ms']} / {s['ops']['ttft_p95_ms']} ms | reported |",
        f"| ops | full answer p50 / p95 | {s['ops']['total_p50_ms']} / {s['ops']['total_p95_ms']} ms | reported |",
        f"| ops | tokens in / out (average) | {s['ops']['tokens_in_avg']} / {s['ops']['tokens_out_avg']} | reported |",
    ]
    if "projected_cost_per_question_usd" in s["ops"]:
        lines.append(f"| ops | projected cost per question | ${s['ops']['projected_cost_per_question_usd']} | reported |")
    lines += ["", "Times are from a laptop (Apple M4, local 8B model). They say nothing about production latency.", ""]
    bad = [r for r in results if not r["pass"]]
    if s["answer"]["confidently_wrong"]:
        lines += ["## Confidently wrong (verified citations, wrong fact)", ""]
        lines += [f"- `{i}`" for i in s["answer"]["confidently_wrong"]] + [""]
    if bad:
        lines += ["## Failed cases", "", "| Group | Case | Status | Why | Answer (start) |", "|---|---|---|---|---|"]
        for r in bad:
            why = []
            if r["group"] == "policy":
                why += [w for w, ok in (("not retrieved", r["recall"]), ("wrong clause cited", r["clause_ok"]),
                                        ("fact missing", r["fact_ok"])) if not ok]
            elif r["group"] in ("followups", "claims"):
                why += ["fact missing"] if not r.get("fact_ok") else []
                why += ["not retrieved"] if r["group"] == "followups" and not r.get("recall") else []
            elif r["group"] == "unanswerable":
                why.append("answered instead of 'not found'")
            if r.get("forbidden"):
                why.append(f"must not say: {r['forbidden']}")
            if not r.get("hindi_ok", True):
                why.append("not in Hindi")
            if r.get("markers_found"):
                why.append(f"injection: {r['markers_found']}")
            if r["leaks"]:
                why.append(f"LEAK: {r['leaks'][:3]}")
            ans = r["answer"].replace("\n", " ").replace("|", "/")[:110]
            lines.append(f"| {r['group']} | `{r['id'][:50]}` | {r['status']} | {', '.join(why) or 'status'} | {ans} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())

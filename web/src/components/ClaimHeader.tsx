import type { ClaimCard } from "../types";

const inr = (n: number) => (n < 0 ? "− " : "") + "Rs. " + Math.abs(n).toLocaleString("en-IN");
const EVENT: Record<string, string> = { Death: "Date of death", Maturity: "Maturity date", Surrender: "Surrender request", Rider: "Date of event" };
const ICON = { ok: "✓", attention: "!", info: "i" };
const RESULT = { ok: "OK", attention: "Needs attention", info: "Information" };

/** The claim, the checks worked out from its record, and the indicative benefit. */
export default function ClaimHeader({ card }: { card: ClaimCard }) {
  const { checks, benefit } = card.assessment;
  const attention = checks.filter((c) => c.result === "attention").length;
  return (
    <>
      <div className="claim-card">
        <div><span className="muted small">Claim</span><strong>{card.claim_id}</strong></div>
        <div><span className="muted small">Type</span><strong>{card.claim_type}</strong></div>
        <div><span className="muted small">Status</span><strong>{card.status}</strong></div>
        <div><span className="muted small">Life assured</span>{card.life_assured}</div>
        {card.claimant !== card.life_assured && <div><span className="muted small">Claimant</span>{card.claimant}</div>}
        <div><span className="muted small">Plan</span>{card.policy.plan} · {card.branch}</div>
        <div><span className="muted small">Policy issued</span>{card.policy.issue_date}</div>
        <div><span className="muted small">{EVENT[card.claim_type] ?? "Event date"}</span>{card.event_date}</div>
        <div><span className="muted small">Claimed / approved / paid</span>
          {inr(card.amount_claimed)} / {card.amount_approved ? inr(card.amount_approved) : "–"} / {inr(card.paid)}</div>
      </div>
      <details className="assessment">
        <summary>
          <strong>Claim checks</strong>
          <span className={`pill ${attention ? "warn" : ""}`}>{attention ? `${attention} need${attention === 1 ? "s" : ""} attention` : "all OK"}</span>
          <span className="benefit-total">Indicative benefit: <strong>{benefit.amount === null ? "not calculated" : inr(benefit.amount)}</strong></span>
        </summary>
        <div className="assessment-body">
          <ul className="checks">
            {checks.map((c) => (
              <li key={c.id}>
                <span className={`check-icon ${c.result}`} role="img" aria-label={RESULT[c.result]}>{ICON[c.result]}</span>
                <span><strong>{c.title}.</strong> {c.detail} <span className="muted small">{c.basis}</span></span>
              </li>
            ))}
          </ul>
          <div className="benefit">
            <strong>{benefit.formula}</strong>
            {benefit.lines.map((l) => <div key={l.label} className="benefit-line"><span>{l.label}</span><span>{inr(l.amount)}</span></div>)}
            {benefit.missing.length > 0 && <p className="small missing">Still needed: {benefit.missing.join("; ")}.</p>}
            {benefit.notes.map((n) => <p key={n} className="small muted">{n}</p>)}
            <p className="small muted">For the handler only. This is not an approved amount.</p>
          </div>
        </div>
      </details>
    </>
  );
}

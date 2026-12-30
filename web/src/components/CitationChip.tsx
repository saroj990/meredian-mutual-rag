import { useEffect, useRef, useState } from "react";
import { api, apiText, openPdf } from "../api";
import type { Source } from "../types";

type Clause = { breadcrumb: string; text: string; page_start: number; effective_from: string; effective_to: string | null };

/** A numbered citation. Click to see the clause text, its page, and open the PDF there. */
export default function CitationChip({ n, source, invalid }: { n: number | string; source?: Source; invalid?: boolean }) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState({ left: 0, top: 0 });
  const [clause, setClause] = useState<Clause | null>(null);
  const [error, setError] = useState<string | null>(null);
  const ref = useRef<HTMLSpanElement>(null);
  const isClaim = source?.kind === "claim_record" || source?.kind === "claim_document" || source?.kind === "claim_checks";

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  useEffect(() => {
    if (open && source && !clause) {
      if (isClaim) {
        apiText(`/api/claims/${source.claim_id}/documents/${source.doc_id}`)
          .then((text) => setClause({ breadcrumb: source.breadcrumb, text, page_start: 0, effective_from: "", effective_to: null }))
          .catch((e) => setError(e.message));
      } else {
        api<Clause>(`/api/clauses/${encodeURIComponent(source.chunk_id)}`).then(setClause).catch((e) => setError(e.message));
      }
    }
  }, [open, source, clause]);

  if (invalid || !source) {
    return <span className="chip invalid" title="This label does not match any clause that was retrieved">?</span>;
  }
  return (
    <span ref={ref} style={{ position: "relative" }}>
      <button className="chip" title={source.breadcrumb} onClick={(e) => {
        // Fixed position from the chip, kept inside the window (the answer area scrolls and clips).
        const r = e.currentTarget.getBoundingClientRect();
        const width = Math.min(420, window.innerWidth - 24);
        const below = window.innerHeight - r.bottom > 340;
        setPos({ left: Math.max(12, Math.min(r.left, window.innerWidth - width - 12)), top: below ? r.bottom + 6 : Math.max(12, r.top - 326) });
        setOpen((o) => !o);
      }}>{n}</button>
      {open && (
        <span className="popover" role="dialog" style={pos}>
          <div className="crumb">{source.breadcrumb}</div>
          <div className="small muted">
            {isClaim
              ? source.kind === "claim_record" ? "From the claims system" : source.kind === "claim_checks" ? "Calculated from the claim record" : "Claim document (from the customer or a third party; masked)"
              : <>Version {source.version} · page {source.page}
                  {clause && ` · sold ${clause.effective_from} to ${clause.effective_to ?? "now"}`}</>}
          </div>
          {!!source.instructions_removed && (
            <div className="small" style={{ color: "var(--amber)" }}>
              This document contained text addressed to an AI. It was removed before the model saw it.
            </div>
          )}
          {error && <div className="small" style={{ color: "var(--red)" }}>{error}</div>}
          <div className="clause-text">{clause ? clause.text : "Loading…"}</div>
          {!isClaim && (
            <button className="secondary" onClick={() => openPdf(source.doc_id, source.version, source.page ?? 1)}>
              Open PDF at page {source.page}
            </button>
          )}
        </span>
      )}
    </span>
  );
}

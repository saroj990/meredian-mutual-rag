import { useEffect, useState } from "react";
import { api } from "../api";
import type { IngestItem, IngestJob, Stage } from "../types";

const STEPS: { stage: Stage; label: string }[] = [
  { stage: "validating", label: "Checked" },
  { stage: "extracting", label: "Text" },
  { stage: "clauses", label: "Clauses" },
  { stage: "embedding", label: "Embeddings" },
  { stage: "indexing", label: "Indexing" },
];
const ORDER: Stage[] = ["waiting", "validating", "extracting", "clauses", "embedding", "indexing", "ready"];
const TERMINAL: Stage[] = ["ready", "failed", "skipped", "interrupted"];

/** Polls the job every second until every document is finished. Progress lives in
 * Postgres, so a refresh or a later visit shows the same state. */
export default function JobProgress({ jobId, onDone, onViewChunks }: {
  jobId: string;
  onDone: () => void;
  onViewChunks: (docId: string, version: string) => void;
}) {
  const [job, setJob] = useState<IngestJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pollKey, setPollKey] = useState(0); // bumped after a Retry, to poll again

  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;
    async function tick() {
      try {
        const j = await api<IngestJob>(`/api/ingest/jobs/${jobId}`);
        if (stopped) return;
        setJob(j);
        setError(null);
        if (j.status === "done") {
          onDone();
          return;
        }
      } catch (e: any) {
        if (!stopped) setError(e.message);
      }
      timer = window.setTimeout(tick, 1000);
    }
    tick();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, pollKey]);

  async function retry(itemId: string) {
    try {
      setJob(await api<IngestJob>(`/api/ingest/items/${itemId}/retry`, { method: "POST" }));
      setPollKey((k) => k + 1);
    } catch (e: any) {
      setError(e.message);
    }
  }

  if (!job) return <div className="card muted">Loading progress…</div>;
  const s = job.summary;
  return (
    <div className="card">
      <div className="job-summary">
        <strong>
          {s.ready} of {s.total} document{s.total > 1 ? "s" : ""} ready
          {s.failed > 0 && ` · ${s.failed} failed`}
          {s.skipped > 0 && ` · ${s.skipped} skipped`}
        </strong>
        <div className={`bar ${job.status === "done" ? "done" : ""}`}><div style={{ width: `${s.progress_pct}%` }} /></div>
        <span className="muted small">{s.progress_pct}%</span>
      </div>
      {error && <div className="banner error">{error}</div>}
      {job.items.map((it) => (
        <ItemRow key={it.item_id} item={it} onRetry={() => retry(it.item_id)} onViewChunks={onViewChunks} />
      ))}
    </div>
  );
}

function ItemRow({ item, onRetry, onViewChunks }: {
  item: IngestItem;
  onRetry: () => void;
  onViewChunks: (docId: string, version: string) => void;
}) {
  const st = item.stage;
  const name = item.metadata?.title ? `${item.metadata.title} · v${item.version}` : item.filename;
  const totalMs = Object.values(item.stage_timings ?? {}).reduce((a, b) => a + b, 0);
  const warn = st === "ready" && item.warnings?.length > 0;

  let icon = "·", iconClass = "";
  if (st === "ready") [icon, iconClass] = warn ? ["⚠", "warn"] : ["✓", "ready"];
  else if (st === "failed" || st === "interrupted") [icon, iconClass] = ["✗", "failed"];
  else if (st === "skipped") [icon, iconClass] = ["↷", "warn"];
  else if (st !== "waiting") icon = "⟳";

  let state = "";
  switch (st) {
    case "waiting": state = "Waiting"; break;
    case "validating": state = "Checking the file"; break;
    case "extracting": state = `Extracting text: page ${item.pages_done} of ${item.pages_total}`; break;
    case "clauses": state = `${item.clauses_found} clauses found`; break;
    case "embedding": state = `Creating embeddings ${item.chunks_embedded} of ${item.chunks_total}`; break;
    case "indexing": state = "Indexing"; break;
    case "ready": state = `Ready · ${item.clauses_found} clauses · ${(totalMs / 1000).toFixed(1)} s`; break;
    case "failed": state = "Failed"; break;
    case "interrupted": state = "Interrupted"; break;
    case "skipped": state = "Skipped"; break;
  }

  const failedAt = st === "failed" || st === "interrupted" ? failedStep(item) : null;
  return (
    <div className="item">
      <div className="item-head">
        <span className={`icon ${iconClass}`}>{icon}</span>
        <span className="name">{name}</span>
        <span className="state">{state}</span>
        {st === "ready" && (
          <button className="secondary" onClick={() => onViewChunks(item.doc_id, item.version)}>View chunks</button>
        )}
        {(st === "failed" || st === "interrupted") && <button className="secondary" onClick={onRetry}>Retry</button>}
      </div>
      {!TERMINAL.includes(st) && st !== "waiting" && (
        <>
          <div className="stepper">
            {STEPS.map((step) => {
              const cur = ORDER.indexOf(st), me = ORDER.indexOf(step.stage);
              const cls = me < cur ? "done" : me === cur ? "current" : "";
              return <span key={step.stage} className={`step ${cls}`}>{me < cur ? "✓ " : ""}{step.label}</span>;
            })}
          </div>
          <div className="bar"><div style={{ width: `${item.progress_pct}%` }} /></div>
        </>
      )}
      {failedAt && (
        <div className="stepper">
          {STEPS.map((step) => {
            const me = ORDER.indexOf(step.stage), at = ORDER.indexOf(failedAt);
            const cls = me < at ? "done" : me === at ? "error" : "";
            return <span key={step.stage} className={`step ${cls}`}>{step.label}</span>;
          })}
        </div>
      )}
      {item.error && <div className="detail" style={{ color: st === "skipped" ? "var(--amber)" : "var(--red)" }}>{item.error}</div>}
      {warn && <div className="detail" style={{ color: "var(--amber)" }}>Ready with a warning: {item.warnings.join(" ")}</div>}
      <div className="detail muted">{item.filename}</div>
    </div>
  );
}

function failedStep(item: IngestItem): Stage {
  const done = Object.keys(item.stage_timings ?? {}) as Stage[];
  const next = STEPS.find((s) => !done.includes(s.stage));
  return next?.stage ?? "validating";
}

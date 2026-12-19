import { useCallback, useEffect, useState } from "react";
import { api, openPdf } from "../api";
import type { ChunkRow, IngestJob, PolicyDocument } from "../types";
import JobProgress from "./JobProgress";
import UploadForm from "./UploadForm";

type RecentJob = { job_id: string; created_at: string; status: string; total: number; ready: number; failed: number };

export default function DocumentsPage() {
  const [jobId, setJobId] = useState<string | null>(localStorage.getItem("lastJobId"));
  const [docs, setDocs] = useState<PolicyDocument[]>([]);
  const [recent, setRecent] = useState<RecentJob[]>([]);
  const [viewing, setViewing] = useState<{ docId: string; version: string } | null>(null);

  const refresh = useCallback(() => {
    api<PolicyDocument[]>("/api/documents").then(setDocs).catch(() => {});
    api<RecentJob[]>("/api/ingest/jobs").then(setRecent).catch(() => {});
  }, []);
  useEffect(refresh, [refresh]);

  function started(job: IngestJob) {
    localStorage.setItem("lastJobId", job.job_id);
    setJobId(job.job_id);
  }

  return (
    <div className="documents">
      <UploadForm onStarted={started} />

      {jobId && (
        <>
          <h2>Processing</h2>
          <JobProgress key={jobId} jobId={jobId} onDone={refresh}
            onViewChunks={(docId, version) => setViewing({ docId, version })} />
        </>
      )}
      {recent.length > 1 && (
        <p className="small muted">
          Earlier uploads:{" "}
          {recent.filter((r) => r.job_id !== jobId).slice(0, 5).map((r) => (
            <button key={r.job_id} className="link small" style={{ marginRight: 10 }}
              onClick={() => { localStorage.setItem("lastJobId", r.job_id); setJobId(r.job_id); }}>
              {new Date(r.created_at).toLocaleString()} ({r.ready}/{r.total} ready)
            </button>
          ))}
        </p>
      )}

      <h2>Document library</h2>
      <div className="card">
        {docs.length === 0 ? (
          <p className="muted">No documents yet. Upload the sample policies from data/sample_policies.</p>
        ) : (
          <table className="grid">
            <thead>
              <tr>
                <th>Document</th><th>Version</th><th>Product</th><th>Branch</th><th>Effective</th>
                <th>Clauses</th><th>Indexed</th><th></th>
              </tr>
            </thead>
            <tbody>
              {docs.map((d) => (
                <tr key={`${d.doc_id}:${d.version}`}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{d.title}</div>
                    <div className="small muted">{d.doc_id} · {d.uin || "no UIN"}</div>
                  </td>
                  <td>{d.version}</td>
                  <td>{d.product_line}</td>
                  <td>{d.branch === "ALL" ? "All" : <span className="pill">{d.branch} only</span>}</td>
                  <td className="small">{d.effective_from} → {d.effective_to || "current"}</td>
                  <td>
                    {d.chunk_count}
                    {d.parse_mode === "fallback" && <span title="Few clause numbers found" style={{ color: "var(--amber)" }}> ⚠</span>}
                  </td>
                  <td className="small muted">{new Date(d.ingested_at).toLocaleString()}</td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    <button className="secondary" onClick={() => setViewing({ docId: d.doc_id, version: d.version })}>View chunks</button>{" "}
                    <button className="secondary" onClick={() => openPdf(d.doc_id, d.version)}>PDF</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {viewing && <ChunkViewer {...viewing} onClose={() => setViewing(null)} />}
    </div>
  );
}

function ChunkViewer({ docId, version, onClose }: { docId: string; version: string; onClose: () => void }) {
  const [data, setData] = useState<{ document: PolicyDocument; chunks: ChunkRow[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<{ document: PolicyDocument; chunks: ChunkRow[] }>(
      `/api/documents/${encodeURIComponent(docId)}/versions/${encodeURIComponent(version)}/chunks`,
    ).then(setData).catch((e) => setError(e.message));
  }, [docId, version]);

  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside className="drawer">
        <div className="drawer-head">
          <h3>{data ? `${data.document.title} · v${version}` : docId} </h3>
          <button className="link" onClick={onClose}>Close ✕</button>
        </div>
        <div className="drawer-body">
          {error && <div className="banner error">{error}</div>}
          {data && <p className="small muted">{data.chunks.length} chunks. Each one is a clause, or the text under a heading.</p>}
          {data?.chunks.map((c) => (
            <div key={c.chunk_id} className="chunk">
              <div className="crumb">{c.breadcrumb}</div>
              <div className="small muted">
                {c.chunk_id} · page {c.page_start}{c.page_end !== c.page_start ? `–${c.page_end}` : ""}{" · "}
                <button className="link small" onClick={() => openPdf(docId, version, c.page_start)}>open page</button>
              </div>
              <div className="text">{c.text}</div>
            </div>
          ))}
        </div>
      </aside>
    </>
  );
}

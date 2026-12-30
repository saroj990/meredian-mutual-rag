import { useState } from "react";
import { useDropzone } from "react-dropzone";
import { api, ApiError } from "../api";
import type { DocMeta, IngestJob } from "../types";

const MAX_FILES = 10;
const PRODUCT_LINES = ["Term", "Savings", "ULIP", "Pension", "Child", "Group"];
const BRANCHES = ["ALL", "MUM", "DEL"];

type Row = {
  file: File;
  meta: DocMeta;
  replace: boolean;
  exists: boolean;
  note: string | null; // problem found when the file was inspected
  prefilled: boolean;
};

type Inspect = {
  valid: boolean;
  reason?: string;
  has_text?: boolean;
  from_properties?: boolean;
  exists: boolean;
  metadata: DocMeta;
};

export default function UploadForm({ onStarted }: { onStarted: (job: IngestJob) => void }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function addFiles(files: File[]) {
    setError(null);
    const room = MAX_FILES - rows.length;
    if (files.length > room) setError(`At most ${MAX_FILES} files per upload: ${files.length - room} not added.`);
    const added = await Promise.all(
      files.slice(0, room).map(async (file): Promise<Row> => {
        const form = new FormData();
        form.append("file", file);
        try {
          const r = await api<Inspect>("/api/ingest/inspect", { method: "POST", body: form });
          let note = r.valid ? null : r.reason ?? "Not a valid PDF";
          if (r.valid && r.has_text === false) note = "No text layer found: this looks like a scanned PDF.";
          return { file, meta: r.metadata, replace: false, exists: r.exists, note, prefilled: !!r.from_properties };
        } catch (e: any) {
          return { file, meta: emptyMeta(file.name), replace: false, exists: false, note: e.message, prefilled: false };
        }
      }),
    );
    setRows((prev) => [...prev, ...added]);
  }

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop: addFiles,
    accept: { "application/pdf": [".pdf"] },
    disabled: busy,
  });

  function update(i: number, patch: Partial<DocMeta>) {
    setRows((prev) => prev.map((r, j) => (j === i ? { ...r, meta: { ...r.meta, ...patch } } : r)));
  }

  async function start() {
    setBusy(true);
    setError(null);
    const form = new FormData();
    rows.forEach((r) => form.append("files", r.file));
    form.append("metadata", JSON.stringify(rows.map((r) => ({ ...r.meta, replace_existing: r.replace }))));
    try {
      const job = await api<IngestJob>("/api/ingest/jobs", { method: "POST", body: form });
      setRows([]);
      onStarted(job);
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) {
        try {
          const detail = JSON.parse(e.message);
          setError(
            Object.entries(detail.files ?? {})
              .map(([f, errs]) => `${f}: ${(errs as string[]).join(" ")}`)
              .join("\n") || e.message,
          );
        } catch {
          setError(e.message);
        }
      } else setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <h2>Upload policy documents</h2>
      <div {...getRootProps({ className: `dropzone ${isDragActive ? "active" : ""}` })}>
        <input {...getInputProps()} />
        {isDragActive ? "Drop the PDFs here" : `Drag up to ${MAX_FILES} PDFs here, or click to choose`}
      </div>

      {rows.length > 0 && (
        <>
          <p className="muted small" style={{ marginTop: 12 }}>
            Check the details for each file. They decide who can see the document (product line, branch) and which
            policies it applies to (the dates this version was sold). Values read from the PDF are pre-filled.
          </p>
          <table className="grid">
            <thead>
              <tr>
                <th>File</th><th>Document ID</th><th>Title</th><th>Product</th><th>Branch</th>
                <th>Version</th><th>Sold from</th><th>Sold until</th><th>UIN</th><th></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td style={{ maxWidth: 180 }}>
                    <div style={{ fontWeight: 600, overflowWrap: "anywhere" }}>{r.file.name}</div>
                    {r.prefilled && <span className="pill">pre-filled</span>}
                    {r.note && <div className="small" style={{ color: "var(--amber)" }}>⚠ {r.note}</div>}
                    {r.exists && (
                      <label className="small" style={{ display: "block", color: "var(--amber)" }}>
                        <input type="checkbox" style={{ width: "auto" }} checked={r.replace}
                          onChange={(e) => setRows((p) => p.map((x, j) => (j === i ? { ...x, replace: e.target.checked } : x)))} />
                        {" "}This version exists. Replace it
                      </label>
                    )}
                  </td>
                  <td><input value={r.meta.doc_id} onChange={(e) => update(i, { doc_id: e.target.value.toUpperCase() })} /></td>
                  <td><input value={r.meta.title} onChange={(e) => update(i, { title: e.target.value })} /></td>
                  <td>
                    <select value={r.meta.product_line} onChange={(e) => update(i, { product_line: e.target.value })}>
                      <option value="">Choose</option>
                      {PRODUCT_LINES.map((p) => <option key={p}>{p}</option>)}
                    </select>
                  </td>
                  <td>
                    <select value={r.meta.branch} onChange={(e) => update(i, { branch: e.target.value })}>
                      {BRANCHES.map((b) => <option key={b}>{b}</option>)}
                    </select>
                  </td>
                  <td><input className="small" value={r.meta.version} onChange={(e) => update(i, { version: e.target.value })} /></td>
                  <td><input type="date" value={r.meta.effective_from} onChange={(e) => update(i, { effective_from: e.target.value })} /></td>
                  <td><input type="date" value={r.meta.effective_to} onChange={(e) => update(i, { effective_to: e.target.value })} /></td>
                  <td><input value={r.meta.uin} onChange={(e) => update(i, { uin: e.target.value })} /></td>
                  <td>
                    <button className="link" title="Remove" onClick={() => setRows((p) => p.filter((_, j) => j !== i))}>✕</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {error && <div className="banner error" style={{ margin: "10px 0", whiteSpace: "pre-wrap" }}>{error}</div>}
      {rows.length > 0 && (
        <div className="row-actions">
          <button className="secondary" onClick={() => setRows([])} disabled={busy}>Clear</button>
          <button className="primary" onClick={start} disabled={busy}>
            {busy ? "Uploading…" : `Start processing ${rows.length} document${rows.length > 1 ? "s" : ""}`}
          </button>
        </div>
      )}
    </div>
  );
}

function emptyMeta(filename: string): DocMeta {
  return {
    doc_id: filename.replace(/\.pdf$/i, "").split("_")[0].toUpperCase(),
    title: filename, product_line: "", branch: "ALL", uin: "", version: "", effective_from: "", effective_to: "",
  };
}

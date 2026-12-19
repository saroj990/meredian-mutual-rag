import { useRef, useState } from "react";
import { stream } from "../api";

/** Phase 0 smoke test: a plain streamed reply from the model, no retrieval. */
export default function PlainChat() {
  const [input, setInput] = useState("");
  const [reply, setReply] = useState("");
  const [stats, setStats] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController | null>(null);

  async function send() {
    if (!input.trim() || busy) return;
    setBusy(true);
    setReply("");
    setStats(null);
    abort.current = new AbortController();
    try {
      await stream("/api/chat/plain", { message: input }, {
        token: (d) => setReply((r) => r + d.text),
        done: (d) => setStats(`first word ${d.ttft_ms} ms · total ${d.latency_ms} ms · ${d.tokens_in} in / ${d.tokens_out} out`),
        error: (d) => setReply(`Error: ${d.message}`),
      }, abort.current.signal);
    } catch (e: any) {
      setReply(`Error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="plain-chat">
      <p className="muted">Phase 0 check: a plain reply from the local model, without policy search.</p>
      <div className="composer">
        <textarea value={input} onChange={(e) => setInput(e.target.value)} placeholder="Say hello to the model"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
        <button className="primary" onClick={send} disabled={busy}>{busy ? "…" : "Send"}</button>
      </div>
      {reply && <div className="bubble assistant">{reply}</div>}
      {stats && <p className="muted small">{stats}</p>}
    </div>
  );
}

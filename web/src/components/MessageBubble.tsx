import { useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import { api, openPdf } from "../api";
import type { Message, Source } from "../types";
import CitationChip from "./CitationChip";

const LABEL_GROUP = /\[\s*(C\d+(?:\s*[,;]\s*C\d+)*)\s*\]/g;

const STATUS_TEXT: Record<string, string> = {
  verified: "Citations checked",
  partly_cited: "Partly cited",
  unverified: "Unverified",
  refused: "Not found",
  error: "Error",
};

/** Turn [C2] and [C1, C3] into internal links, which the renderer shows as chips. */
function linkLabels(text: string): string {
  return text.replace(LABEL_GROUP, (_, group: string) =>
    group.split(/\s*[,;]\s*/).map((l) => `[${l}](#cite-${l})`).join(""),
  );
}

export default function MessageBubble({ msg }: { msg: Message }) {
  if (msg.role === "user") return <div className="bubble user">{msg.content}</div>;
  return <AssistantBubble msg={msg} />;
}

function AssistantBubble({ msg }: { msg: Message }) {
  // Sources: the clauses sent to the model (live), or the saved citations (reopened chat).
  const sources = useMemo(() => {
    const map: Record<string, Source> = {};
    (msg.sources ?? []).forEach((s) => (map[s.label] = s));
    (msg.citations ?? []).forEach((c) => (map[c.label] ??= c));
    return map;
  }, [msg.sources, msg.citations]);

  // Number labels in order of first use, so the reader sees 1, 2, 3.
  const numbering = useMemo(() => {
    const order: Record<string, number> = {};
    let n = 0;
    for (const m of msg.content.matchAll(LABEL_GROUP)) {
      for (const l of m[1].split(/\s*[,;]\s*/)) if (!(l in order)) order[l] = ++n;
    }
    return order;
  }, [msg.content]);

  const used = Object.keys(numbering).filter((l) => sources[l]);
  const status = msg.streaming ? null : msg.status;

  return (
    <div className={`bubble assistant ${status === "unverified" ? "unverified" : ""}`}>
      {status === "unverified" && (
        <div className="banner warn">
          Unverified: this answer has no valid citation for at least one statement. Check the policy wording before relying on it.
        </div>
      )}
      {status === "refused" && msg.searched && msg.searched.length > 0 && (
        <div className="banner info">
          Searched {msg.searched.length} document{msg.searched.length > 1 ? "s" : ""} you can see: {msg.searched.join(", ")}
        </div>
      )}
      <ReactMarkdown
        skipHtml
        urlTransform={(url) => (url.startsWith("#cite-") ? url : "")}
        components={{
          a: ({ href, children }) => {
            if (href?.startsWith("#cite-")) {
              const label = href.slice(6);
              return <CitationChip n={numbering[label] ?? "?"} source={sources[label]} invalid={!msg.streaming && !sources[label]} />;
            }
            return <span>{children}</span>; // no outside links
          },
          img: ({ alt }) => <span className="muted">[image removed{alt ? `: ${alt}` : ""}]</span>,
        }}
      >
        {linkLabels(msg.content)}
      </ReactMarkdown>
      {msg.streaming && <span className="cursor" />}

      {used.length > 0 && !msg.streaming && (
        <div className="sources">
          <div className="sources-title">Sources</div>
          {used.map((l) => {
            const s = sources[l];
            return (
              <div key={l} className="source">
                <span className="n">[{numbering[l]}]</span>
                <span className="crumb">{s.breadcrumb} <span className="muted">· v{s.version} · p. {s.page}</span></span>
                <button className="link small" onClick={() => openPdf(s.doc_id, s.version, s.page)}>Open PDF</button>
              </div>
            );
          })}
        </div>
      )}

      {!msg.streaming && (status || msg.latency_ms) && (
        <div className="meta">
          {status && <span className={`status ${status}`}>{STATUS_TEXT[status] ?? status}</span>}
          {msg.latency_ms != null && (
            <span>{msg.ttft_ms != null && `first words ${(msg.ttft_ms / 1000).toFixed(1)} s · `}total {(msg.latency_ms / 1000).toFixed(1)} s</span>
          )}
          {msg.message_id && status !== "error" && <FeedbackButtons msg={msg} />}
        </div>
      )}
    </div>
  );
}

function FeedbackButtons({ msg }: { msg: Message }) {
  const [rating, setRating] = useState(msg.feedback?.rating ?? null);
  async function send(r: "up" | "down") {
    let reason: string | undefined;
    if (r === "down") reason = window.prompt("What was wrong? (wrong clause / wrong facts / incomplete / slow)") ?? undefined;
    await api(`/api/messages/${msg.message_id}/feedback`, { method: "POST", body: JSON.stringify({ rating: r, reason }) });
    setRating(r);
  }
  return (
    <span className="feedback">
      <button className={rating === "up" ? "on" : ""} onClick={() => send("up")} title="Helpful">👍</button>
      <button className={rating === "down" ? "on" : ""} onClick={() => send("down")} title="Not helpful">👎</button>
    </span>
  );
}

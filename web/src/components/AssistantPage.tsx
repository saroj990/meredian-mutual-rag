import { useCallback, useEffect, useRef, useState } from "react";
import { api, stream } from "../api";
import type { ClaimCard, Conversation, Message, Mode, User } from "../types";
import MessageBubble from "./MessageBubble";

const MODES: { mode: Mode; label: string; hint: string }[] = [
  { mode: "policy", label: "Policy Q&A", hint: "Questions about policy wordings, answered with clause citations." },
  { mode: "summary", label: "Claim summary", hint: "A summary of one claim file, with the document each point came from." },
  { mode: "status", label: "Status", hint: "Claim status and payments, from the claims system." },
  { mode: "draft", label: "Draft email", hint: "A draft customer email for you to edit and send yourself." },
];

const QUICK: Record<string, string[]> = {
  status: ["What is the current status of this claim, and what has been paid?", "When did the status last change?"],
  summary: ["Summarise this claim file.", "Which documents are still missing?", "What does the latest email from the customer say?"],
  draft: ["Draft an email to the customer with an update on this claim.", "Draft a reply to the customer's latest email.",
          "Draft an email asking the customer for any missing documents."],
};

const inr = (n: number) => "Rs. " + n.toLocaleString("en-IN");

function ClaimHeader({ card }: { card: ClaimCard }) {
  return (
    <div className="claim-card">
      <div><span className="muted small">Claim</span><strong>{card.claim_id}</strong></div>
      <div><span className="muted small">Status</span><strong>{card.status}</strong></div>
      <div><span className="muted small">Insured</span>{card.insured}</div>
      <div><span className="muted small">Product</span>{card.product_line} · {card.branch}</div>
      <div><span className="muted small">Date of loss</span>{card.date_of_loss}</div>
      <div><span className="muted small">Claimed / approved / paid</span>
        {inr(card.amount_claimed)} / {card.amount_approved ? inr(card.amount_approved) : "–"} / {inr(card.paid)}</div>
      <div><span className="muted small">Policy wording</span>{card.policy.doc_id} v{card.policy.version}</div>
    </div>
  );
}

const EXAMPLES: Record<string, string[]> = {
  Motor: [
    "What is the compulsory deductible for a 1200 cc car?",
    "What was the towing limit for a car accident on 5 December 2023?",
    "Is a scooter covered while it is used for paid food delivery?",
  ],
  Health: [
    "What is the room rent limit under the individual health policy?",
    "What are the maternity limits under the family floater policy?",
  ],
  Home: ["How much cover is there for jewellery under the home policy?"],
};

export default function AssistantPage({ user }: { user: User }) {
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("policy");
  // Identifies the chat view. It changes when the user opens or starts a conversation, but not
  // when the first question creates one, so the answer being streamed stays on screen.
  const [chatKey, setChatKey] = useState("new-policy-0");
  const newChat = (m: Mode) => setChatKey(`new-${m}-${Date.now()}`);

  const loadList = useCallback(() => {
    api<Conversation[]>("/api/conversations").then(setConvs).catch(() => {});
  }, []);
  useEffect(loadList, [loadList]);

  const active = convs.find((c) => c.conversation_id === activeId) ?? null;

  async function remove(id: string) {
    if (!window.confirm("Delete this conversation? Its audit record is kept.")) return;
    await api(`/api/conversations/${id}`, { method: "DELETE" });
    if (activeId === id) { setActiveId(null); newChat(mode); }
    loadList();
  }

  return (
    <div className="assistant-page">
      <aside className="sidebar">
        <div className="sidebar-head">
          <div className="mode-select">
            {MODES.map((m) => (
              <button key={m.mode} className={mode === m.mode && !active ? "active" : ""} title={m.hint}
                onClick={() => { setMode(m.mode); setActiveId(null); newChat(m.mode); }}>
                {m.label}
              </button>
            ))}
          </div>
          <button className="primary" onClick={() => { setActiveId(null); newChat(mode); }}>+ New conversation</button>
        </div>
        <div className="conv-list">
          {convs.length === 0 && <p className="muted small" style={{ padding: 8 }}>No conversations yet.</p>}
          {convs.map((c) => (
            <div key={c.conversation_id} className={`conv-item ${c.conversation_id === activeId ? "active" : ""}`}
              onClick={() => { setActiveId(c.conversation_id); setMode(c.mode); setChatKey(c.conversation_id); }}>
              <span className="pill">{MODES.find((m) => m.mode === c.mode)?.label.split(" ")[0]}</span>
              <span className="title" title={c.title}>{c.title}</span>
              <button className="delete" title="Delete" onClick={(e) => { e.stopPropagation(); remove(c.conversation_id); }}>✕</button>
            </div>
          ))}
        </div>
      </aside>
      <ChatView key={chatKey} user={user} conversation={active} mode={active?.mode ?? mode}
        onCreated={(c) => { setConvs((p) => [c, ...p]); setActiveId(c.conversation_id); }}
        onActivity={loadList} />
    </div>
  );
}

function ChatView({ user, conversation, mode, onCreated, onActivity }: {
  user: User;
  conversation: Conversation | null;
  mode: Mode;
  onCreated: (c: Conversation) => void;
  onActivity: () => void;
}) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [asOf, setAsOf] = useState("");
  const [claimId, setClaimId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [card, setCard] = useState<ClaimCard | null>(null);
  const convRef = useRef<Conversation | null>(conversation);
  const createdHere = useRef(false); // this view created the conversation, so its messages are already on screen
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!conversation || createdHere.current) return;
    api<Conversation & { messages: Message[] }>(`/api/conversations/${conversation.conversation_id}`)
      .then((c) => setMessages(c.messages))
      .catch((e) => setError(e.message));
    if (conversation.claim_id) {
      api<ClaimCard>(`/api/claims/${conversation.claim_id}`).then(setCard).catch((e) => setError(e.message));
    }
  }, [conversation?.conversation_id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  function patchLast(patch: Partial<Message> | ((m: Message) => Partial<Message>)) {
    setMessages((prev) => {
      if (!prev.length) return prev; // the request failed before any message was shown
      const last = prev[prev.length - 1];
      const p = typeof patch === "function" ? patch(last) : patch;
      return [...prev.slice(0, -1), { ...last, ...p }];
    });
  }

  async function send(text?: string) {
    const content = (text ?? input).trim();
    if (!content || busy) return;
    setError(null);
    setBusy(true);
    try {
      let conv = convRef.current;
      if (!conv) {
        conv = await api<Conversation>("/api/conversations", {
          method: "POST",
          body: JSON.stringify({ mode, claim_id: mode === "policy" ? null : claimId }),
        });
        convRef.current = conv;
        createdHere.current = true;
        if (conv.claim_id) api<ClaimCard>(`/api/claims/${conv.claim_id}`).then(setCard).catch(() => {});
        onCreated(conv);
      }
      setInput("");
      setMessages((p) => [...p, { role: "user", content }, { role: "assistant", content: "", streaming: true }]);
      await stream(`/api/conversations/${conv.conversation_id}/messages`, { content, as_of: asOf || null }, {
        sources: (d) => patchLast({ sources: d.sources }),
        token: (d) => patchLast((m) => ({ content: m.content + d.text })),
        done: (d) => patchLast({ ...d, streaming: false }),
        refused: (d) => patchLast({ content: d.content, status: "refused", searched: d.searched, message_id: d.message_id,
                                    latency_ms: d.latency_ms, streaming: false }),
        error: (d) => patchLast({ content: d.message, status: "error", streaming: false }),
      });
    } catch (e: any) {
      setError(e.message);
      patchLast((m) => (m?.streaming ? { streaming: false, status: "error", content: m.content || "No answer." } : {}));
    } finally {
      setBusy(false);
      onActivity();
    }
  }

  const info = MODES.find((m) => m.mode === mode)!;
  const needsClaim = mode !== "policy" && !conversation;
  const examples = user.product_lines.flatMap((p) => EXAMPLES[p] ?? []).slice(0, 4);

  return (
    <section className="chat">
      <div className="chat-head">
        <h2>{conversation?.title ?? info.label}</h2>
        <span className="muted small">{info.hint}</span>
      </div>
      {card && <ClaimHeader card={card} />}
      <div className="messages">
        {messages.length === 0 && (
          <div className="empty">
            <p><strong>{info.label}</strong></p>
            <p className="small">{info.hint}</p>
            {mode === "policy" && (
              <div className="examples">
                {examples.map((q) => (
                  <button key={q} className="secondary" onClick={() => send(q)} disabled={busy}>{q}</button>
                ))}
              </div>
            )}
            {mode !== "policy" && (
              <>
                {needsClaim && <p className="small">Enter a claim ID below (for example CLM-MUM-1001 or CLM-DEL-2001), then pick a request.</p>}
                <div className="examples">
                  {QUICK[mode].map((q) => (
                    <button key={q} className="secondary" onClick={() => send(q)} disabled={busy || (needsClaim && !claimId)}>{q}</button>
                  ))}
                </div>
              </>
            )}
          </div>
        )}
        {messages.map((m, i) => <MessageBubble key={m.message_id ?? i} msg={m} isDraft={mode === "draft"} mode={mode} />)}
        <div ref={bottom} />
      </div>
      {error && <div className="banner error">{error}</div>}
      <div className="composer">
        {mode === "policy" && (
          <label className="extra" title="Optional. Picks the policy version in force on this date.">
            Date of loss
            <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
          </label>
        )}
        {needsClaim && (
          <label className="extra">
            Claim ID
            <input value={claimId} placeholder="e.g. CLM-MUM-1001" onChange={(e) => setClaimId(e.target.value.toUpperCase())} />
          </label>
        )}
        <textarea value={input} onChange={(e) => setInput(e.target.value)} disabled={busy || (needsClaim && !claimId)}
          placeholder={needsClaim && !claimId ? "Enter a claim ID first" : "Ask a question (Enter to send, Shift+Enter for a new line)"}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
        <button className="primary" onClick={() => send()} disabled={busy || !input.trim() || (needsClaim && !claimId)}>
          {busy ? <><span className="spinner light" aria-hidden="true" /> Working…</> : "Send"}
        </button>
      </div>
    </section>
  );
}

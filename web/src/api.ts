import { fetchEventSource } from "@microsoft/fetch-event-source";

// The chosen test user is sent as X-User-Id on every request.
// This stands in for Entra ID sign-in; it is not authentication.
let currentUserId: string | null = localStorage.getItem("userId");

export function setCurrentUser(id: string) {
  currentUserId = id;
  localStorage.setItem("userId", id);
}

export function getCurrentUser(): string | null {
  return currentUserId;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

function headers(extra: Record<string, string> = {}): Record<string, string> {
  const h: Record<string, string> = { ...extra };
  if (currentUserId) h["X-User-Id"] = currentUserId;
  return h;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const isForm = init.body instanceof FormData;
  const res = await fetch(path, {
    ...init,
    headers: headers(isForm || !init.body ? {} : { "Content-Type": "application/json" }),
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

/** Plain-text responses, such as a claim document. */
export async function apiText(path: string): Promise<string> {
  const res = await fetch(path, { headers: headers() });
  if (!res.ok) throw new ApiError(res.status, res.status === 404 ? "Not found" : res.statusText);
  return res.text();
}

/** Open a policy PDF at a page in a new tab. The file is fetched with the user header
 * (so access is checked) and shown from a local blob URL. */
export async function openPdf(docId: string, version: string, page = 1) {
  const win = window.open("", "_blank");
  const res = await fetch(`/api/documents/${encodeURIComponent(docId)}/versions/${encodeURIComponent(version)}/file`, {
    headers: headers(),
  });
  if (!res.ok) {
    win?.close();
    throw new ApiError(res.status, "Document not available");
  }
  const url = URL.createObjectURL(await res.blob());
  if (win) win.location.href = `${url}#page=${page}`;
}

type Handlers = Record<string, (data: any) => void>;

/** POST a JSON body and read Server-Sent Events from the response. */
export async function stream(path: string, body: unknown, on: Handlers, signal?: AbortSignal) {
  class Fatal extends Error {}
  await fetchEventSource(path, {
    method: "POST",
    headers: headers({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
    signal,
    openWhenHidden: true,
    async onopen(res) {
      if (!res.ok) {
        let detail = res.statusText;
        try {
          detail = (await res.json()).detail ?? detail;
        } catch {
          /* ignore */
        }
        throw new Fatal(`${res.status}: ${detail}`);
      }
    },
    onmessage(msg) {
      if (!msg.event) return;
      on[msg.event]?.(msg.data ? JSON.parse(msg.data) : {});
    },
    onerror(err) {
      throw err; // never retry: a retried POST would ask the question twice
    },
  });
}

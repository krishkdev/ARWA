const BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

// Per-browser session namespace for documents and conversations. This keeps
// sessions apart on a shared server; it is not user authentication.
const SESSION_KEY = "arwa-session";

function sessionHeaders(): Record<string, string> {
  if (typeof window === "undefined") return {};
  let id = window.localStorage.getItem(SESSION_KEY);
  if (!id) {
    id = window.crypto.randomUUID();
    window.localStorage.setItem(SESSION_KEY, id);
  }
  return { "X-ARWA-Session": id };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: { ...sessionHeaders(), ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail ?? detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

// ── Types mirrored from the API ───────────────────────────────────────────

export interface DocumentMeta {
  document_id: string;
  filename: string;
  page_count: number;
  chunk_count: number;
  uploaded_at: string;
  status: "indexed" | "processing" | "failed";
}

export interface UploadResponse {
  document_id: string;
  filename: string;
  page_count: number;
  chunk_count: number;
  status: string;
}

export interface Citation {
  index: number;
  document_id: string;
  filename: string;
  page: number;
  excerpt: string;
  relevance_score: number;
}

export interface AgentTraceStep {
  name: "PLAN" | "RETRIEVE" | "REASON" | "TOOL" | "VERIFY";
  status: "complete" | "active" | "pending" | "error";
  description: string;
  duration_ms: number | null;
  payload?: object;
}

export interface ChatResponse {
  answer: string;
  citations: Citation[];
  confidence: number;
  hallucination_risk: "low" | "medium" | "high";
  trace: AgentTraceStep[];
  conversation_id: string;
}

// ── API functions ─────────────────────────────────────────────────────────

export async function uploadDocument(file: File): Promise<UploadResponse> {
  const form = new FormData();
  form.append("file", file);
  return request<UploadResponse>("/documents/upload", {
    method: "POST",
    body: form,
  });
}

export async function listDocuments(): Promise<DocumentMeta[]> {
  return request<DocumentMeta[]>("/documents");
}

export async function getDocument(docId: string): Promise<DocumentMeta> {
  return request<DocumentMeta>(`/documents/${docId}`);
}

export async function deleteDocument(docId: string): Promise<void> {
  await request(`/documents/${docId}`, { method: "DELETE" });
}

// ── Conversation history ──────────────────────────────────────────────────

export interface StoredMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  confidence: number;
  hallucination_risk: "low" | "medium" | "high";
  trace: AgentTraceStep[];
  created_at: string;
}

export async function getConversation(conversationId: string): Promise<StoredMessage[]> {
  const r = await request<{ conversation_id: string; messages: StoredMessage[] }>(
    `/chat/${conversationId}`
  );
  return r.messages;
}

// ── Streaming types ───────────────────────────────────────────────────────

export type StreamEvent =
  | { type: "trace"; step: AgentTraceStep }
  | { type: "text"; delta: string }
  | { type: "done"; answer: string; citations: Citation[]; confidence: number; hallucination_risk: "low" | "medium" | "high"; trace: AgentTraceStep[] }
  | { type: "error"; message: string }

export async function* streamChat(
  query: string,
  documentIds: string[],
  conversationId?: string
): AsyncGenerator<StreamEvent> {
  const res = await fetch(`${BASE}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...sessionHeaders() },
    body: JSON.stringify({
      query,
      document_ids: documentIds,
      conversation_id: conversationId ?? null,
    }),
  });

  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail ?? detail;
    } catch {}
    yield { type: "error", message: detail };
    return;
  }

  const reader = res.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });

    // Split on double-newline (SSE message boundary)
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";

    for (const part of parts) {
      const line = part.trim();
      if (!line.startsWith("data:")) continue;
      const payload = line.slice(5).trim();
      if (payload === "[DONE]") return;
      try {
        const event = JSON.parse(payload) as StreamEvent;
        yield event;
      } catch {
        // malformed SSE line — skip
      }
    }
  }
}

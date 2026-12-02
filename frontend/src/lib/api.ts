/** Small fetch wrapper for the FastAPI backend (same origin via Next rewrites). */

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

// Writes still in flight, by method + path + body: a double click (or a second tap while the first is sending) joins
// the first request instead of creating, sending or deleting twice.
const inFlight = new Map<string, Promise<unknown>>();

export function api<T = unknown>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  if (method === "GET" || init.body instanceof FormData) return request<T>(path, init);
  const key = `${method} ${path} ${typeof init.body === "string" ? init.body : ""}`;
  const running = inFlight.get(key);
  if (running) return running as Promise<T>;
  const promise = request<T>(path, init).finally(() => inFlight.delete(key));
  inFlight.set(key, promise);
  return promise;
}

async function request<T>(path: string, init: RequestInit): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  let res: Response;
  try {
    res = await fetch(path, { ...init, headers, credentials: "same-origin" });
  } catch {
    throw new ApiError(0, "Can't reach the server. Check your connection and try again.");
  }
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = data?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : res.status >= 500
          ? "Something went wrong on the server. Please try again."
          : "Request failed.";
    throw new ApiError(res.status, message);
  }
  return data as T;
}

export type Me = { id: number; name: string; email: string; role: "admin" | "staff" };

/** SWR fetcher: GET via `api`. */
export const fetcher = <T,>(path: string) => api<T>(path);

/**
 * POST that answers with Server-Sent Events (`data: {json}` lines). Calls `onEvent` for each event and resolves
 * when the stream ends. Throws ApiError for non-2xx answers.
 */
export async function streamPost<E>(path: string, body: unknown, onEvent: (event: E) => void, signal?: AbortSignal): Promise<void> {
  let res: Response;
  try {
    res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    throw new ApiError(0, "Can't reach the server. Check your connection and try again.");
  }
  if (!res.ok || !res.body) {
    const data = await res.json().catch(() => null);
    throw new ApiError(res.status, typeof data?.detail === "string" ? data.detail : "Request failed.");
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let idx: number;
      while ((idx = buffer.indexOf("\n\n")) >= 0) {
        const chunk = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        for (const line of chunk.split("\n")) {
          if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)) as E);
        }
      }
    }
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    throw new ApiError(0, "The connection dropped. Reload the chat to see the full answer.");
  }
}

/** Upload one file (multipart). */
export async function uploadFile(file: File): Promise<UploadedFile> {
  const form = new FormData();
  form.append("file", file);
  return api<UploadedFile>("/api/files", { method: "POST", body: form });
}

export type UploadedFile = { id: number; filename: string; mime: string; size: number; has_text: boolean };

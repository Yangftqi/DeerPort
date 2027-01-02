/** POST JSON -> SSE stream consumer using fetch, AbortController, ReadableStream, and streaming TextDecoder. */

export interface SseEvent {
  event: string;
  data: Record<string, unknown>;
}

export interface StreamSseOptions {
  url: string;
  body: Record<string, unknown>;
  signal?: AbortSignal;
  onEvent: (evt: SseEvent) => void;
}

function parseFrame(rawFrame: string): SseEvent | null {
  const lines = rawFrame.split(/\r?\n/);
  let eventName = "message";
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) continue;
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim() || "message";
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }
  if (dataLines.length === 0) return null;
  const rawData = dataLines.join("\n");
  try {
    const parsed = JSON.parse(rawData);
    return {
      event: eventName,
      data: typeof parsed === "object" && parsed !== null ? parsed : { value: parsed },
    };
  } catch {
    return { event: eventName, data: { text: rawData } };
  }
}

export async function streamSsePost({
  url,
  body,
  signal,
  onEvent,
}: StreamSseOptions): Promise<void> {
  const res = await fetch(url, {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(body),
    signal,
  });

  if (!res.ok) {
    const errText = await res.text().catch(() => res.statusText);
    let msg = errText || `HTTP ${res.status}`;
    try {
      const parsed = JSON.parse(errText);
      if (parsed && typeof parsed.message === "string") msg = parsed.message;
    } catch {
      // keep raw error text
    }
    throw new Error(msg);
  }

  if (!res.body) {
    throw new Error("Empty SSE response stream");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() ?? "";
      for (const part of parts) {
        const evt = parseFrame(part);
        if (evt) onEvent(evt);
      }
    }
    // Flush trailing bytes & any final frame
    buffer += decoder.decode();
    if (buffer.trim()) {
      const evt = parseFrame(buffer);
      if (evt) onEvent(evt);
    }
  } finally {
    reader.releaseLock();
  }
}

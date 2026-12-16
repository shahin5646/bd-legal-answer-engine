import type { DonePayload, NoticePayload, StreamedSentence } from "./types";

export type SseHandlers = {
  onSentence: (payload: StreamedSentence) => void;
  onNotice: (payload: NoticePayload) => void;
  onDone: (payload: DonePayload) => void;
};

/**
 * Incrementally parse Server-Sent Events frames from a POST /api/ask stream.
 */
export async function readAskSseStream(
  body: ReadableStream<Uint8Array>,
  handlers: SseHandlers,
  signal?: AbortSignal
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const dispatchBlock = (block: string) => {
    const trimmed = block.trim();
    if (!trimmed) return;
    let eventName = "message";
    const dataLines: string[] = [];

    for (const rawLine of trimmed.split(/\r?\n/)) {
      if (rawLine.startsWith("event:")) {
        eventName = rawLine.slice(6).trim();
      } else if (rawLine.startsWith("data:")) {
        dataLines.push(rawLine.slice(5).trim());
      }
    }

    if (dataLines.length === 0) return;
    const data = JSON.parse(dataLines.join("\n"));
    if (eventName === "sentence") {
      handlers.onSentence(data as StreamedSentence);
    } else if (eventName === "notice") {
      handlers.onNotice(data as NoticePayload);
    } else if (eventName === "done") {
      handlers.onDone(data as DonePayload);
    }
  };

  const onAbort = () => {
    void reader.cancel().catch(() => {});
  };
  if (signal) {
    if (signal.aborted) {
      onAbort();
      throw new DOMException("Aborted", "AbortError");
    }
    signal.addEventListener("abort", onAbort, { once: true });
  }

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (value) {
        buffer += decoder.decode(value, { stream: !done });
        const parts = buffer.split(/\r?\n\r?\n/);
        buffer = parts.pop() ?? "";
        for (const part of parts) {
          dispatchBlock(part);
        }
      }
      if (done) {
        if (buffer.trim()) {
          dispatchBlock(buffer);
        }
        break;
      }
    }
  } finally {
    signal?.removeEventListener("abort", onAbort);
  }
}

/**
 * OpenAI + VELQORA SSE streaming parser and non-sensitive failover notice formatter.
 * Handles arbitrary chunk boundaries, `velqora.meta`, `velqora.error`, `[DONE]`, and AbortSignal.
 */

import type { VelqoraRouteMeta } from "./types";
import { getProviderDisplayName } from "@/lib/providers/config";

export interface SseStreamErrorPayload {
  code: string;
  message: string;
  provider_error_code?: string | null;
  assistant_message_id?: string | null;
}

export interface SseStreamCallbacks {
  onMeta?: (meta: VelqoraRouteMeta) => void;
  onDelta?: (delta: string) => void;
  onDone?: () => void;
  onStreamError?: (error: SseStreamErrorPayload) => void;
}

interface ParsedSseChunkFrame {
  choices?: Array<{
    delta?: {
      content?: string | null;
    };
    finish_reason?: string | null;
  }>;
}

function processSseBlock(block: string, callbacks: SseStreamCallbacks): boolean {
  let eventName = "message";
  const dataLines: string[] = [];

  for (const rawLine of block.split(/\r?\n/)) {
    if (!rawLine || rawLine.startsWith(":")) {
      continue;
    }
    if (rawLine.startsWith("event:")) {
      eventName = rawLine.slice("event:".length).trim();
    } else if (rawLine.startsWith("data:")) {
      dataLines.push(rawLine.slice("data:".length).trimStart());
    }
  }

  if (dataLines.length === 0) {
    return false;
  }

  const rawData = dataLines.join("\n").trim();
  if (rawData === "[DONE]") {
    callbacks.onDone?.();
    return true;
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawData);
  } catch {
    return false;
  }

  if (eventName === "velqora.meta" && parsed && typeof parsed === "object") {
    callbacks.onMeta?.(parsed as VelqoraRouteMeta);
    return false;
  }

  if (eventName === "velqora.error" && parsed && typeof parsed === "object") {
    const errObj = (
      parsed as {
        error?: {
          code?: string;
          message?: string;
          provider_error_code?: string | null;
          assistant_message_id?: string | null;
        };
      }
    ).error;
    callbacks.onStreamError?.({
      code: errObj?.code ?? "STREAM_INTERRUPTED",
      message:
        errObj?.message ??
        "Stream interrupted unexpectedly. Retry to continue cleanly.",
      provider_error_code: errObj?.provider_error_code ?? null,
      assistant_message_id: errObj?.assistant_message_id ?? null,
    });
    return false;
  }

  const chunk = parsed as ParsedSseChunkFrame;
  const delta = chunk.choices?.[0]?.delta?.content;
  if (typeof delta === "string" && delta.length > 0) {
    callbacks.onDelta?.(delta);
  }
  return false;
}

export async function parseSseStream(
  stream: ReadableStream<Uint8Array>,
  callbacks: SseStreamCallbacks,
  signal?: AbortSignal
): Promise<void> {
  const reader = stream.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let doneCalled = false;

  const onAbort = () => {
    void reader.cancel().catch(() => {});
  };
  if (signal) {
    if (signal.aborted) {
      await reader.cancel().catch(() => {});
      return;
    }
    signal.addEventListener("abort", onAbort, { once: true });
  }

  try {
    while (true) {
      if (signal?.aborted) {
        break;
      }
      const { value, done } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        break;
      }
      buffer += decoder.decode(value, { stream: true });

      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        if (!block.trim()) {
          continue;
        }
        if (processSseBlock(block, callbacks)) {
          doneCalled = true;
        }
      }
    }

    if (!doneCalled && buffer.trim() && !signal?.aborted) {
      if (processSseBlock(buffer, callbacks)) {
        doneCalled = true;
      }
    }
    if (!doneCalled && !signal?.aborted) {
      callbacks.onDone?.();
    }
  } finally {
    if (signal) {
      signal.removeEventListener("abort", onAbort);
    }
    reader.releaseLock();
  }
}

export function formatFailoverNotice(meta: VelqoraRouteMeta): string | null {
  if (!meta.failover_events || meta.failover_events.length === 0) {
    if (meta.recovered_midstream) {
      return `Recovered stream cleanly on ${getProviderDisplayName(meta.provider_id)}`;
    }
    return null;
  }

  const last = meta.failover_events[meta.failover_events.length - 1];
  const fromName = getProviderDisplayName(last.from_provider_id);
  const toName = getProviderDisplayName(meta.provider_id);

  let reasonLabel = "upstream issue";
  if (last.reason === "rate_limited") {
    reasonLabel = "rate limit";
  } else if (last.reason === "invalid_credentials") {
    reasonLabel = "invalid key";
  } else if (last.reason === "timeout") {
    reasonLabel = "timeout";
  }

  if (meta.recovered_midstream) {
    return `Continued on ${toName} after ${fromName} ${reasonLabel}`;
  }
  return `Switched to ${toName} after ${fromName} ${reasonLabel}`;
}

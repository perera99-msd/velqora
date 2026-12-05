import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError, VelqoraApiClient } from "@/lib/api/client";
import { parseSseStream } from "@/lib/api/sse-stream";
import type {
  KeyMetadata,
  ModelCatalogResponse,
  VelqoraRouteMeta,
} from "@/lib/api/types";
import { getTier1GateStatus } from "@/lib/providers/config";
import { WorkspaceGate } from "@/features/onboarding/workspace-gate";
import { ChatWorkspace } from "@/features/chat/chat-workspace";

const SAMPLE_KEYS_BACKEND_IDS: KeyMetadata[] = [
  {
    key_id: "11111111-1111-1111-1111-111111111111",
    provider_id: "google-ai-studio",
    masked_preview: "...1111",
    fingerprint: "fp11111111111111",
    status: "active",
    created_at: "2026-12-05T00:00:00Z",
  },
  {
    key_id: "22222222-2222-2222-2222-222222222222",
    provider_id: "groq",
    masked_preview: "...2222",
    fingerprint: "fp22222222222222",
    status: "active",
    created_at: "2026-12-05T00:00:00Z",
  },
];

const SAMPLE_CATALOG: ModelCatalogResponse = {
  catalog_version: "2026.12.0",
  schema_version: "1.0.0",
  providers: [],
  models: [
    {
      model_id: "gemini-3.8-flash",
      display_name: "Gemini 3.8 Flash (1M)",
      provider_id: "google-ai-studio",
      provider_name: "Google AI Studio (Gemini)",
      tier: "tier_1",
      capabilities: ["text", "coding", "vision_in", "long_context"],
      context_window: 1000000,
      default_enabled: true,
      user_has_key: true,
      user_key_status: "active",
    },
    {
      model_id: "openai/gpt-oss-120b",
      display_name: "GPT-OSS 120B",
      provider_id: "groq",
      provider_name: "Groq (GroqCloud)",
      tier: "tier_1",
      capabilities: ["text", "coding", "tool_calling"],
      context_window: 128000,
      default_enabled: true,
      user_has_key: true,
      user_key_status: "active",
    },
    {
      model_id: "glm-4.7-flash",
      display_name: "GLM-4.7-Flash (200K)",
      provider_id: "zai",
      provider_name: "Z.ai (Zhipu International)",
      tier: "tier_2",
      capabilities: ["text", "coding", "long_context"],
      context_window: 200000,
      default_enabled: true,
      user_has_key: false,
      user_key_status: "none",
    },
  ],
};

function encodeStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

describe("WorkspaceGate backend provider ID interop", () => {
  it("supports both hyphenated registry IDs and underscored starter IDs for 2-of-3 gating", () => {
    expect(getTier1GateStatus([SAMPLE_KEYS_BACKEND_IDS[0]]).isUnlocked).toBe(
      false
    );
    expect(getTier1GateStatus(SAMPLE_KEYS_BACKEND_IDS).isUnlocked).toBe(true);

    render(
      <WorkspaceGate skipInitialFetch initialKeys={SAMPLE_KEYS_BACKEND_IDS} />
    );
    expect(screen.getByTestId("workspace-unlocked")).toBeInTheDocument();
    expect(
      screen.getByRole("tablist", { name: /Specialized AI agent modes/i })
    ).toBeInTheDocument();
  });
});

describe("SSE Stream Parser (parseSseStream)", () => {
  it("parses chunked velqora.meta failover events, deltas, and [DONE]", async () => {
    const metaPayload: VelqoraRouteMeta = {
      provider_id: "groq",
      model_id: "openai/gpt-oss-120b",
      tier: "tier_1",
      agent_mode: "coding",
      failover_count: 1,
      recovered_midstream: false,
      failover_events: [
        {
          from_provider_id: "google-ai-studio",
          from_model_id: "gemini-3.8-flash",
          reason: "rate_limited",
          status_code: 429,
          retry_after_seconds: 60,
        },
      ],
    };

    const metas: VelqoraRouteMeta[] = [];
    let combined = "";
    let doneCount = 0;

    // Intentionally split SSE frames mid-JSON across chunks
    const frame1 = `event: velqora.meta\ndata: ${JSON.stringify(metaPayload)}\n\n`;
    const frame2 =
      'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\ndata: {"choices":[{"delta":{"content":"VELQORA!"}}]}\n\n';
    const frame3 = "data: [DONE]\n\n";

    await parseSseStream(
      encodeStream([
        frame1.slice(0, 22),
        frame1.slice(22) + frame2.slice(0, 18),
        frame2.slice(18) + frame3,
      ]),
      {
        onMeta: (m) => metas.push(m),
        onDelta: (d) => {
          combined += d;
        },
        onDone: () => {
          doneCount += 1;
        },
      }
    );

    expect(metas).toHaveLength(1);
    expect(metas[0].provider_id).toBe("groq");
    expect(combined).toBe("Hello VELQORA!");
    expect(doneCount).toBe(1);
  });

  it("stops cleanly when AbortController aborts mid-stream", async () => {
    const controller = new AbortController();
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(ctrl) {
        ctrl.enqueue(
          encoder.encode('data: {"choices":[{"delta":{"content":"Part 1"}}]}\n\n')
        );
      },
    });

    let deltas = "";
    let doneCount = 0;
    const promise = parseSseStream(
      stream,
      {
        onDelta: (d) => {
          deltas += d;
          controller.abort();
        },
        onDone: () => {
          doneCount += 1;
        },
      },
      controller.signal
    );

    await promise;
    expect(deltas).toBe("Part 1");
    expect(doneCount).toBe(0);
  });
});

describe("ChatWorkspace UI, Agent Switching, Streaming & Error States", () => {
  it("switches all 8 agent modes, toggles manual model key hints, streams code & shows failover notice", async () => {
    const user = userEvent.setup();
    const client = new VelqoraApiClient("http://api.test");

    vi.spyOn(client, "listModels").mockResolvedValue(SAMPLE_CATALOG);
    vi.spyOn(client, "streamChatCompletion").mockImplementation(
      async (_body, callbacks) => {
        callbacks.onMeta?.({
          provider_id: "groq",
          model_id: "openai/gpt-oss-120b",
          tier: "tier_1",
          agent_mode: "coding",
          failover_count: 1,
          recovered_midstream: false,
          failover_events: [
            {
              from_provider_id: "google-ai-studio",
              from_model_id: "gemini-3.8-flash",
              reason: "rate_limited",
              status_code: 429,
              retry_after_seconds: 60,
            },
          ],
        });
        callbacks.onDelta?.("Here is a snippet:\n\n```ts\nconst x = 1;\n```");
        callbacks.onDone?.();
      }
    );

    render(<ChatWorkspace client={client} keys={SAMPLE_KEYS_BACKEND_IDS} />);

    // 8 specialized agent tabs exist and switching updates panel heading
    const tabs = screen.getAllByRole("tab");
    expect(tabs).toHaveLength(8);
    await user.click(screen.getByRole("tab", { name: /Code & Architecture/i }));
    expect(
      screen.getByRole("heading", { name: "Code & Architecture" })
    ).toBeInTheDocument();

    // Selecting manual model without an active key shows missing-key link, then switch back to Auto
    const modelSelect = screen.getByLabelText(/Model routing selection/i);
    await waitFor(() => {
      expect(screen.getByText(/GLM-4\.7-Flash/i)).toBeInTheDocument();
    });
    await user.selectOptions(modelSelect, "glm-4.7-flash");
    expect(screen.getByText(/Add missing provider key/i)).toBeInTheDocument();
    await user.selectOptions(modelSelect, "auto");

    // Send prompt -> renders streamed markdown code block + copy button + failover notice
    await user.type(
      screen.getByLabelText(/Prompt message/i),
      "Write a TypeScript constant"
    );
    await user.click(screen.getByRole("button", { name: /Send/i }));

    await waitFor(() => {
      expect(screen.getByTestId("failover-notice")).toHaveTextContent(
        "Switched to Groq after Google AI Studio rate limit"
      );
    });
    expect(screen.getByRole("button", { name: /Copy ts code/i })).toBeInTheDocument();
    expect(screen.getByText(/const x = 1;/)).toBeInTheDocument();
  });

  it("supports Stop button cancellation and displays 429 countdown + 403 key-settings recovery", async () => {
    const user = userEvent.setup();
    const client = new VelqoraApiClient("http://api.test");

    let abortedBySignal = false;
    vi.spyOn(client, "streamChatCompletion").mockImplementationOnce(
      async (_body, callbacks, options) => {
        callbacks.onDelta?.("Streaming partial...");
        await new Promise<void>((resolve) => {
          options?.signal?.addEventListener("abort", () => {
            abortedBySignal = true;
            resolve();
          });
        });
      }
    );

    render(
      <ChatWorkspace
        client={client}
        keys={SAMPLE_KEYS_BACKEND_IDS}
        skipModelsFetch
      />
    );

    await user.type(screen.getByLabelText(/Prompt message/i), "Start long task");
    await user.click(screen.getByRole("button", { name: /Send/i }));

    const stopBtn = await screen.findByRole("button", { name: /Stop/i });
    await user.click(stopBtn);
    await waitFor(() => {
      expect(abortedBySignal).toBe(true);
      expect(screen.getByRole("button", { name: /Send/i })).toBeInTheDocument();
    });

    // Next request simulates 429 exhausted -> displays Retry-After countdown + Retry button
    vi.spyOn(client, "streamChatCompletion").mockRejectedValueOnce(
      new ApiError({
        status: 429,
        code: "ALL_PROVIDERS_RATE_LIMITED",
        message: "All eligible provider keys are currently rate-limited.",
        retryAfter: 45,
      })
    );
    await user.type(screen.getByLabelText(/Prompt message/i), "Try again");
    await user.click(screen.getByRole("button", { name: /Send/i }));

    const alert = await screen.findByTestId("chat-error-banner");
    expect(alert).toHaveTextContent(/45s remaining/i);
    expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();

    // Retry returns 403 onboarding_incomplete -> shows link to Key Vault Settings (/onboarding)
    vi.spyOn(client, "streamChatCompletion").mockRejectedValueOnce(
      new ApiError({
        status: 403,
        code: "onboarding_incomplete",
        message: "Connect at least 2 Tier 1 provider keys.",
      })
    );
    await user.click(screen.getByRole("button", { name: /Retry/i }));
    await waitFor(() => {
      expect(
        screen.getByRole("link", { name: /Open Key Vault Settings/i })
      ).toHaveAttribute("href", "/onboarding");
    });
  });
});

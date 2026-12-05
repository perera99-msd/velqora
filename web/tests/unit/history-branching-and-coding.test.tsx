import React from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError, VelqoraApiClient } from "@/lib/api/client";
import type {
  ChatFolder,
  ChatThread,
  KeyMetadata,
  ModelCatalogResponse,
} from "@/lib/api/types";
import { ChatWorkspace } from "@/features/chat/chat-workspace";

const UNLOCKED_KEYS: KeyMetadata[] = [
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

const RICH_CATALOG: ModelCatalogResponse = {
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
      provider_terms: {
        training_policy: "trains_on_free_data",
        commercial_ok: false,
        prototyping_only: false,
        quota_note: "Recurring console quotas (1M context)",
      },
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
      provider_terms: {
        training_policy: "zero_training",
        commercial_ok: true,
        prototyping_only: false,
        quota_note: "10,000 Neurons/day hard stop",
      },
    },
    {
      model_id: "nvidia/nemotron-coder",
      display_name: "Nemotron Coder",
      provider_id: "nvidia-nim",
      provider_name: "NVIDIA NIM",
      tier: "tier_2",
      capabilities: ["text", "coding"],
      context_window: 128000,
      default_enabled: true,
      user_has_key: false,
      user_key_status: "none",
      provider_terms: {
        training_policy: "zero_training",
        commercial_ok: false,
        prototyping_only: true,
        quota_note: "~40 RPM across open models",
      },
    },
  ],
};

describe("Sprint 3 Part B: Persistent Sidebar, Branching, Recovery, Badges & Coding Diff", () => {
  it("supports folder CRUD, thread search (?q=...), pin/move/delete, and < 1 / 2 > sibling branches", async () => {
    const user = userEvent.setup();
    const client = new VelqoraApiClient("http://api.test");

    const folderA: ChatFolder = {
      folder_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
      name: "Backend Specs",
      sort_order: 0,
      created_at: "2026-12-05T00:00:00Z",
      updated_at: "2026-12-05T00:00:00Z",
    };
    const thread1: ChatThread = {
      thread_id: "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
      folder_id: null,
      title: "RLS Policy Notes",
      agent_mode: "general",
      pinned: false,
      archived_at: null,
      created_at: "2026-12-05T00:00:00Z",
      updated_at: "2026-12-05T00:00:00Z",
    };

    vi.spyOn(client, "listFolders").mockResolvedValue({ folders: [] });
    const listThreadsSpy = vi
      .spyOn(client, "listThreads")
      .mockResolvedValue({ threads: [thread1], total: 1, limit: 50, offset: 0 });
    vi.spyOn(client, "createFolder").mockResolvedValue(folderA);
    vi.spyOn(client, "updateFolder").mockImplementation(async (_id, body) => ({
      ...folderA,
      name: body.name ?? folderA.name,
    }));
    vi.spyOn(client, "deleteFolder").mockResolvedValue({
      folder_id: folderA.folder_id,
      deleted: true,
    });
    vi.spyOn(client, "updateThread").mockImplementation(async (_id, body) => ({
      ...thread1,
      title: body.title ?? thread1.title,
      folder_id: body.folder_id !== undefined ? body.folder_id : thread1.folder_id,
      pinned: body.pinned ?? thread1.pinned,
    }));
    vi.spyOn(client, "deleteThread").mockResolvedValue({
      thread_id: thread1.thread_id,
      deleted: true,
    });
    vi.spyOn(client, "getThread").mockResolvedValue({
      thread: thread1,
      messages: [
        {
          message_id: "m-user-1",
          thread_id: thread1.thread_id,
          parent_message_id: null,
          role: "user",
          content: "First question",
          status: "completed",
          provider_id: null,
          model_id: null,
          provider_error_code: null,
          metadata_json: {},
          created_at: "2026-12-05T00:00:01Z",
        },
        {
          message_id: "m-asst-1",
          thread_id: thread1.thread_id,
          parent_message_id: "m-user-1",
          role: "assistant",
          content: "First answer",
          status: "completed",
          provider_id: "groq",
          model_id: "openai/gpt-oss-120b",
          provider_error_code: null,
          metadata_json: {},
          created_at: "2026-12-05T00:00:02Z",
        },
      ],
      branch_groups: {
        root: ["m-user-1"],
        "m-user-1": ["m-asst-1"],
      },
    });
    const branchSpy = vi.spyOn(client, "branchMessage").mockResolvedValue({
      message_id: "m-user-2",
      thread_id: thread1.thread_id,
      parent_message_id: null,
      role: "user",
      content: "Edited second branch question",
      status: "completed",
      provider_id: null,
      model_id: null,
      provider_error_code: null,
      metadata_json: {},
      created_at: "2026-12-05T00:00:05Z",
    });
    vi.spyOn(client, "streamChatCompletion").mockImplementation(
      async (_body, callbacks) => {
        callbacks.onDelta?.("Second branch answer");
        callbacks.onDone?.();
      }
    );

    render(
      <ChatWorkspace
        client={client}
        keys={UNLOCKED_KEYS}
        skipModelsFetch
        skipHistoryFetch={false}
      />
    );

    // Wait for initial thread list
    await screen.findByText("RLS Policy Notes");

    // 1. Create folder -> Rename folder
    await user.click(screen.getByRole("button", { name: "New folder" }));
    await user.type(screen.getByPlaceholderText("Folder name"), "Backend Specs");
    await user.click(screen.getByRole("button", { name: "Save new folder" }));
    await screen.findByTestId(`folder-item-${folderA.folder_id}`);

    await user.click(
      screen.getByRole("button", { name: "Rename folder Backend Specs" })
    );
    const renameFolderInput = screen.getByLabelText(
      "Rename folder Backend Specs"
    );
    await user.clear(renameFolderInput);
    await user.type(renameFolderInput, "Core Specs");
    await user.click(
      screen.getByRole("button", { name: "Confirm rename folder Backend Specs" })
    );
    await waitFor(() => {
      expect(
        screen.getByTestId(`folder-item-${folderA.folder_id}`)
      ).toHaveTextContent("Core Specs");
    });

    // 2. Pin thread & move thread into folder
    await user.click(
      screen.getByRole("button", { name: "Pin conversation RLS Policy Notes" })
    );
    await screen.findByText("Pinned");

    await user.selectOptions(
      screen.getByLabelText("Move conversation RLS Policy Notes to folder"),
      folderA.folder_id
    );

    // 3. Debounced search (?q=...)
    await user.type(screen.getByTestId("thread-search-input"), "pgvector");
    await waitFor(() => {
      expect(listThreadsSpy).toHaveBeenCalledWith({ q: "pgvector" });
    });

    // 4. Select thread -> Edit user message -> Creates branch & shows < 2 / 2 > switcher
    await user.click(screen.getByText("RLS Policy Notes"));
    await screen.findByText("First answer");

    await user.click(screen.getByRole("button", { name: "Edit message" }));
    const editArea = screen.getByLabelText("Edit message to create branch");
    await user.clear(editArea);
    await user.type(editArea, "Edited second branch question");
    await user.click(screen.getByRole("button", { name: "Save & Branch" }));

    await waitFor(() => {
      expect(branchSpy).toHaveBeenCalledWith(thread1.thread_id, "m-user-1", {
        content: "Edited second branch question",
        role: "user",
      });
      expect(screen.getByText("Second branch answer")).toBeInTheDocument();
    });

    const branchIndicator = screen.getByTestId("branch-indicator");
    expect(branchIndicator).toHaveTextContent("2 / 2");

    // Switch back to branch 1 / 2 -> shows original question & answer
    await user.click(screen.getByRole("button", { name: "Previous branch" }));
    expect(screen.getByTestId("branch-indicator")).toHaveTextContent("1 / 2");
    expect(screen.getByText("First answer")).toBeInTheDocument();

    // 5. Delete folder (confirm) & delete thread (confirm)
    await user.click(
      screen.getByRole("button", { name: "Delete folder Core Specs" })
    );
    await user.click(
      screen.getByRole("button", { name: "Confirm delete folder Core Specs" })
    );
    await waitFor(() => {
      expect(
        screen.queryByTestId(`folder-item-${folderA.folder_id}`)
      ).not.toBeInTheDocument();
    });

    await user.click(
      screen.getByRole("button", { name: "Delete conversation RLS Policy Notes" })
    );
    await user.click(
      screen.getByRole("button", {
        name: "Confirm delete conversation RLS Policy Notes",
      })
    );
    await waitFor(() => {
      expect(screen.queryByText("RLS Policy Notes")).not.toBeInTheDocument();
    });
  });

  it("renders interrupted mid-stream recovery banner preserving partial tokens for Continue & Retry from Scratch", async () => {
    const user = userEvent.setup();
    const client = new VelqoraApiClient("http://api.test");

    // 1st call: mid-stream drop after partial tokens
    vi.spyOn(client, "streamChatCompletion")
      .mockImplementationOnce(async (_body, callbacks) => {
        callbacks.onDelta?.("Partial architectural analysis ");
        callbacks.onStreamError?.({
          code: "STREAM_INTERRUPTED",
          provider_error_code: "TIMEOUT",
          message: "Upstream stream interrupted.",
        });
        callbacks.onDone?.();
      })
      // 2nd call: Continue with Another Model
      .mockImplementationOnce(async (_body, callbacks) => {
        callbacks.onDelta?.("continued seamlessly to completion.");
        callbacks.onDone?.();
      })
      // 3rd call: Retry from Scratch (via Regenerate / sibling branch)
      .mockImplementationOnce(async (_body, callbacks) => {
        callbacks.onDelta?.("Fresh clean branch response.");
        callbacks.onDone?.();
      });

    render(
      <ChatWorkspace client={client} keys={UNLOCKED_KEYS} skipModelsFetch />
    );

    await user.type(
      screen.getByLabelText(/Prompt message/i),
      "Explain envelope encryption"
    );
    await user.click(screen.getByRole("button", { name: /Send/i }));

    // Partial output is preserved alongside inline recovery banner
    const banner = await screen.findByTestId("interrupted-recovery-banner");
    expect(banner).toHaveTextContent(/TIMEOUT/);
    expect(
      screen.getByText(/Partial architectural analysis/)
    ).toBeInTheDocument();

    // Click "Continue with Another Model" -> appends continuation onto preserved partial text
    await user.click(
      within(banner).getByRole("button", {
        name: /Continue with Another Model/i,
      })
    );
    await waitFor(() => {
      expect(
        screen.getByText(
          "Partial architectural analysis continued seamlessly to completion."
        )
      ).toBeInTheDocument();
    });

    // Click "Regenerate" to verify clean sibling assistant branch (< 1 / 2 >)
    await user.click(
      screen.getByRole("button", { name: /Regenerate response branch/i })
    );
    await waitFor(() => {
      expect(
        screen.getByText("Fresh clean branch response.")
      ).toBeInTheDocument();
    });
    expect(screen.getByTestId("branch-indicator")).toHaveTextContent("2 / 2");
  });

  it("renders provider-term badges, disables incompatible models in Vision mode, and handles 422 compatibility errors", async () => {
    const user = userEvent.setup();
    const client = new VelqoraApiClient("http://api.test");
    vi.spyOn(client, "streamChatCompletion").mockRejectedValueOnce(
      new ApiError({
        status: 422,
        code: "INCOMPATIBLE_MODEL",
        message: "Selected model lacks required capability: vision_in.",
        missingCapabilities: ["vision_in"],
        compatibleModels: ["google-ai-studio/gemini-3.8-flash"],
        autoModeAvailable: true,
      })
    );

    render(
      <ChatWorkspace
        client={client}
        keys={UNLOCKED_KEYS}
        initialCatalog={RICH_CATALOG}
        skipHistoryFetch
      />
    );

    // Open Model Terms & Picker sheet -> inspect provider-term badges
    await user.click(screen.getByTestId("open-model-picker-btn"));
    const sheet = screen.getByTestId("model-picker-sheet");
    expect(within(sheet).getAllByText("Zero-Training").length).toBeGreaterThan(0);
    expect(
      within(sheet).getByText("Training Outside EEA/UK/CH")
    ).toBeInTheDocument();
    expect(within(sheet).getByText("Commercial OK")).toBeInTheDocument();
    expect(within(sheet).getByText("Prototyping Only")).toBeInTheDocument();
    expect(within(sheet).getByText("Quota Cutoff Warning")).toBeInTheDocument();

    // Switch to Vision mode -> GPT-OSS 120B (no vision_in) becomes disabled with tooltip
    await user.click(screen.getByRole("tab", { name: /Vision & Multimodal/i }));
    const disabledBtn = screen.getByTestId("picker-model-openai/gpt-oss-120b");
    expect(disabledBtn).toBeDisabled();
    expect(screen.getAllByText(/missing vision_in capability/i).length).toBeGreaterThan(
      0
    );

    // Select compatible Gemini model -> toolbar shows provider-term badge bar
    await user.click(screen.getByTestId("picker-model-gemini-3.8-flash"));
    expect(
      screen.getByText("Recurring console quotas (1M context)")
    ).toBeInTheDocument();

    // Trigger simulated 422 INCOMPATIBLE_MODEL error -> one-click Switch to Auto Mode
    await user.type(screen.getByLabelText(/Prompt message/i), "Inspect chart");
    await user.click(screen.getByRole("button", { name: /Send/i }));

    const errBanner = await screen.findByTestId("chat-error-banner");
    expect(errBanner).toHaveTextContent("google-ai-studio/gemini-3.8-flash");
    await user.click(
      within(errBanner).getByRole("button", { name: /Switch to Auto Mode/i })
    );
    expect(
      (screen.getByLabelText(/Model routing selection/i) as HTMLSelectElement)
        .value
    ).toBe("auto");
  });

  it("renders General Chat intent delegation cards (compatible vs missing-key) and Coding Agent diff/artifact viewer", async () => {
    const user = userEvent.setup();
    const previewSpy = vi.fn();

    render(
      <ChatWorkspace
        keys={UNLOCKED_KEYS}
        skipModelsFetch
        onPreviewArtifact={previewSpy}
        initialMessages={[
          {
            id: "u1",
            role: "user",
            content: "Generate an image and analyze my CSV",
          },
          {
            id: "a1",
            role: "assistant",
            content: "Here is a studio recommendation:",
            meta: {
              provider_id: "groq",
              model_id: "openai/gpt-oss-120b",
              tier: "tier_1",
              agent_mode: "general",
              failover_count: 0,
              recovered_midstream: false,
              failover_events: [],
              delegation: {
                intent: "data_analysis",
                target_agent: "data_analyst",
                target_studio_label: "Data & Excel Analyst",
                has_compatible_key: true,
                cta_route: "/workspace?agent=data_analyst",
                cta_label: "Open in Data & Excel Analyst →",
              },
            },
          },
          {
            id: "u2",
            role: "user",
            content: "Render a FLUX wallpaper",
          },
          {
            id: "a2",
            role: "assistant",
            content:
              "Patch and HTML preview:\n\n```diff\n--- a/app.ts\n+++ b/app.ts\n@@ -1,2 +1,2 @@\n-const port = 3000;\n+const port = 8080;\n```\n\n```html\n<section><h1>Hello Artifact</h1></section>\n```",
            meta: {
              provider_id: "groq",
              model_id: "openai/gpt-oss-120b",
              tier: "tier_1",
              agent_mode: "general",
              failover_count: 0,
              recovered_midstream: false,
              failover_events: [],
              delegation: {
                intent: "image_gen",
                target_agent: "image_studio",
                target_studio_label: "Image Studio",
                has_compatible_key: false,
                recommended_providers: ["cloudflare-workers-ai"],
                onboarding_route: "/onboarding",
              },
            },
          },
        ]}
      />
    );

    // 1. Compatible delegation card switches workspace agent mode on click
    const readyCard = screen.getByTestId("intent-delegation-card");
    expect(readyCard).toHaveTextContent("Data & Excel Analyst");

    // 2. Missing-key upsell card lists Cloudflare Workers AI and links to /onboarding
    const missingCard = screen.getByTestId("intent-missing-key-card");
    expect(missingCard).toHaveTextContent(/Cloudflare Workers AI/i);
    expect(
      within(missingCard).getByRole("link", { name: /Connect Free Key/i })
    ).toHaveAttribute("href", "/onboarding");

    // 3. Coding diff viewer toggles between Unified and Side-by-side
    const diffViewer = screen.getByTestId("coding-diff-viewer");
    expect(screen.getByTestId("diff-unified-list")).toBeInTheDocument();
    await user.click(
      within(diffViewer).getByRole("button", { name: /Side-by-side/i })
    );
    expect(screen.getByTestId("diff-split-grid")).toBeInTheDocument();

    // 4. Preview Artifact trigger stages artifact for Zone 2 sandbox hook
    await user.click(screen.getByTestId("preview-artifact-trigger"));
    expect(previewSpy).toHaveBeenCalledWith({
      language: "html",
      content: "<section><h1>Hello Artifact</h1></section>",
    });
    expect(screen.getByTestId("artifact-preview-hook")).toHaveTextContent(
      "html"
    );
  });
});

"use client";

import * as React from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowDown,
  Bot,
  ChevronLeft,
  ChevronRight,
  Eye,
  GitBranch,
  KeyRound,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  RefreshCw,
  Send,
  Shield,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { ApiError, apiClient, type VelqoraApiClient } from "@/lib/api/client";
import { formatFailoverNotice } from "@/lib/api/sse-stream";
import type {
  CatalogModelItem,
  ChatFolder,
  ChatMessageRecord,
  ChatThread,
  KeyMetadata,
  ModelCatalogResponse,
  VelqoraRouteMeta,
} from "@/lib/api/types";
import {
  getProviderDisplayName,
  getTier1GateStatus,
} from "@/lib/providers/config";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  ThreadSidebar,
  type FolderFilter,
} from "@/components/workspace/ThreadSidebar";
import { HubPowerMeter } from "@/features/onboarding/hub-power-meter";
import {
  AGENT_MODES,
  getAgentMode,
  type AgentModeId,
} from "./agent-modes";
import { IntentRedirectionCard } from "./intent-delegation-card";
import {
  MarkdownRenderer,
  type ArtifactPreviewRequest,
} from "./markdown-renderer";
import {
  ModelCatalogSheet,
  ProviderTermsBadgeBar,
  evaluateModelCompatibility,
  resolveProviderTerms,
} from "./model-badges";

export interface ChatUiMessage {
  id: string;
  parentMessageId?: string | null;
  role: "user" | "assistant";
  content: string;
  status?: "completed" | "streaming" | "interrupted" | "error";
  providerErrorCode?: string | null;
  meta?: VelqoraRouteMeta | null;
  isStreaming?: boolean;
  persisted?: boolean;
}

export interface ChatUiError {
  status: number;
  code: string;
  message: string;
  retryAfterSeconds?: number | null;
  missingCapabilities?: string[];
  compatibleModels?: string[];
  autoModeAvailable?: boolean;
}

interface VisibleBranchNode {
  message: ChatUiMessage;
  parentKey: string;
  siblingIndex: number;
  siblingCount: number;
  siblingIds: string[];
}

function nextMessageId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `msg-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
}

function normalizeInitialMessages(items: ChatUiMessage[]): ChatUiMessage[] {
  return items.map((item, idx) => ({
    ...item,
    parentMessageId:
      item.parentMessageId !== undefined
        ? item.parentMessageId
        : idx === 0
          ? null
          : items[idx - 1].id,
    status: item.status ?? (item.isStreaming ? "streaming" : "completed"),
  }));
}

function mapRecordToUiMessage(rec: ChatMessageRecord): ChatUiMessage {
  const metaJson = rec.metadata_json ?? {};
  const hasRouteMeta = Boolean(rec.provider_id && rec.model_id);
  const meta: VelqoraRouteMeta | null = hasRouteMeta
    ? {
        provider_id: rec.provider_id ?? "unknown",
        model_id: rec.model_id ?? "unknown",
        tier: typeof metaJson.tier === "string" ? metaJson.tier : "tier_1",
        agent_mode:
          typeof metaJson.agent_mode === "string" ? metaJson.agent_mode : "general",
        failover_count:
          typeof metaJson.failover_count === "number" ? metaJson.failover_count : 0,
        recovered_midstream: Boolean(metaJson.recovered_midstream),
        failover_events: Array.isArray(metaJson.failover_events)
          ? metaJson.failover_events
          : [],
        provider_terms: metaJson.provider_terms,
        delegation: metaJson.delegation ?? null,
      }
    : metaJson.delegation
      ? {
          provider_id: "auto",
          model_id: "auto",
          tier: "tier_1",
          agent_mode: "general",
          failover_count: 0,
          recovered_midstream: false,
          failover_events: [],
          delegation: metaJson.delegation,
        }
      : null;

  return {
    id: rec.message_id,
    parentMessageId: rec.parent_message_id,
    role: rec.role === "assistant" ? "assistant" : "user",
    content: rec.content,
    status: rec.status,
    providerErrorCode: rec.provider_error_code,
    meta,
    isStreaming: rec.status === "streaming",
    persisted: true,
  };
}

function computeVisibleBranchPath(
  allMessages: ChatUiMessage[],
  selectedByParent: Record<string, string>
): VisibleBranchNode[] {
  if (allMessages.length === 0) {
    return [];
  }
  const byParent = new Map<string, ChatUiMessage[]>();
  for (const msg of allMessages) {
    const key = msg.parentMessageId ?? "root";
    const list = byParent.get(key) ?? [];
    list.push(msg);
    byParent.set(key, list);
  }

  const path: VisibleBranchNode[] = [];
  const visited = new Set<string>();
  let currentParent = "root";

  while (true) {
    const siblings = byParent.get(currentParent);
    if (!siblings || siblings.length === 0) {
      break;
    }
    const preferredId = selectedByParent[currentParent];
    let chosenIdx = siblings.findIndex((s) => s.id === preferredId);
    if (chosenIdx < 0) {
      chosenIdx = siblings.length - 1;
    }
    const chosen = siblings[chosenIdx];
    if (visited.has(chosen.id)) {
      break;
    }
    visited.add(chosen.id);
    path.push({
      message: chosen,
      parentKey: currentParent,
      siblingIndex: chosenIdx,
      siblingCount: siblings.length,
      siblingIds: siblings.map((s) => s.id),
    });
    currentParent = chosen.id;
  }

  return path;
}

export function ChatWorkspace({
  client = apiClient,
  keys,
  initialCatalog = null,
  initialMessages = [],
  initialFolders = [],
  initialThreads = [],
  initialActiveThreadId = null,
  initialStreaming = false,
  initialError = null,
  skipModelsFetch = false,
  skipHistoryFetch,
  onPreviewArtifact,
}: {
  client?: VelqoraApiClient;
  keys: KeyMetadata[];
  initialCatalog?: ModelCatalogResponse | null;
  initialMessages?: ChatUiMessage[];
  initialFolders?: ChatFolder[];
  initialThreads?: ChatThread[];
  initialActiveThreadId?: string | null;
  initialStreaming?: boolean;
  initialError?: ChatUiError | null;
  skipModelsFetch?: boolean;
  skipHistoryFetch?: boolean;
  onPreviewArtifact?: (artifact: ArtifactPreviewRequest) => void;
}) {
  const shouldSkipHistory = skipHistoryFetch ?? skipModelsFetch;

  const [agentMode, setAgentMode] = React.useState<AgentModeId>("general");
  const [selectedModel, setSelectedModel] = React.useState<string>("auto");
  const [privacyShield, setPrivacyShield] = React.useState<boolean>(false);
  const [catalog, setCatalog] = React.useState<ModelCatalogResponse | null>(
    initialCatalog
  );

  // Persistent folders, threads, and branched messages
  const [folders, setFolders] = React.useState<ChatFolder[]>(initialFolders);
  const [threads, setThreads] = React.useState<ChatThread[]>(initialThreads);
  const [activeThreadId, setActiveThreadId] = React.useState<string | null>(
    initialActiveThreadId
  );
  const [selectedFolderFilter, setSelectedFolderFilter] =
    React.useState<FolderFilter>("all");
  const [searchQuery, setSearchQuery] = React.useState("");
  const [debouncedSearch, setDebouncedSearch] = React.useState("");
  const [historyLoading, setHistoryLoading] = React.useState(false);
  const [desktopSidebarOpen, setDesktopSidebarOpen] = React.useState(true);

  const [allMessages, setAllMessages] = React.useState<ChatUiMessage[]>(() =>
    normalizeInitialMessages(initialMessages)
  );
  const [selectedBranchByParent, setSelectedBranchByParent] = React.useState<
    Record<string, string>
  >({});
  const [editingMessageId, setEditingMessageId] = React.useState<string | null>(
    null
  );
  const [editingMessageContent, setEditingMessageContent] = React.useState("");

  const [draft, setDraft] = React.useState("");
  const [isStreaming, setIsStreaming] = React.useState(initialStreaming);
  const [chatError, setChatError] = React.useState<ChatUiError | null>(
    initialError
  );
  const [retryCountdown, setRetryCountdown] = React.useState<number>(
    initialError?.retryAfterSeconds ?? 0
  );
  const [liveStatus, setLiveStatus] = React.useState<string>("");
  const [mobileNavOpen, setMobileNavOpen] = React.useState(false);
  const [modelSheetOpen, setModelSheetOpen] = React.useState(false);
  const [showPowerMeter, setShowPowerMeter] = React.useState(false);
  const [showJumpToLatest, setShowJumpToLatest] = React.useState(false);
  const [stagedArtifact, setStagedArtifact] =
    React.useState<ArtifactPreviewRequest | null>(null);

  const abortControllerRef = React.useRef<AbortController | null>(null);
  const lastPromptRef = React.useRef<string>("");
  const scrollContainerRef = React.useRef<HTMLDivElement | null>(null);
  const shouldAutoScrollRef = React.useRef<boolean>(true);
  const tabRefs = React.useRef<Array<HTMLButtonElement | null>>([]);

  const gate = React.useMemo(() => getTier1GateStatus(keys), [keys]);
  const activeAgent = getAgentMode(agentMode);

  const visibleBranchNodes = React.useMemo(
    () => computeVisibleBranchPath(allMessages, selectedBranchByParent),
    [allMessages, selectedBranchByParent]
  );
  const visibleMessages = React.useMemo(
    () => visibleBranchNodes.map((n) => n.message),
    [visibleBranchNodes]
  );

  // Debounce search query (`?q=...`)
  React.useEffect(() => {
    const handle = window.setTimeout(() => {
      setDebouncedSearch(searchQuery);
    }, 180);
    return () => window.clearTimeout(handle);
  }, [searchQuery]);

  // Fetch model catalog
  React.useEffect(() => {
    if (skipModelsFetch || initialCatalog !== null) {
      return;
    }
    let active = true;
    void client
      .listModels()
      .then((res) => {
        if (active) {
          setCatalog(res);
        }
      })
      .catch(() => {
        // Non-blocking: Auto Mode remains ready
      });
    return () => {
      active = false;
    };
  }, [client, initialCatalog, skipModelsFetch]);

  // Fetch folders once on mount
  React.useEffect(() => {
    if (shouldSkipHistory) {
      return;
    }
    let active = true;
    void client
      .listFolders()
      .then((res) => {
        if (active) {
          setFolders(res.folders);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [client, shouldSkipHistory]);

  // Fetch threads on mount & whenever debounced search changes
  React.useEffect(() => {
    if (shouldSkipHistory) {
      return;
    }
    let active = true;
    setHistoryLoading(true);
    void client
      .listThreads({ q: debouncedSearch || undefined })
      .then((res) => {
        if (active) {
          setThreads(res.threads);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (active) {
          setHistoryLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [client, debouncedSearch, shouldSkipHistory]);

  React.useEffect(() => {
    if (retryCountdown <= 0) {
      return;
    }
    const timer = window.setInterval(() => {
      setRetryCountdown((prev) => (prev > 1 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [retryCountdown]);

  React.useEffect(() => {
    if (!shouldAutoScrollRef.current || !scrollContainerRef.current) {
      return;
    }
    const el = scrollContainerRef.current;
    el.scrollTop = el.scrollHeight;
  }, [visibleMessages]);

  React.useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
    };
  }, []);

  const chatModels = React.useMemo<CatalogModelItem[]>(() => {
    if (!catalog) {
      return [];
    }
    return catalog.models.filter(
      (m) =>
        m.default_enabled &&
        (m.capabilities.includes("text") ||
          m.capabilities.includes("image_gen"))
    );
  }, [catalog]);

  const groupedSelectModels = React.useMemo(() => {
    const groups = new Map<
      string,
      { providerName: string; items: CatalogModelItem[] }
    >();
    for (const m of chatModels) {
      const g = groups.get(m.provider_id) ?? {
        providerName: m.provider_name,
        items: [],
      };
      g.items.push(m);
      groups.set(m.provider_id, g);
    }
    return Array.from(groups.entries());
  }, [chatModels]);

  const missingKeyModelsCount = React.useMemo(
    () =>
      chatModels.filter(
        (m) => !m.user_has_key || m.user_key_status !== "active"
      ).length,
    [chatModels]
  );

  const selectedModelMeta = chatModels.find(
    (m) => m.model_id === selectedModel
  );
  const selectedModelTerms = React.useMemo(
    () => resolveProviderTerms(selectedModelMeta),
    [selectedModelMeta]
  );

  // --- Folder & Thread Sidebar Handlers ---

  const handleCreateFolder = async (name: string) => {
    try {
      const created = await client.createFolder({
        name,
        sort_order: folders.length,
      });
      setFolders((prev) => [...prev, created]);
      setLiveStatus(`Created folder ${created.name}.`);
    } catch (err) {
      if (err instanceof ApiError) {
        setLiveStatus(err.message);
      }
    }
  };

  const handleRenameFolder = async (folderId: string, name: string) => {
    try {
      const updated = await client.updateFolder(folderId, { name });
      setFolders((prev) =>
        prev.map((f) => (f.folder_id === folderId ? updated : f))
      );
      setLiveStatus(`Renamed folder to ${updated.name}.`);
    } catch (err) {
      if (err instanceof ApiError) {
        setLiveStatus(err.message);
      }
    }
  };

  const handleDeleteFolder = async (folderId: string) => {
    try {
      await client.deleteFolder(folderId);
      setFolders((prev) => prev.filter((f) => f.folder_id !== folderId));
      setThreads((prev) =>
        prev.map((t) =>
          t.folder_id === folderId ? { ...t, folder_id: null } : t
        )
      );
      if (selectedFolderFilter === folderId) {
        setSelectedFolderFilter("all");
      }
      setLiveStatus("Deleted folder.");
    } catch (err) {
      if (err instanceof ApiError) {
        setLiveStatus(err.message);
      }
    }
  };

  const handleSelectThread = async (threadId: string) => {
    try {
      const detail = await client.getThread(threadId);
      setActiveThreadId(detail.thread.thread_id);
      const matchingMode = AGENT_MODES.find(
        (m) => m.id === detail.thread.agent_mode
      );
      if (matchingMode) {
        setAgentMode(matchingMode.id);
      }
      setAllMessages(detail.messages.map(mapRecordToUiMessage));
      setSelectedBranchByParent({});
      setChatError(null);
      setMobileNavOpen(false);
      setLiveStatus(`Opened conversation ${detail.thread.title}.`);
    } catch (err) {
      if (err instanceof ApiError) {
        setLiveStatus(err.message);
      }
    }
  };

  const handleNewChat = async () => {
    if (isStreaming) {
      handleStopStream();
    }
    setAllMessages([]);
    setSelectedBranchByParent({});
    setEditingMessageId(null);
    setChatError(null);
    setRetryCountdown(0);

    const targetFolder =
      selectedFolderFilter !== "all" && selectedFolderFilter !== "unfiled"
        ? selectedFolderFilter
        : null;

    if (!shouldSkipHistory) {
      try {
        const created = await client.createThread({
          title: "New Chat",
          agent_mode: agentMode,
          folder_id: targetFolder,
        });
        setThreads((prev) => [created, ...prev]);
        setActiveThreadId(created.thread_id);
        setLiveStatus("Created a new conversation.");
        return;
      } catch {
        // Graceful fallback to local stage when offline or unmocked
      }
    }
    setActiveThreadId(null);
    setLiveStatus("Started a new conversation.");
  };

  const handleRenameThread = async (threadId: string, title: string) => {
    try {
      const updated = await client.updateThread(threadId, { title });
      setThreads((prev) =>
        prev.map((t) => (t.thread_id === threadId ? updated : t))
      );
      setLiveStatus(`Renamed conversation to ${updated.title}.`);
    } catch (err) {
      if (err instanceof ApiError) {
        setLiveStatus(err.message);
      }
    }
  };

  const handleTogglePinThread = async (thread: ChatThread) => {
    try {
      const updated = await client.updateThread(thread.thread_id, {
        pinned: !thread.pinned,
      });
      setThreads((prev) =>
        prev.map((t) => (t.thread_id === thread.thread_id ? updated : t))
      );
      setLiveStatus(
        updated.pinned
          ? `Pinned ${updated.title}.`
          : `Unpinned ${updated.title}.`
      );
    } catch (err) {
      if (err instanceof ApiError) {
        setLiveStatus(err.message);
      }
    }
  };

  const handleMoveThread = async (
    threadId: string,
    folderId: string | null
  ) => {
    try {
      const updated = await client.updateThread(threadId, {
        folder_id: folderId,
      });
      setThreads((prev) =>
        prev.map((t) => (t.thread_id === threadId ? updated : t))
      );
      setLiveStatus("Updated conversation folder.");
    } catch (err) {
      if (err instanceof ApiError) {
        setLiveStatus(err.message);
      }
    }
  };

  const handleDeleteThread = async (threadId: string) => {
    try {
      await client.deleteThread(threadId);
      setThreads((prev) => prev.filter((t) => t.thread_id !== threadId));
      if (activeThreadId === threadId) {
        setActiveThreadId(null);
        setAllMessages([]);
        setSelectedBranchByParent({});
      }
      setLiveStatus("Deleted conversation.");
    } catch (err) {
      if (err instanceof ApiError) {
        setLiveStatus(err.message);
      }
    }
  };

  // --- Scroll & Keyboard Navigation ---

  const handleScrollFeed = () => {
    const el = scrollContainerRef.current;
    if (!el) {
      return;
    }
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const nearBottom = distanceFromBottom <= 48;
    shouldAutoScrollRef.current = nearBottom;
    setShowJumpToLatest(!nearBottom && visibleMessages.length > 0);
  };

  const jumpToLatest = () => {
    if (!scrollContainerRef.current) {
      return;
    }
    shouldAutoScrollRef.current = true;
    scrollContainerRef.current.scrollTop =
      scrollContainerRef.current.scrollHeight;
    setShowJumpToLatest(false);
  };

  const handleAgentTabKeyDown = (
    event: React.KeyboardEvent<HTMLButtonElement>,
    index: number
  ) => {
    let nextIdx: number | null = null;
    if (event.key === "ArrowDown" || event.key === "ArrowRight") {
      nextIdx = (index + 1) % AGENT_MODES.length;
    } else if (event.key === "ArrowUp" || event.key === "ArrowLeft") {
      nextIdx = (index - 1 + AGENT_MODES.length) % AGENT_MODES.length;
    } else if (event.key === "Home") {
      nextIdx = 0;
    } else if (event.key === "End") {
      nextIdx = AGENT_MODES.length - 1;
    }
    if (nextIdx !== null) {
      event.preventDefault();
      const target = AGENT_MODES[nextIdx];
      setAgentMode(target.id);
      setLiveStatus(`Switched agent mode to ${target.name}.`);
      tabRefs.current[nextIdx]?.focus();
    }
  };

  const handleStopStream = () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    setIsStreaming(false);
    setAllMessages((prev) =>
      prev.map((m) =>
        m.isStreaming ? { ...m, isStreaming: false, status: "completed" } : m
      )
    );
    setLiveStatus("Generation stopped.");
  };

  // --- Core Streaming, Branching & Recovery Execution ---

  const streamIntoAssistantNode = async (params: {
    assistantId: string;
    historyPayload: Array<{ role: "user" | "assistant"; content: string }>;
    threadId?: string | null;
    parentMessageId?: string | null;
    continueMessageId?: string | null;
    persistBranchFromMessageId?: string | null;
    overrideModel?: string;
  }) => {
    const controller = new AbortController();
    abortControllerRef.current = controller;
    setIsStreaming(true);
    setChatError(null);
    setRetryCountdown(0);
    shouldAutoScrollRef.current = true;

    let accumulatedStream = "";
    let streamInterrupted = false;

    try {
      await client.streamChatCompletion(
        {
          model: params.overrideModel ?? selectedModel,
          messages: params.historyPayload,
          stream: true,
          agent_mode: agentMode,
          privacy_shield: privacyShield,
          thread_id: params.threadId ?? undefined,
          parent_message_id: params.parentMessageId ?? undefined,
          continue_message_id: params.continueMessageId ?? undefined,
        },
        {
          onMeta: (meta) => {
            setAllMessages((prev) =>
              prev.map((m) => {
                if (m.id !== params.assistantId) {
                  return m;
                }
                return {
                  ...m,
                  id: meta.assistant_message_id ?? m.id,
                  meta,
                };
              })
            );
            if (meta.assistant_message_id) {
              params.assistantId = meta.assistant_message_id;
            }
            const failoverMsg = formatFailoverNotice(meta);
            if (failoverMsg) {
              setLiveStatus(failoverMsg);
            } else {
              setLiveStatus(
                `Responding via ${getProviderDisplayName(meta.provider_id)} (${meta.model_id}).`
              );
            }
          },
          onDelta: (delta) => {
            accumulatedStream += delta;
            setAllMessages((prev) =>
              prev.map((m) =>
                m.id === params.assistantId
                  ? { ...m, content: `${m.content}${delta}` }
                  : m
              )
            );
          },
          onStreamError: (streamErr) => {
            streamInterrupted = true;
            const errCode =
              streamErr.provider_error_code ?? streamErr.code ?? "STREAM_INTERRUPTED";
            setAllMessages((prev) =>
              prev.map((m) =>
                m.id === params.assistantId
                  ? {
                      ...m,
                      isStreaming: false,
                      status: "interrupted",
                      providerErrorCode: errCode,
                    }
                  : m
              )
            );
            setLiveStatus(streamErr.message);
          },
          onDone: () => {
            setAllMessages((prev) =>
              prev.map((m) =>
                m.id === params.assistantId
                  ? {
                      ...m,
                      isStreaming: false,
                      status: streamInterrupted ? "interrupted" : "completed",
                      providerErrorCode: streamInterrupted
                        ? m.providerErrorCode
                        : null,
                    }
                  : m
              )
            );
          },
        },
        { signal: controller.signal }
      );

      if (
        !streamInterrupted &&
        params.persistBranchFromMessageId &&
        activeThreadId &&
        accumulatedStream.trim().length > 0
      ) {
        try {
          const saved = await client.branchMessage(
            activeThreadId,
            params.persistBranchFromMessageId,
            {
              content: accumulatedStream,
              role: "assistant",
            }
          );
          setAllMessages((prev) =>
            prev.map((m) =>
              m.id === params.assistantId
                ? { ...m, id: saved.message_id, persisted: true }
                : m
            )
          );
        } catch {
          // Keep streamed branch visible in UI even if optional sync fails
        }
      }

      if (!streamInterrupted) {
        setLiveStatus("Response complete.");
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setChatError({
          status: err.status,
          code: err.code,
          message: err.message,
          retryAfterSeconds: err.retryAfter,
          missingCapabilities: err.missingCapabilities,
          compatibleModels: err.compatibleModels,
          autoModeAvailable: err.autoModeAvailable,
        });
        if (err.status === 429) {
          setRetryCountdown(err.retryAfter ?? 60);
        }
        setLiveStatus(err.message);
      } else {
        setChatError({
          status: 0,
          code: "STREAM_ERROR",
          message: "Unexpected error while streaming response.",
        });
        setLiveStatus("Unexpected error while streaming response.");
      }
      setAllMessages((prev) =>
        prev.filter(
          (m) => !(m.id === params.assistantId && m.content.length === 0)
        )
      );
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
      setAllMessages((prev) =>
        prev.map((m) =>
          m.id === params.assistantId ? { ...m, isStreaming: false } : m
        )
      );
      setIsStreaming(false);
    }
  };

  const sendPrompt = async (promptText: string) => {
    const trimmed = promptText.trim();
    if (!trimmed || isStreaming) {
      return;
    }

    lastPromptRef.current = trimmed;
    const leafMsg =
      visibleMessages.length > 0
        ? visibleMessages[visibleMessages.length - 1]
        : null;
    const parentId = leafMsg ? leafMsg.id : null;

    const userMsgId = nextMessageId();
    const assistantMsgId = nextMessageId();

    const userMsg: ChatUiMessage = {
      id: userMsgId,
      parentMessageId: parentId,
      role: "user",
      content: trimmed,
      status: "completed",
      persisted: Boolean(activeThreadId),
    };
    const assistantPlaceholder: ChatUiMessage = {
      id: assistantMsgId,
      parentMessageId: userMsgId,
      role: "assistant",
      content: "",
      status: "streaming",
      meta: null,
      isStreaming: true,
      persisted: Boolean(activeThreadId),
    };

    const historyPayload = [
      ...visibleMessages
        .filter((m) => m.content.trim().length > 0)
        .map((m) => ({ role: m.role, content: m.content })),
      { role: "user" as const, content: trimmed },
    ];

    setAllMessages((prev) => [...prev, userMsg, assistantPlaceholder]);
    setSelectedBranchByParent((prev) => ({
      ...prev,
      [parentId ?? "root"]: userMsgId,
      [userMsgId]: assistantMsgId,
    }));
    setDraft("");
    setLiveStatus(`Streaming response using ${activeAgent.shortName}...`);

    await streamIntoAssistantNode({
      assistantId: assistantMsgId,
      historyPayload,
      threadId: activeThreadId,
      parentMessageId: leafMsg?.persisted ? leafMsg.id : null,
    });
  };

  const handleEditUserBranchSubmit = async (
    originalMsg: ChatUiMessage,
    e: React.FormEvent
  ) => {
    e.preventDefault();
    const trimmed = editingMessageContent.trim();
    if (!trimmed || isStreaming) {
      return;
    }
    setEditingMessageId(null);

    let branchedUserId = nextMessageId();
    const parentKey = originalMsg.parentMessageId ?? "root";

    if (activeThreadId) {
      try {
        const savedBranch = await client.branchMessage(
          activeThreadId,
          originalMsg.id,
          {
            content: trimmed,
            role: "user",
          }
        );
        branchedUserId = savedBranch.message_id;
      } catch {
        // Fallback to local branch ID when thread endpoint is unmocked
      }
    }

    const assistantMsgId = nextMessageId();
    const branchedUserMsg: ChatUiMessage = {
      id: branchedUserId,
      parentMessageId: originalMsg.parentMessageId ?? null,
      role: "user",
      content: trimmed,
      status: "completed",
      persisted: Boolean(activeThreadId),
    };
    const assistantPlaceholder: ChatUiMessage = {
      id: assistantMsgId,
      parentMessageId: branchedUserId,
      role: "assistant",
      content: "",
      status: "streaming",
      isStreaming: true,
      persisted: Boolean(activeThreadId),
    };

    const idxInVisible = visibleMessages.findIndex(
      (m) => m.id === originalMsg.id
    );
    const priorHistory =
      idxInVisible > 0
        ? visibleMessages
            .slice(0, idxInVisible)
            .filter((m) => m.content.trim().length > 0)
            .map((m) => ({ role: m.role, content: m.content }))
        : [];

    setAllMessages((prev) => [...prev, branchedUserMsg, assistantPlaceholder]);
    setSelectedBranchByParent((prev) => ({
      ...prev,
      [parentKey]: branchedUserId,
      [branchedUserId]: assistantMsgId,
    }));
    setLiveStatus("Created conversation branch and streaming reply...");

    await streamIntoAssistantNode({
      assistantId: assistantMsgId,
      historyPayload: [...priorHistory, { role: "user", content: trimmed }],
    });
  };

  const handleContinueInterrupted = async (interruptedMsg: ChatUiMessage) => {
    if (isStreaming) {
      return;
    }
    const idxInVisible = visibleMessages.findIndex(
      (m) => m.id === interruptedMsg.id
    );
    const priorMessages =
      idxInVisible > 0 ? visibleMessages.slice(0, idxInVisible) : [];

    const historyPayload = activeThreadId
      ? priorMessages
          .filter((m) => m.content.trim().length > 0)
          .map((m) => ({ role: m.role, content: m.content }))
      : [
          ...priorMessages
            .filter((m) => m.content.trim().length > 0)
            .map((m) => ({ role: m.role, content: m.content })),
          { role: "assistant" as const, content: interruptedMsg.content },
          {
            role: "user" as const,
            content:
              "Continue seamlessly from the exact point where your previous assistant message stopped. Do not repeat any words or characters already emitted.",
          },
        ];

    setAllMessages((prev) =>
      prev.map((m) =>
        m.id === interruptedMsg.id
          ? { ...m, isStreaming: true, status: "streaming" }
          : m
      )
    );
    setLiveStatus("Continuing interrupted response with next healthy model...");

    await streamIntoAssistantNode({
      assistantId: interruptedMsg.id,
      historyPayload,
      threadId: activeThreadId,
      parentMessageId: interruptedMsg.parentMessageId ?? null,
      continueMessageId:
        activeThreadId && interruptedMsg.persisted ? interruptedMsg.id : null,
      overrideModel: "auto",
    });
  };

  const handleRetryFromScratch = async (targetAsstMsg: ChatUiMessage) => {
    if (isStreaming) {
      return;
    }
    const idxInVisible = visibleMessages.findIndex(
      (m) => m.id === targetAsstMsg.id
    );
    const priorHistory =
      idxInVisible > 0
        ? visibleMessages
            .slice(0, idxInVisible)
            .filter((m) => m.content.trim().length > 0)
            .map((m) => ({ role: m.role, content: m.content }))
        : [];
    if (priorHistory.length === 0) {
      return;
    }

    const siblingAsstId = nextMessageId();
    const parentKey = targetAsstMsg.parentMessageId ?? "root";
    const siblingPlaceholder: ChatUiMessage = {
      id: siblingAsstId,
      parentMessageId: targetAsstMsg.parentMessageId ?? null,
      role: "assistant",
      content: "",
      status: "streaming",
      isStreaming: true,
      persisted: Boolean(activeThreadId),
    };

    setAllMessages((prev) => [...prev, siblingPlaceholder]);
    setSelectedBranchByParent((prev) => ({
      ...prev,
      [parentKey]: siblingAsstId,
    }));
    setLiveStatus("Retrying from scratch in a clean sibling branch...");

    await streamIntoAssistantNode({
      assistantId: siblingAsstId,
      historyPayload: priorHistory,
      persistBranchFromMessageId:
        activeThreadId && targetAsstMsg.persisted ? targetAsstMsg.id : null,
      overrideModel: "auto",
    });
  };

  const handleSwitchSibling = (
    parentKey: string,
    siblingIds: string[],
    nextIdx: number
  ) => {
    const clamped = Math.max(0, Math.min(nextIdx, siblingIds.length - 1));
    const chosenId = siblingIds[clamped];
    setSelectedBranchByParent((prev) => ({
      ...prev,
      [parentKey]: chosenId,
    }));
    setLiveStatus(`Switched to branch ${clamped + 1} of ${siblingIds.length}.`);
  };

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void sendPrompt(draft);
  };

  const handleComposerKeyDown = (
    event: React.KeyboardEvent<HTMLTextAreaElement>
  ) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void sendPrompt(draft);
    }
  };

  const handlePreviewArtifact = (artifact: ArtifactPreviewRequest) => {
    setStagedArtifact(artifact);
    onPreviewArtifact?.(artifact);
    setLiveStatus(`Prepared ${artifact.language} artifact preview.`);
  };

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-zinc-200 bg-white px-4 py-3 dark:border-zinc-800 dark:bg-zinc-900">
        <div className="flex items-start gap-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="lg:hidden"
            aria-expanded={mobileNavOpen}
            aria-controls="workspace-agent-panel"
            aria-label={mobileNavOpen ? "Close workspace sidebar" : "Open workspace sidebar"}
            onClick={() => setMobileNavOpen((prev) => !prev)}
          >
            {mobileNavOpen ? (
              <X className="h-4 w-4" aria-hidden="true" />
            ) : (
              <Menu className="h-4 w-4" aria-hidden="true" />
            )}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="hidden lg:inline-flex"
            aria-expanded={desktopSidebarOpen}
            aria-controls="workspace-agent-panel"
            aria-label={
              desktopSidebarOpen ? "Collapse sidebar" : "Expand sidebar"
            }
            onClick={() => setDesktopSidebarOpen((prev) => !prev)}
          >
            {desktopSidebarOpen ? (
              <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
            ) : (
              <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
            )}
          </Button>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <ShieldCheck
                className="h-4 w-4 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <Badge variant="success">Workspace Unlocked</Badge>
              <span className="text-xs text-zinc-600 dark:text-zinc-300">
                {gate.activeTier1Count} starter keys • {gate.powerPercent}% Hub Power
              </span>
            </div>
            <h1 className="mt-1 text-xl font-bold tracking-tight text-zinc-950 dark:text-zinc-50">
              VELQORA Multi-Agent Workspace
            </h1>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => setShowPowerMeter((prev) => !prev)}
            aria-expanded={showPowerMeter}
          >
            <Sparkles className="h-4 w-4" aria-hidden="true" />
            <span>{showPowerMeter ? "Hide Power Meter" : "Hub Power"}</span>
          </Button>
          <Button asChild variant="outline" size="sm">
            <Link href="/onboarding">Manage Keys</Link>
          </Button>
        </div>
      </header>

      {showPowerMeter && (
        <section aria-label="Hub Power Meter">
          <HubPowerMeter keys={keys} />
        </section>
      )}

      <div role="status" aria-live="polite" className="sr-only">
        {liveStatus}
      </div>

      <div
        className={
          desktopSidebarOpen
            ? "grid gap-4 lg:grid-cols-[300px_minmax(0,1fr)]"
            : "grid gap-4"
        }
      >
        {/* Mobile drawer / Collapsible desktop sidebar: Persistent History + 8 Agents */}
        <aside
          id="workspace-agent-panel"
          className={
            mobileNavOpen
              ? "block space-y-3"
              : desktopSidebarOpen
                ? "hidden space-y-3 lg:block"
                : "hidden"
          }
        >
          <ThreadSidebar
            folders={folders}
            threads={threads}
            activeThreadId={activeThreadId}
            selectedFolderFilter={selectedFolderFilter}
            searchQuery={searchQuery}
            isLoading={historyLoading}
            onSearchChange={setSearchQuery}
            onSelectFolderFilter={setSelectedFolderFilter}
            onSelectThread={(tid) => void handleSelectThread(tid)}
            onNewChat={() => void handleNewChat()}
            onCreateFolder={handleCreateFolder}
            onRenameFolder={handleRenameFolder}
            onDeleteFolder={handleDeleteFolder}
            onRenameThread={handleRenameThread}
            onTogglePinThread={handleTogglePinThread}
            onMoveThread={handleMoveThread}
            onDeleteThread={handleDeleteThread}
          />

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-semibold">
                Eight Specialized Agents
              </CardTitle>
            </CardHeader>
            <CardContent className="pt-0">
              <div
                role="tablist"
                aria-label="Specialized AI agent modes"
                aria-orientation="vertical"
                className="space-y-1.5"
              >
                {AGENT_MODES.map((mode, idx) => {
                  const selected = agentMode === mode.id;
                  return (
                    <button
                      key={mode.id}
                      ref={(el) => {
                        tabRefs.current[idx] = el;
                      }}
                      id={`agent-tab-${mode.id}`}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      aria-controls="workspace-chat-stage"
                      tabIndex={selected ? 0 : -1}
                      onClick={() => {
                        setAgentMode(mode.id);
                        setLiveStatus(`Switched agent mode to ${mode.name}.`);
                        setMobileNavOpen(false);
                      }}
                      onKeyDown={(ev) => handleAgentTabKeyDown(ev, idx)}
                      className={
                        selected
                          ? "w-full rounded-lg border border-emerald-600 bg-emerald-50 px-3 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-emerald-500 dark:bg-emerald-950/60"
                          : "w-full rounded-lg border border-transparent px-3 py-2 text-left transition-colors hover:bg-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:hover:bg-zinc-800/80"
                      }
                    >
                      <div className="text-xs font-semibold text-zinc-950 dark:text-zinc-50">
                        {mode.name}
                      </div>
                      <div className="mt-0.5 text-[11px] text-zinc-600 dark:text-zinc-300">
                        {mode.capabilities}
                      </div>
                    </button>
                  );
                })}
              </div>
            </CardContent>
          </Card>
        </aside>

        {/* Main streaming chat stage */}
        <section
          id="workspace-chat-stage"
          role="tabpanel"
          aria-labelledby={`agent-tab-${agentMode}`}
          className="flex min-h-[540px] flex-col rounded-xl border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900"
        >
          {/* Routing, Provider Terms & Privacy Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
            <div>
              <h2 className="text-sm font-semibold text-zinc-950 dark:text-zinc-50">
                {activeAgent.name}
              </h2>
              <p className="text-xs text-zinc-600 dark:text-zinc-300">
                {activeAgent.description}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <div className="flex items-center gap-1.5">
                <label
                  htmlFor="routing-model-select"
                  className="text-xs font-medium text-zinc-700 dark:text-zinc-200"
                >
                  Routing
                </label>
                <select
                  id="routing-model-select"
                  aria-label="Model routing selection"
                  value={selectedModel}
                  onChange={(e) => setSelectedModel(e.target.value)}
                  className="max-w-[260px] rounded-md border border-zinc-300 bg-white px-2.5 py-1.5 text-xs font-medium text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-50"
                >
                  <option value="auto">
                    Auto Mode — One Universe. Infinite Intelligence.
                  </option>
                  {groupedSelectModels.map(([pid, group]) => (
                    <optgroup key={pid} label={group.providerName}>
                      {group.items.map((item) => {
                        const compat = evaluateModelCompatibility(
                          item,
                          agentMode
                        );
                        const ready =
                          item.user_has_key && item.user_key_status === "active";
                        const statusLabel = !compat.compatible
                          ? `Incompatible: missing ${compat.missingCapabilities.join(", ")}`
                          : ready
                            ? "Ready"
                            : item.user_key_status === "invalid"
                              ? "Key invalid"
                              : "Key needed";
                        return (
                          <option
                            key={`${item.provider_id}:${item.model_id}`}
                            value={item.model_id}
                            disabled={!compat.compatible}
                            title={compat.reasonTooltip ?? undefined}
                          >
                            {item.display_name} ({item.provider_name} • {statusLabel})
                          </option>
                        );
                      })}
                    </optgroup>
                  ))}
                </select>

                {chatModels.length > 0 && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setModelSheetOpen((prev) => !prev)}
                    aria-expanded={modelSheetOpen}
                    aria-label="Inspect model terms and compatibility"
                    data-testid="open-model-picker-btn"
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                    <span className="hidden sm:inline">Terms & Models</span>
                  </Button>
                )}
              </div>

              <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs font-medium text-zinc-700 dark:text-zinc-200">
                <input
                  type="checkbox"
                  checked={privacyShield}
                  onChange={(e) => setPrivacyShield(e.target.checked)}
                  className="h-4 w-4 rounded border-zinc-300 accent-emerald-700 focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700"
                />
                <Shield
                  className="h-3.5 w-3.5 text-emerald-700 dark:text-emerald-400"
                  aria-hidden="true"
                />
                <span>Privacy Shield</span>
              </label>

              {visibleMessages.length > 0 && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => void handleNewChat()}
                  aria-label="New chat"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>New chat</span>
                </Button>
              )}
            </div>
          </div>

          <ModelCatalogSheet
            open={modelSheetOpen}
            models={chatModels}
            selectedModel={selectedModel}
            agentMode={agentMode}
            onSelectModel={setSelectedModel}
            onClose={() => setModelSheetOpen(false)}
          />

          {selectedModel !== "auto" && selectedModelTerms && (
            <div className="border-b border-zinc-200 bg-zinc-50/80 px-4 py-2 dark:border-zinc-800 dark:bg-zinc-950/50">
              <ProviderTermsBadgeBar terms={selectedModelTerms} />
            </div>
          )}

          {selectedModel !== "auto" &&
            selectedModelMeta &&
            (!selectedModelMeta.user_has_key ||
              selectedModelMeta.user_key_status !== "active") && (
              <div
                role="note"
                className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-950 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-200"
              >
                <span>
                  Selected model requires an active{" "}
                  <strong>{selectedModelMeta.provider_name}</strong> API key.
                </span>
                <Link
                  href="/onboarding"
                  className="font-semibold underline underline-offset-2"
                >
                  Add missing provider key
                </Link>
              </div>
            )}

          {missingKeyModelsCount > 0 && selectedModel === "auto" && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-100 bg-zinc-50/70 px-4 py-1.5 text-xs text-zinc-700 dark:border-zinc-800 dark:bg-zinc-950/40 dark:text-zinc-300">
              <span>
                Auto Mode routes seamlessly across your configured providers and
                resiliently fails over on 429 rate limits.
              </span>
              <Link
                href="/onboarding"
                className="inline-flex items-center gap-1 font-medium text-emerald-800 underline underline-offset-2 dark:text-emerald-300"
              >
                <KeyRound className="h-3 w-3" aria-hidden="true" />
                <span>Add more keys</span>
              </Link>
            </div>
          )}

          {/* Artifact Preview Staging Hook (ready for Part C separate-origin iframe) */}
          {stagedArtifact && (
            <div
              role="region"
              aria-label="Artifact preview staging panel"
              data-testid="artifact-preview-hook"
              className="flex flex-wrap items-center justify-between gap-2 border-b border-emerald-200 bg-emerald-50/70 px-4 py-2 text-xs text-emerald-950 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-100"
            >
              <div className="flex items-center gap-2">
                <Eye className="h-4 w-4 text-emerald-700 dark:text-emerald-400" aria-hidden="true" />
                <span>
                  Artifact staged (<strong>{stagedArtifact.language}</strong>,{" "}
                  {stagedArtifact.content.length} chars) — isolated{" "}
                  <code>usercontent</code> sandbox hook ready.
                </span>
              </div>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => setStagedArtifact(null)}
                aria-label="Close artifact preview panel"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Close</span>
              </Button>
            </div>
          )}

          {/* Conversation Scroll Area */}
          <div className="relative flex-1 overflow-hidden">
            <div
              ref={scrollContainerRef}
              onScroll={handleScrollFeed}
              className="h-[360px] space-y-4 overflow-y-auto p-4 sm:h-[420px]"
              data-testid="chat-message-list"
            >
              {visibleBranchNodes.length === 0 ? (
                <div
                  className="flex h-full flex-col items-center justify-center text-center"
                  data-testid="chat-empty-state"
                >
                  <Bot
                    className="h-9 w-9 text-emerald-700 dark:text-emerald-400"
                    aria-hidden="true"
                  />
                  <h3 className="mt-3 text-base font-semibold text-zinc-950 dark:text-zinc-50">
                    One Universe. Infinite Intelligence.
                  </h3>
                  <p className="mt-1 max-w-md text-xs text-zinc-600 dark:text-zinc-300">
                    Start typing below or pick a starter prompt for{" "}
                    <strong>{activeAgent.shortName}</strong>.
                  </p>
                  <div className="mt-4 grid w-full max-w-lg gap-2 sm:grid-cols-2">
                    {activeAgent.starters.map((starter) => (
                      <button
                        key={starter}
                        type="button"
                        onClick={() => void sendPrompt(starter)}
                        className="rounded-lg border border-zinc-200 bg-zinc-50 p-3 text-left text-xs text-zinc-800 transition-colors hover:border-emerald-600 hover:bg-emerald-50/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-200 dark:hover:border-emerald-500"
                      >
                        {starter}
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                visibleBranchNodes.map((node) => {
                  const msg = node.message;
                  const failoverNotice = msg.meta
                    ? formatFailoverNotice(msg.meta)
                    : null;
                  const isEditingThis = editingMessageId === msg.id;
                  const isInterrupted = msg.status === "interrupted";
                  const msgTerms = resolveProviderTerms(
                    msg.meta?.provider_terms
                      ? { provider_terms: msg.meta.provider_terms }
                      : null
                  );

                  return (
                    <article
                      key={msg.id}
                      data-testid={`chat-message-${msg.role}`}
                      className={
                        msg.role === "user"
                          ? "ml-auto max-w-[85%] rounded-xl bg-emerald-700 px-4 py-3 text-sm text-white dark:bg-emerald-600 dark:text-zinc-950"
                          : "mr-auto max-w-[92%] space-y-2 rounded-xl border border-zinc-200 bg-zinc-50 px-4 py-3 text-zinc-950 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100"
                      }
                    >
                      {msg.role === "user" ? (
                        isEditingThis ? (
                          <form
                            onSubmit={(e) =>
                              void handleEditUserBranchSubmit(msg, e)
                            }
                            className="space-y-2"
                            data-testid="edit-branch-form"
                          >
                            <label
                              htmlFor={`edit-msg-${msg.id}`}
                              className="sr-only"
                            >
                              Edit message to create branch
                            </label>
                            <textarea
                              id={`edit-msg-${msg.id}`}
                              rows={2}
                              value={editingMessageContent}
                              onChange={(e) =>
                                setEditingMessageContent(e.target.value)
                              }
                              className="w-full rounded border border-emerald-300 bg-white p-2 text-xs text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white dark:bg-zinc-900 dark:text-zinc-50"
                            />
                            <div className="flex justify-end gap-1.5">
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                onClick={() => setEditingMessageId(null)}
                              >
                                Cancel
                              </Button>
                              <Button type="submit" size="sm">
                                Save & Branch
                              </Button>
                            </div>
                          </form>
                        ) : (
                          <div className="space-y-1.5">
                            <p className="whitespace-pre-wrap leading-relaxed">
                              {msg.content}
                            </p>
                            <div className="flex flex-wrap items-center justify-end gap-2 pt-1 text-[11px] opacity-90">
                              {node.siblingCount > 1 && (
                                <div
                                  role="group"
                                  aria-label="User message branches"
                                  data-testid="branch-switcher"
                                  className="inline-flex items-center gap-1 rounded bg-black/20 px-1.5 py-0.5"
                                >
                                  <button
                                    type="button"
                                    disabled={node.siblingIndex === 0}
                                    onClick={() =>
                                      handleSwitchSibling(
                                        node.parentKey,
                                        node.siblingIds,
                                        node.siblingIndex - 1
                                      )
                                    }
                                    aria-label="Previous branch"
                                    className="disabled:opacity-40"
                                  >
                                    <ChevronLeft
                                      className="h-3 w-3"
                                      aria-hidden="true"
                                    />
                                  </button>
                                  <span data-testid="branch-indicator">
                                    {node.siblingIndex + 1} / {node.siblingCount}
                                  </span>
                                  <button
                                    type="button"
                                    disabled={
                                      node.siblingIndex >= node.siblingCount - 1
                                    }
                                    onClick={() =>
                                      handleSwitchSibling(
                                        node.parentKey,
                                        node.siblingIds,
                                        node.siblingIndex + 1
                                      )
                                    }
                                    aria-label="Next branch"
                                    className="disabled:opacity-40"
                                  >
                                    <ChevronRight
                                      className="h-3 w-3"
                                      aria-hidden="true"
                                    />
                                  </button>
                                </div>
                              )}
                              <button
                                type="button"
                                disabled={isStreaming}
                                onClick={() => {
                                  setEditingMessageId(msg.id);
                                  setEditingMessageContent(msg.content);
                                }}
                                aria-label="Edit message"
                                className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-black/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white disabled:opacity-40"
                              >
                                <Pencil className="h-3 w-3" aria-hidden="true" />
                                <span>Edit</span>
                              </button>
                            </div>
                          </div>
                        )
                      ) : (
                        <>
                          {msg.content ? (
                            <MarkdownRenderer
                              content={msg.content}
                              agentMode={agentMode}
                              onPreviewArtifact={handlePreviewArtifact}
                            />
                          ) : (
                            <p
                              role="status"
                              className="text-xs italic text-zinc-600 dark:text-zinc-300"
                            >
                              Routing to best healthy provider...
                            </p>
                          )}

                          {/* General Chat Intent Redirection / Missing-Key Guided Card */}
                          {msg.meta?.delegation && (
                            <IntentRedirectionCard
                              delegation={msg.meta.delegation}
                              onSwitchAgent={(targetMode) => {
                                setAgentMode(targetMode);
                                setLiveStatus(
                                  `Switched to ${getAgentMode(targetMode).name}.`
                                );
                              }}
                            />
                          )}

                          {/* Defined Mid-Stream Interruption Recovery Banner */}
                          {isInterrupted && !msg.isStreaming && (
                            <div
                              role="alert"
                              data-testid="interrupted-recovery-banner"
                              className="mt-2 space-y-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-100"
                            >
                              <div className="flex items-start gap-2">
                                <AlertTriangle
                                  className="mt-0.5 h-4 w-4 shrink-0 text-amber-700 dark:text-amber-400"
                                  aria-hidden="true"
                                />
                                <div>
                                  <p className="font-semibold">
                                    Stream interrupted (
                                    {msg.providerErrorCode ?? "STREAM_INTERRUPTED"}
                                    ) — partial output preserved.
                                  </p>
                                  <p className="mt-0.5 text-[11px]">
                                    Continue seamlessly from where it stopped or
                                    retry from scratch in a clean branch.
                                  </p>
                                </div>
                              </div>
                              <div className="flex flex-wrap items-center gap-2">
                                <Button
                                  type="button"
                                  size="sm"
                                  disabled={isStreaming}
                                  onClick={() =>
                                    void handleContinueInterrupted(msg)
                                  }
                                >
                                  <Sparkles
                                    className="h-3.5 w-3.5"
                                    aria-hidden="true"
                                  />
                                  <span>Continue with Another Model</span>
                                </Button>
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="outline"
                                  disabled={isStreaming}
                                  onClick={() => void handleRetryFromScratch(msg)}
                                >
                                  <GitBranch
                                    className="h-3.5 w-3.5"
                                    aria-hidden="true"
                                  />
                                  <span>Retry from Scratch</span>
                                </Button>
                              </div>
                            </div>
                          )}

                          {(msg.meta ||
                            node.siblingCount > 1 ||
                            (!msg.isStreaming && !isInterrupted)) && (
                            <div
                              data-testid={
                                msg.meta ? "routing-meta-pill" : "assistant-actions-bar"
                              }
                              className="flex flex-wrap items-center justify-between gap-2 border-t border-zinc-200 pt-2 text-[11px] text-zinc-700 dark:border-zinc-800 dark:text-zinc-300"
                            >
                              <div className="flex flex-wrap items-center gap-1.5">
                                {msg.meta && (
                                  <Badge variant="default">
                                    {selectedModel === "auto"
                                      ? "Auto"
                                      : "Manual"}{" "}
                                    •{" "}
                                    {getProviderDisplayName(msg.meta.provider_id)}{" "}
                                    / {msg.meta.model_id}
                                  </Badge>
                                )}
                                {msgTerms && (
                                  <ProviderTermsBadgeBar
                                    terms={msgTerms}
                                    compact
                                  />
                                )}
                                {failoverNotice && (
                                  <span
                                    data-testid="failover-notice"
                                    className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 font-medium text-amber-950 dark:bg-amber-950 dark:text-amber-200"
                                  >
                                    {failoverNotice}
                                  </span>
                                )}
                              </div>

                              <div className="flex items-center gap-2">
                                {node.siblingCount > 1 && (
                                  <div
                                    role="group"
                                    aria-label="Assistant response branches"
                                    data-testid="branch-switcher"
                                    className="inline-flex items-center gap-1 rounded border border-zinc-200 bg-white px-1.5 py-0.5 dark:border-zinc-700 dark:bg-zinc-900"
                                  >
                                    <button
                                      type="button"
                                      disabled={node.siblingIndex === 0}
                                      onClick={() =>
                                        handleSwitchSibling(
                                          node.parentKey,
                                          node.siblingIds,
                                          node.siblingIndex - 1
                                        )
                                      }
                                      aria-label="Previous branch"
                                      className="disabled:opacity-40"
                                    >
                                      <ChevronLeft
                                        className="h-3 w-3"
                                        aria-hidden="true"
                                      />
                                    </button>
                                    <span data-testid="branch-indicator">
                                      {node.siblingIndex + 1} /{" "}
                                      {node.siblingCount}
                                    </span>
                                    <button
                                      type="button"
                                      disabled={
                                        node.siblingIndex >=
                                        node.siblingCount - 1
                                      }
                                      onClick={() =>
                                        handleSwitchSibling(
                                          node.parentKey,
                                          node.siblingIds,
                                          node.siblingIndex + 1
                                        )
                                      }
                                      aria-label="Next branch"
                                      className="disabled:opacity-40"
                                    >
                                      <ChevronRight
                                        className="h-3 w-3"
                                        aria-hidden="true"
                                      />
                                    </button>
                                  </div>
                                )}

                                {!msg.isStreaming && !isInterrupted && (
                                  <button
                                    type="button"
                                    disabled={isStreaming}
                                    onClick={() => void handleRetryFromScratch(msg)}
                                    aria-label="Regenerate response branch"
                                    className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-zinc-600 hover:bg-zinc-200/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 disabled:opacity-40 dark:text-zinc-300 dark:hover:bg-zinc-800"
                                  >
                                    <RefreshCw
                                      className="h-3 w-3"
                                      aria-hidden="true"
                                    />
                                    <span>Regenerate</span>
                                  </button>
                                )}
                              </div>
                            </div>
                          )}
                        </>
                      )}
                    </article>
                  );
                })
              )}
            </div>

            {showJumpToLatest && (
              <div className="pointer-events-none absolute bottom-3 right-4">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="pointer-events-auto shadow-md"
                  onClick={jumpToLatest}
                >
                  <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Jump to latest</span>
                </Button>
              </div>
            )}
          </div>

          {/* Structured Error & Compatibility Guard Banner */}
          {chatError && (
            <div
              role="alert"
              data-testid="chat-error-banner"
              className="mx-4 mb-2 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-950 dark:border-red-900 dark:bg-red-950/60 dark:text-red-200"
            >
              <div className="flex items-start gap-2">
                <AlertTriangle
                  className="mt-0.5 h-4 w-4 shrink-0"
                  aria-hidden="true"
                />
                <div>
                  <p className="font-semibold">{chatError.message}</p>
                  {chatError.status === 429 && retryCountdown > 0 && (
                    <p className="mt-0.5">
                      Suggested retry countdown: {retryCountdown}s remaining.
                    </p>
                  )}
                  {chatError.code === "INCOMPATIBLE_MODEL" &&
                    chatError.compatibleModels &&
                    chatError.compatibleModels.length > 0 && (
                      <p className="mt-0.5">
                        Compatible configured models:{" "}
                        {chatError.compatibleModels.join(", ")}
                      </p>
                    )}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {chatError.code === "INCOMPATIBLE_MODEL" && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setSelectedModel("auto");
                      setChatError(null);
                    }}
                  >
                    Switch to Auto Mode
                  </Button>
                )}
                {(chatError.status === 401 ||
                  chatError.status === 403 ||
                  chatError.code === "onboarding_incomplete") && (
                  <Button asChild size="sm" variant="outline">
                    <Link
                      href={
                        chatError.status === 401 ? "/auth/login" : "/onboarding"
                      }
                    >
                      {chatError.status === 401
                        ? "Sign in again"
                        : "Open Key Vault Settings"}
                    </Link>
                  </Button>
                )}
                {lastPromptRef.current && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => void sendPrompt(lastPromptRef.current)}
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Retry</span>
                  </Button>
                )}
              </div>
            </div>
          )}

          {/* Prompt Composer */}
          <form
            onSubmit={handleSubmit}
            className="border-t border-zinc-200 p-4 dark:border-zinc-800"
          >
            <label htmlFor="chat-prompt-input" className="sr-only">
              Prompt message
            </label>
            <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
              <textarea
                id="chat-prompt-input"
                rows={2}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={handleComposerKeyDown}
                placeholder={`Ask ${activeAgent.shortName} anything... (Enter to send, Shift+Enter for new line)`}
                className="min-h-[60px] flex-1 resize-y rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-50 dark:placeholder:text-zinc-400"
              />
              {isStreaming ? (
                <Button
                  type="button"
                  variant="destructive"
                  onClick={handleStopStream}
                  aria-label="Stop generation"
                >
                  <Square className="h-4 w-4" aria-hidden="true" />
                  <span>Stop</span>
                </Button>
              ) : (
                <Button
                  type="submit"
                  disabled={!draft.trim()}
                  aria-label="Send prompt"
                >
                  <Send className="h-4 w-4" aria-hidden="true" />
                  <span>Send</span>
                </Button>
              )}
            </div>
          </form>
        </section>
      </div>
    </div>
  );
}

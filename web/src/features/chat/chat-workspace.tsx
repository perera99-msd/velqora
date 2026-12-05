"use client";

import * as React from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowDown,
  Bot,
  KeyRound,
  Menu,
  RefreshCw,
  Send,
  Shield,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { ApiError, apiClient, type VelqoraApiClient } from "@/lib/api/client";
import { formatFailoverNotice } from "@/lib/api/sse-stream";
import type {
  CatalogModelItem,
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
import { HubPowerMeter } from "@/features/onboarding/hub-power-meter";
import {
  AGENT_MODES,
  getAgentMode,
  type AgentModeId,
} from "./agent-modes";
import { MarkdownRenderer } from "./markdown-renderer";

export interface ChatUiMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  meta?: VelqoraRouteMeta | null;
  isStreaming?: boolean;
}

export interface ChatUiError {
  status: number;
  code: string;
  message: string;
  retryAfterSeconds?: number | null;
}

function nextMessageId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `msg-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
}

export function ChatWorkspace({
  client = apiClient,
  keys,
  initialCatalog = null,
  initialMessages = [],
  initialStreaming = false,
  initialError = null,
  skipModelsFetch = false,
}: {
  client?: VelqoraApiClient;
  keys: KeyMetadata[];
  initialCatalog?: ModelCatalogResponse | null;
  initialMessages?: ChatUiMessage[];
  initialStreaming?: boolean;
  initialError?: ChatUiError | null;
  skipModelsFetch?: boolean;
}) {
  const [agentMode, setAgentMode] = React.useState<AgentModeId>("general");
  const [selectedModel, setSelectedModel] = React.useState<string>("auto");
  const [privacyShield, setPrivacyShield] = React.useState<boolean>(false);
  const [catalog, setCatalog] = React.useState<ModelCatalogResponse | null>(
    initialCatalog
  );
  const [messages, setMessages] = React.useState<ChatUiMessage[]>(initialMessages);
  const [draft, setDraft] = React.useState("");
  const [isStreaming, setIsStreaming] = React.useState(initialStreaming);
  const [chatError, setChatError] = React.useState<ChatUiError | null>(initialError);
  const [retryCountdown, setRetryCountdown] = React.useState<number>(
    initialError?.retryAfterSeconds ?? 0
  );
  const [liveStatus, setLiveStatus] = React.useState<string>("");
  const [mobileNavOpen, setMobileNavOpen] = React.useState(false);
  const [showPowerMeter, setShowPowerMeter] = React.useState(false);
  const [showJumpToLatest, setShowJumpToLatest] = React.useState(false);

  const abortControllerRef = React.useRef<AbortController | null>(null);
  const lastPromptRef = React.useRef<string>("");
  const scrollContainerRef = React.useRef<HTMLDivElement | null>(null);
  const shouldAutoScrollRef = React.useRef<boolean>(true);
  const tabRefs = React.useRef<Array<HTMLButtonElement | null>>([]);

  const gate = React.useMemo(() => getTier1GateStatus(keys), [keys]);
  const activeAgent = getAgentMode(agentMode);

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
        // Non-blocking: Auto Mode remains ready even if catalog enrichment fails
      });
    return () => {
      active = false;
    };
  }, [client, initialCatalog, skipModelsFetch]);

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
  }, [messages]);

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
      (m) => m.default_enabled && m.capabilities.includes("text")
    );
  }, [catalog]);

  const missingKeyModelsCount = React.useMemo(
    () => chatModels.filter((m) => !m.user_has_key || m.user_key_status !== "active").length,
    [chatModels]
  );

  const handleScrollFeed = () => {
    const el = scrollContainerRef.current;
    if (!el) {
      return;
    }
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const nearBottom = distanceFromBottom <= 48;
    shouldAutoScrollRef.current = nearBottom;
    setShowJumpToLatest(!nearBottom && messages.length > 0);
  };

  const jumpToLatest = () => {
    if (!scrollContainerRef.current) {
      return;
    }
    shouldAutoScrollRef.current = true;
    scrollContainerRef.current.scrollTop = scrollContainerRef.current.scrollHeight;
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
    setMessages((prev) =>
      prev.map((m) => (m.isStreaming ? { ...m, isStreaming: false } : m))
    );
    setLiveStatus("Generation stopped.");
  };

  const sendPrompt = async (promptText: string) => {
    const trimmed = promptText.trim();
    if (!trimmed || isStreaming) {
      return;
    }

    lastPromptRef.current = trimmed;
    setChatError(null);
    setRetryCountdown(0);
    shouldAutoScrollRef.current = true;

    const userMsg: ChatUiMessage = {
      id: nextMessageId(),
      role: "user",
      content: trimmed,
    };
    const assistantMsgId = nextMessageId();
    const assistantPlaceholder: ChatUiMessage = {
      id: assistantMsgId,
      role: "assistant",
      content: "",
      meta: null,
      isStreaming: true,
    };

    const historyPayload = [
      ...messages
        .filter((m) => m.content.trim().length > 0)
        .map((m) => ({ role: m.role, content: m.content })),
      { role: "user" as const, content: trimmed },
    ];

    setMessages((prev) => [...prev, userMsg, assistantPlaceholder]);
    setDraft("");
    setIsStreaming(true);
    setLiveStatus(`Streaming response using ${activeAgent.shortName}...`);

    const controller = new AbortController();
    abortControllerRef.current = controller;

    try {
      await client.streamChatCompletion(
        {
          model: selectedModel,
          messages: historyPayload,
          stream: true,
          agent_mode: agentMode,
          privacy_shield: privacyShield,
        },
        {
          onMeta: (meta) => {
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantMsgId ? { ...m, meta } : m))
            );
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
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? { ...m, content: `${m.content}${delta}` }
                  : m
              )
            );
          },
          onStreamError: (streamErr) => {
            setChatError({
              status: 503,
              code: streamErr.code,
              message: streamErr.message,
            });
            setLiveStatus(streamErr.message);
          },
          onDone: () => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId ? { ...m, isStreaming: false } : m
              )
            );
          },
        },
        { signal: controller.signal }
      );
      setLiveStatus("Response complete.");
    } catch (err) {
      if (err instanceof ApiError) {
        setChatError({
          status: err.status,
          code: err.code,
          message: err.message,
          retryAfterSeconds: err.retryAfter,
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
      // Remove empty placeholder if zero tokens were received before failure
      setMessages((prev) =>
        prev.filter((m) => !(m.id === assistantMsgId && m.content.length === 0))
      );
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantMsgId ? { ...m, isStreaming: false } : m
        )
      );
      setIsStreaming(false);
    }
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

  const handleClearChat = () => {
    if (isStreaming) {
      handleStopStream();
    }
    setMessages([]);
    setChatError(null);
    setRetryCountdown(0);
    setLiveStatus("Started a new conversation.");
  };

  const selectedModelMeta = chatModels.find((m) => m.model_id === selectedModel);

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
            aria-label={mobileNavOpen ? "Close agent menu" : "Open agent menu"}
            onClick={() => setMobileNavOpen((prev) => !prev)}
          >
            {mobileNavOpen ? (
              <X className="h-4 w-4" aria-hidden="true" />
            ) : (
              <Menu className="h-4 w-4" aria-hidden="true" />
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

      <div className="grid gap-4 lg:grid-cols-[290px_minmax(0,1fr)]">
        {/* Mobile drawer / Desktop sidebar for 8 specialized agents */}
        <aside
          id="workspace-agent-panel"
          className={
            mobileNavOpen
              ? "block space-y-3"
              : "hidden space-y-3 lg:block"
          }
        >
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
          {/* Routing & Privacy Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
            <div>
              <h2 className="text-sm font-semibold text-zinc-950 dark:text-zinc-50">
                {activeAgent.name}
              </h2>
              <p className="text-xs text-zinc-600 dark:text-zinc-300">
                {activeAgent.description}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <div className="flex items-center gap-2">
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
                  className="rounded-md border border-zinc-300 bg-white px-2.5 py-1.5 text-xs font-medium text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-50"
                >
                  <option value="auto">
                    Auto Mode — One Universe. Infinite Intelligence.
                  </option>
                  {chatModels.map((item) => {
                    const ready = item.user_has_key && item.user_key_status === "active";
                    const statusLabel = ready
                      ? "Ready"
                      : item.user_key_status === "invalid"
                        ? "Key invalid"
                        : "Key needed";
                    return (
                      <option
                        key={`${item.provider_id}:${item.model_id}`}
                        value={item.model_id}
                      >
                        {item.display_name} ({item.provider_name} • {statusLabel})
                      </option>
                    );
                  })}
                </select>
              </div>

              <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs font-medium text-zinc-700 dark:text-zinc-200">
                <input
                  type="checkbox"
                  checked={privacyShield}
                  onChange={(e) => setPrivacyShield(e.target.checked)}
                  className="h-4 w-4 rounded border-zinc-300 accent-emerald-700 focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700"
                />
                <Shield className="h-3.5 w-3.5 text-emerald-700 dark:text-emerald-400" aria-hidden="true" />
                <span>Privacy Shield</span>
              </label>

              {messages.length > 0 && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={handleClearChat}
                  aria-label="New chat"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>New chat</span>
                </Button>
              )}
            </div>
          </div>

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

          {/* Conversation Scroll Area */}
          <div className="relative flex-1 overflow-hidden">
            <div
              ref={scrollContainerRef}
              onScroll={handleScrollFeed}
              className="h-[360px] space-y-4 overflow-y-auto p-4 sm:h-[420px]"
              data-testid="chat-message-list"
            >
              {messages.length === 0 ? (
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
                messages.map((msg) => {
                  const failoverNotice = msg.meta
                    ? formatFailoverNotice(msg.meta)
                    : null;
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
                        <p className="whitespace-pre-wrap leading-relaxed">
                          {msg.content}
                        </p>
                      ) : (
                        <>
                          {msg.content ? (
                            <MarkdownRenderer content={msg.content} />
                          ) : (
                            <p
                              role="status"
                              className="text-xs italic text-zinc-600 dark:text-zinc-300"
                            >
                              Routing to best healthy provider...
                            </p>
                          )}

                          {msg.meta && (
                            <div
                              data-testid="routing-meta-pill"
                              className="flex flex-wrap items-center gap-2 border-t border-zinc-200 pt-2 text-[11px] text-zinc-700 dark:border-zinc-800 dark:text-zinc-300"
                            >
                              <Badge variant="default">
                                {selectedModel === "auto" ? "Auto" : "Manual"} •{" "}
                                {getProviderDisplayName(msg.meta.provider_id)} /{" "}
                                {msg.meta.model_id}
                              </Badge>
                              {failoverNotice && (
                                <span
                                  data-testid="failover-notice"
                                  className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 font-medium text-amber-950 dark:bg-amber-950 dark:text-amber-200"
                                >
                                  {failoverNotice}
                                </span>
                              )}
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

          {/* Structured Error Recovery Banner */}
          {chatError && (
            <div
              role="alert"
              data-testid="chat-error-banner"
              className="mx-4 mb-2 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-950 dark:border-red-900 dark:bg-red-950/60 dark:text-red-200"
            >
              <div className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <div>
                  <p className="font-semibold">{chatError.message}</p>
                  {chatError.status === 429 && retryCountdown > 0 && (
                    <p className="mt-0.5">
                      Suggested retry countdown: {retryCountdown}s remaining.
                    </p>
                  )}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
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
                placeholder={`Ask ${activeAgent.shortName} anything (Enter to send, Shift+Enter for newline)...`}
                className="min-h-[64px] w-full flex-1 resize-y rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-50 dark:placeholder:text-zinc-400"
              />
              <div className="flex shrink-0 items-center justify-end gap-2">
                {isStreaming ? (
                  <Button
                    type="button"
                    variant="destructive"
                    onClick={handleStopStream}
                  >
                    <Square className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Stop</span>
                  </Button>
                ) : (
                  <Button type="submit" disabled={draft.trim().length === 0}>
                    <Send className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Send</span>
                  </Button>
                )}
              </div>
            </div>
          </form>
        </section>
      </div>
    </div>
  );
}

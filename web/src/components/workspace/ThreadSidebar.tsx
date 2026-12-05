"use client";

import * as React from "react";
import {
  Check,
  Folder,
  FolderPlus,
  MessageSquarePlus,
  Pencil,
  Pin,
  Search,
  Trash2,
  X,
} from "lucide-react";
import type { ChatFolder, ChatThread } from "@/lib/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export type FolderFilter = "all" | "unfiled" | string;

export interface ThreadSidebarProps {
  folders: ChatFolder[];
  threads: ChatThread[];
  activeThreadId: string | null;
  selectedFolderFilter: FolderFilter;
  searchQuery: string;
  isLoading?: boolean;
  onSearchChange: (q: string) => void;
  onSelectFolderFilter: (filter: FolderFilter) => void;
  onSelectThread: (threadId: string) => void;
  onNewChat: () => void;
  onCreateFolder: (name: string) => Promise<void>;
  onRenameFolder: (folderId: string, name: string) => Promise<void>;
  onDeleteFolder: (folderId: string) => Promise<void>;
  onRenameThread: (threadId: string, title: string) => Promise<void>;
  onTogglePinThread: (thread: ChatThread) => Promise<void>;
  onMoveThread: (threadId: string, folderId: string | null) => Promise<void>;
  onDeleteThread: (threadId: string) => Promise<void>;
}

export function ThreadSidebar({
  folders,
  threads,
  activeThreadId,
  selectedFolderFilter,
  searchQuery,
  isLoading = false,
  onSearchChange,
  onSelectFolderFilter,
  onSelectThread,
  onNewChat,
  onCreateFolder,
  onRenameFolder,
  onDeleteFolder,
  onRenameThread,
  onTogglePinThread,
  onMoveThread,
  onDeleteThread,
}: ThreadSidebarProps) {
  const [creatingFolder, setCreatingFolder] = React.useState(false);
  const [newFolderName, setNewFolderName] = React.useState("");
  const [editingFolderId, setEditingFolderId] = React.useState<string | null>(null);
  const [editingFolderName, setEditingFolderName] = React.useState("");
  const [confirmDeleteFolderId, setConfirmDeleteFolderId] = React.useState<string | null>(
    null
  );

  const [editingThreadId, setEditingThreadId] = React.useState<string | null>(null);
  const [editingThreadTitle, setEditingThreadTitle] = React.useState("");
  const [confirmDeleteThreadId, setConfirmDeleteThreadId] = React.useState<string | null>(
    null
  );

  const visibleThreads = React.useMemo(() => {
    if (selectedFolderFilter === "unfiled") {
      return threads.filter((t) => t.folder_id === null);
    }
    if (selectedFolderFilter !== "all") {
      return threads.filter((t) => t.folder_id === selectedFolderFilter);
    }
    return threads;
  }, [threads, selectedFolderFilter]);

  const handleCreateFolderSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newFolderName.trim();
    if (!trimmed) {
      return;
    }
    await onCreateFolder(trimmed);
    setNewFolderName("");
    setCreatingFolder(false);
  };

  const handleRenameFolderSubmit = async (folderId: string, e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = editingFolderName.trim();
    if (!trimmed) {
      return;
    }
    await onRenameFolder(folderId, trimmed);
    setEditingFolderId(null);
  };

  const handleRenameThreadSubmit = async (threadId: string, e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = editingThreadTitle.trim();
    if (!trimmed) {
      return;
    }
    await onRenameThread(threadId, trimmed);
    setEditingThreadId(null);
  };

  return (
    <Card data-testid="thread-sidebar">
      <CardHeader className="pb-2">
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="text-sm font-semibold">
            Chat History & Folders
          </CardTitle>
          <div className="flex items-center gap-1">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setCreatingFolder((prev) => !prev)}
              aria-label="New folder"
              aria-expanded={creatingFolder}
            >
              <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onNewChat}
              aria-label="Start new conversation"
              data-testid="sidebar-new-chat-btn"
            >
              <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>New</span>
            </Button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-3 pt-0">
        {/* Search across thread titles & message content */}
        <div className="relative">
          <label htmlFor="thread-search-input" className="sr-only">
            Search conversations
          </label>
          <Search
            className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-zinc-500 dark:text-zinc-400"
            aria-hidden="true"
          />
          <input
            id="thread-search-input"
            type="search"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Search titles & messages..."
            aria-label="Search conversations"
            data-testid="thread-search-input"
            className="w-full rounded-md border border-zinc-300 bg-white py-1.5 pl-8 pr-7 text-xs text-zinc-950 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-50 dark:placeholder:text-zinc-400"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => onSearchChange("")}
              aria-label="Clear conversation search"
              className="absolute right-2 top-2 rounded p-0.5 text-zinc-500 hover:text-zinc-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              <X className="h-3 w-3" aria-hidden="true" />
            </button>
          )}
        </div>

        {/* Inline New Folder Form */}
        {creatingFolder && (
          <form
            onSubmit={(e) => void handleCreateFolderSubmit(e)}
            className="flex items-center gap-1.5 rounded-md border border-zinc-200 bg-zinc-50 p-2 dark:border-zinc-800 dark:bg-zinc-950"
            data-testid="new-folder-form"
          >
            <label htmlFor="new-folder-name-input" className="sr-only">
              Folder name
            </label>
            <input
              id="new-folder-name-input"
              type="text"
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              placeholder="Folder name"
              maxLength={120}
              className="min-w-0 flex-1 rounded border border-zinc-300 bg-white px-2 py-1 text-xs text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-50"
            />
            <Button type="submit" size="sm" aria-label="Save new folder">
              Add
            </Button>
          </form>
        )}

        {/* Folder Filter Bar */}
        <div
          role="group"
          aria-label="Filter conversations by folder"
          className="space-y-1"
        >
          <div className="flex flex-wrap gap-1">
            <button
              type="button"
              aria-pressed={selectedFolderFilter === "all"}
              onClick={() => onSelectFolderFilter("all")}
              className={
                selectedFolderFilter === "all"
                  ? "rounded-md bg-emerald-700 px-2 py-1 text-[11px] font-semibold text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:bg-emerald-500 dark:text-zinc-950"
                  : "rounded-md bg-zinc-100 px-2 py-1 text-[11px] font-medium text-zinc-700 hover:bg-zinc-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:bg-zinc-800 dark:text-zinc-200 dark:hover:bg-zinc-700"
              }
            >
              All
            </button>
            <button
              type="button"
              aria-pressed={selectedFolderFilter === "unfiled"}
              onClick={() => onSelectFolderFilter("unfiled")}
              className={
                selectedFolderFilter === "unfiled"
                  ? "rounded-md bg-emerald-700 px-2 py-1 text-[11px] font-semibold text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:bg-emerald-500 dark:text-zinc-950"
                  : "rounded-md bg-zinc-100 px-2 py-1 text-[11px] font-medium text-zinc-700 hover:bg-zinc-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:bg-zinc-800 dark:text-zinc-200 dark:hover:bg-zinc-700"
              }
            >
              Unfiled
            </button>
          </div>

          {folders.map((folder) => {
            const isSelected = selectedFolderFilter === folder.folder_id;
            const isEditing = editingFolderId === folder.folder_id;
            const isConfirmingDelete = confirmDeleteFolderId === folder.folder_id;

            return (
              <div
                key={folder.folder_id}
                data-testid={`folder-item-${folder.folder_id}`}
                className="flex items-center justify-between gap-1 rounded-md border border-zinc-200/80 px-2 py-1 text-xs dark:border-zinc-800"
              >
                {isEditing ? (
                  <form
                    onSubmit={(e) => void handleRenameFolderSubmit(folder.folder_id, e)}
                    className="flex min-w-0 flex-1 items-center gap-1"
                  >
                    <label
                      htmlFor={`rename-folder-${folder.folder_id}`}
                      className="sr-only"
                    >
                      Rename folder {folder.name}
                    </label>
                    <input
                      id={`rename-folder-${folder.folder_id}`}
                      type="text"
                      value={editingFolderName}
                      onChange={(e) => setEditingFolderName(e.target.value)}
                      className="min-w-0 flex-1 rounded border border-zinc-300 bg-white px-1.5 py-0.5 text-xs text-zinc-950 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-50"
                    />
                    <button
                      type="submit"
                      aria-label={`Confirm rename folder ${folder.name}`}
                      className="rounded p-1 text-emerald-700 hover:bg-emerald-50 dark:text-emerald-400"
                    >
                      <Check className="h-3 w-3" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditingFolderId(null)}
                      aria-label="Cancel folder rename"
                      className="rounded p-1 text-zinc-500 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </form>
                ) : (
                  <>
                    <button
                      type="button"
                      aria-pressed={isSelected}
                      onClick={() => onSelectFolderFilter(folder.folder_id)}
                      className={
                        isSelected
                          ? "flex min-w-0 flex-1 items-center gap-1.5 truncate text-left font-semibold text-emerald-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-emerald-300"
                          : "flex min-w-0 flex-1 items-center gap-1.5 truncate text-left text-zinc-700 hover:text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-zinc-200 dark:hover:text-zinc-50"
                      }
                    >
                      <Folder className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span className="truncate">{folder.name}</span>
                    </button>
                    <div className="flex shrink-0 items-center gap-0.5">
                      {isConfirmingDelete ? (
                        <>
                          <button
                            type="button"
                            onClick={() => {
                              setConfirmDeleteFolderId(null);
                              void onDeleteFolder(folder.folder_id);
                            }}
                            aria-label={`Confirm delete folder ${folder.name}`}
                            className="rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-semibold text-white hover:bg-red-700"
                          >
                            Delete
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteFolderId(null)}
                            aria-label={`Cancel delete folder ${folder.name}`}
                            className="rounded px-1 py-0.5 text-[10px] text-zinc-600 dark:text-zinc-300"
                          >
                            Cancel
                          </button>
                        </>
                      ) : (
                        <>
                          <button
                            type="button"
                            onClick={() => {
                              setEditingFolderId(folder.folder_id);
                              setEditingFolderName(folder.name);
                            }}
                            aria-label={`Rename folder ${folder.name}`}
                            className="rounded p-1 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
                          >
                            <Pencil className="h-3 w-3" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteFolderId(folder.folder_id)}
                            aria-label={`Delete folder ${folder.name}`}
                            className="rounded p-1 text-zinc-500 hover:bg-red-50 hover:text-red-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-zinc-400 dark:hover:bg-red-950/60 dark:hover:text-red-300"
                          >
                            <Trash2 className="h-3 w-3" aria-hidden="true" />
                          </button>
                        </>
                      )}
                    </div>
                  </>
                )}
              </div>
            );
          })}
        </div>

        {/* Thread List */}
        <div
          className="max-h-60 space-y-1.5 overflow-y-auto pt-1"
          data-testid="sidebar-thread-list"
        >
          {isLoading ? (
            <p
              role="status"
              className="py-3 text-center text-xs text-zinc-500 dark:text-zinc-400"
            >
              Loading conversations...
            </p>
          ) : visibleThreads.length === 0 ? (
            <p
              data-testid="sidebar-empty-threads"
              className="rounded-md border border-dashed border-zinc-200 px-3 py-4 text-center text-xs text-zinc-600 dark:border-zinc-800 dark:text-zinc-400"
            >
              {searchQuery.trim()
                ? `No conversations match "${searchQuery.trim()}".`
                : "No saved conversations yet."}
            </p>
          ) : (
            visibleThreads.map((thread) => {
              const isActive = activeThreadId === thread.thread_id;
              const isEditing = editingThreadId === thread.thread_id;
              const isConfirmingDelete = confirmDeleteThreadId === thread.thread_id;

              return (
                <div
                  key={thread.thread_id}
                  data-testid={`thread-item-${thread.thread_id}`}
                  className={
                    isActive
                      ? "rounded-lg border border-emerald-600 bg-emerald-50/80 p-2 dark:border-emerald-500 dark:bg-emerald-950/50"
                      : "rounded-lg border border-zinc-200/80 bg-zinc-50/60 p-2 hover:bg-zinc-100/80 dark:border-zinc-800 dark:bg-zinc-950/60 dark:hover:bg-zinc-800/60"
                  }
                >
                  {isEditing ? (
                    <form
                      onSubmit={(e) => void handleRenameThreadSubmit(thread.thread_id, e)}
                      className="flex items-center gap-1"
                    >
                      <label
                        htmlFor={`rename-thread-${thread.thread_id}`}
                        className="sr-only"
                      >
                        Rename conversation {thread.title}
                      </label>
                      <input
                        id={`rename-thread-${thread.thread_id}`}
                        type="text"
                        value={editingThreadTitle}
                        onChange={(e) => setEditingThreadTitle(e.target.value)}
                        maxLength={255}
                        className="min-w-0 flex-1 rounded border border-zinc-300 bg-white px-1.5 py-0.5 text-xs text-zinc-950 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-50"
                      />
                      <button
                        type="submit"
                        aria-label={`Save title for ${thread.title}`}
                        className="rounded p-1 text-emerald-700 dark:text-emerald-400"
                      >
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingThreadId(null)}
                        aria-label="Cancel conversation rename"
                        className="rounded p-1 text-zinc-500"
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </form>
                  ) : (
                    <>
                      <div className="flex items-start justify-between gap-1">
                        <button
                          type="button"
                          onClick={() => onSelectThread(thread.thread_id)}
                          className="min-w-0 flex-1 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600"
                        >
                          <div className="flex items-center gap-1.5">
                            {thread.pinned && (
                              <Badge variant="default">Pinned</Badge>
                            )}
                            <span className="truncate text-xs font-semibold text-zinc-950 dark:text-zinc-50">
                              {thread.title}
                            </span>
                          </div>
                        </button>

                        <div className="flex shrink-0 items-center gap-0.5">
                          <button
                            type="button"
                            onClick={() => void onTogglePinThread(thread)}
                            aria-label={
                              thread.pinned
                                ? `Unpin conversation ${thread.title}`
                                : `Pin conversation ${thread.title}`
                            }
                            aria-pressed={thread.pinned}
                            className={
                              thread.pinned
                                ? "rounded p-1 text-emerald-700 hover:bg-emerald-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-emerald-400 dark:hover:bg-emerald-900/50"
                                : "rounded p-1 text-zinc-500 hover:bg-zinc-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-zinc-400 dark:hover:bg-zinc-800"
                            }
                          >
                            <Pin className="h-3 w-3" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setEditingThreadId(thread.thread_id);
                              setEditingThreadTitle(thread.title);
                            }}
                            aria-label={`Rename conversation ${thread.title}`}
                            className="rounded p-1 text-zinc-500 hover:bg-zinc-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-zinc-400 dark:hover:bg-zinc-800"
                          >
                            <Pencil className="h-3 w-3" aria-hidden="true" />
                          </button>
                          {isConfirmingDelete ? (
                            <>
                              <button
                                type="button"
                                onClick={() => {
                                  setConfirmDeleteThreadId(null);
                                  void onDeleteThread(thread.thread_id);
                                }}
                                aria-label={`Confirm delete conversation ${thread.title}`}
                                className="rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-semibold text-white hover:bg-red-700"
                              >
                                Delete
                              </button>
                              <button
                                type="button"
                                onClick={() => setConfirmDeleteThreadId(null)}
                                aria-label={`Cancel delete conversation ${thread.title}`}
                                className="rounded px-1 py-0.5 text-[10px] text-zinc-600 dark:text-zinc-300"
                              >
                                Cancel
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              onClick={() => setConfirmDeleteThreadId(thread.thread_id)}
                              aria-label={`Delete conversation ${thread.title}`}
                              className="rounded p-1 text-zinc-500 hover:bg-red-50 hover:text-red-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-zinc-400 dark:hover:bg-red-950/60 dark:hover:text-red-300"
                            >
                              <Trash2 className="h-3 w-3" aria-hidden="true" />
                            </button>
                          )}
                        </div>
                      </div>

                      {folders.length > 0 && (
                        <div className="mt-1.5 flex items-center gap-1.5">
                          <label
                            htmlFor={`move-thread-${thread.thread_id}`}
                            className="text-[10px] text-zinc-500 dark:text-zinc-400"
                          >
                            Folder:
                          </label>
                          <select
                            id={`move-thread-${thread.thread_id}`}
                            aria-label={`Move conversation ${thread.title} to folder`}
                            value={thread.folder_id ?? ""}
                            onChange={(e) =>
                              void onMoveThread(
                                thread.thread_id,
                                e.target.value ? e.target.value : null
                              )
                            }
                            className="min-w-0 flex-1 rounded border border-zinc-200 bg-white px-1.5 py-0.5 text-[10px] text-zinc-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200"
                          >
                            <option value="">Unfiled</option>
                            {folders.map((f) => (
                              <option key={f.folder_id} value={f.folder_id}>
                                {f.name}
                              </option>
                            ))}
                          </select>
                        </div>
                      )}
                    </>
                  )}
                </div>
              );
            })
          )}
        </div>
      </CardContent>
    </Card>
  );
}

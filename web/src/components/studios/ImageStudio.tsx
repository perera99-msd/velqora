"use client";

import * as React from "react";
import Link from "next/link";
import {
  AlertCircle,
  Download,
  Flag,
  ImageIcon,
  Layers,
  Loader2,
  Sparkles,
  Wand2,
} from "lucide-react";
import { ApiError, apiClient, type VelqoraApiClient } from "@/lib/api/client";
import type { CatalogModelItem, ModelCatalogResponse } from "@/lib/api/types";
import {
  studiosClient,
  type ImageAspectRatio,
  type StudioImageAssetItem,
  type StudiosApiClient,
} from "@/lib/studios";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { ReportTakedownModal } from "./ReportTakedownModal";

const ASPECT_RATIOS: ReadonlyArray<ImageAspectRatio> = [
  "1:1",
  "16:9",
  "9:16",
  "4:3",
];

const STYLE_PRESETS = [
  { value: "", label: "Default (Balanced)" },
  { value: "cinematic photography", label: "Cinematic Photography" },
  { value: "solarpunk illustration", label: "Solarpunk Illustration" },
  { value: "minimalist product studio", label: "Product Studio" },
  { value: "isometric 3d render", label: "Isometric 3D Render" },
] as const;

const STARTER_PROMPTS = [
  "Sunlit botanical glasshouse overlooking misty alpine peaks at dawn",
  "Minimalist ceramic espresso cup on warm oak table, soft morning window light",
  "Futuristic orbital library with floating warm lanterns, architectural wide shot",
] as const;

export function ImageStudio({
  client = studiosClient,
  catalogClient = apiClient,
  initialGallery,
  initialCatalog,
  skipInitialFetch = false,
}: {
  client?: StudiosApiClient;
  catalogClient?: VelqoraApiClient;
  initialGallery?: StudioImageAssetItem[];
  initialCatalog?: ModelCatalogResponse | null;
  skipInitialFetch?: boolean;
}) {
  const [prompt, setPrompt] = React.useState("");
  const [aspectRatio, setAspectRatio] = React.useState<ImageAspectRatio>("1:1");
  const [stylePreset, setStylePreset] = React.useState("");
  const [selectedModel, setSelectedModel] = React.useState("auto");
  const [catalog, setCatalog] = React.useState<ModelCatalogResponse | null>(
    initialCatalog ?? null
  );
  const [gallery, setGallery] = React.useState<StudioImageAssetItem[]>(
    initialGallery ?? []
  );
  const [loadingGallery, setLoadingGallery] = React.useState(!skipInitialFetch);
  const [enhancing, setEnhancing] = React.useState(false);
  const [generating, setGenerating] = React.useState(false);
  const [varyingAssetId, setVaryingAssetId] = React.useState<string | null>(null);
  const [statusMessage, setStatusMessage] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const [reportTarget, setReportTarget] = React.useState<StudioImageAssetItem | null>(
    null
  );

  React.useEffect(() => {
    if (skipInitialFetch) return;
    let active = true;
    setLoadingGallery(true);
    Promise.allSettled([
      client.listImageGallery({ limit: 24, offset: 0 }),
      catalogClient.listModels(),
    ])
      .then(([galRes, catRes]) => {
        if (!active) return;
        if (galRes.status === "fulfilled") {
          setGallery(galRes.value.items);
        }
        if (catRes.status === "fulfilled") {
          setCatalog(catRes.value);
        }
      })
      .finally(() => {
        if (active) setLoadingGallery(false);
      });
    return () => {
      active = false;
    };
  }, [client, catalogClient, skipInitialFetch]);

  const allModels: CatalogModelItem[] = catalog?.models ?? [];
  const imageModels = allModels.filter((m) => m.capabilities.includes("image_gen"));
  const nonImageModels = allModels
    .filter((m) => !m.capabilities.includes("image_gen"))
    .slice(0, 6);

  const selectedModelMeta = allModels.find((m) => m.model_id === selectedModel);

  const handleEnhancePrompt = async () => {
    if (!prompt.trim()) return;
    setEnhancing(true);
    setError(null);
    setStatusMessage("Enhancing prompt with your healthy text LLM...");
    try {
      const res = await client.enhanceImagePrompt({
        prompt: prompt.trim(),
        style_preset: stylePreset || null,
        aspect_ratio: aspectRatio,
      });
      setPrompt(res.enhanced_prompt);
      setStatusMessage(`Prompt enhanced via ${res.provider_id} (${res.model_id}).`);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Prompt enhancement failed. Please try again."
      );
      setStatusMessage("");
    } finally {
      setEnhancing(false);
    }
  };

  const handleGenerate = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!prompt.trim()) return;
    setGenerating(true);
    setError(null);
    setStatusMessage("Generating image across configured image_gen providers...");
    try {
      const item = await client.generateImage({
        prompt: prompt.trim(),
        aspect_ratio: aspectRatio,
        style_preset: stylePreset || null,
        model_id: selectedModel,
      });
      setGallery((prev) => [item, ...prev]);
      setStatusMessage(
        `Image generated via ${item.provider_id} (${item.model_id}) and saved to private R2.`
      );
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Image generation failed. Check your connected Image Studio keys."
      );
      setStatusMessage("");
    } finally {
      setGenerating(false);
    }
  };

  const handleVariation = async (source: StudioImageAssetItem) => {
    setVaryingAssetId(source.asset_id);
    setError(null);
    setStatusMessage("Generating visual variation...");
    try {
      const item = await client.generateImageVariation(source.asset_id, {
        aspect_ratio: aspectRatio,
        style_preset: stylePreset || null,
        model_id: selectedModel,
      });
      setGallery((prev) => [item, ...prev]);
      setStatusMessage(`Variation created via ${item.provider_id}.`);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Failed to generate variation."
      );
      setStatusMessage("");
    } finally {
      setVaryingAssetId(null);
    }
  };

  const handleTakenDown = (removedAssetId: string) => {
    setGallery((prev) => prev.filter((item) => item.asset_id !== removedAssetId));
    setStatusMessage("Asset reported and immediately removed from your gallery.");
  };

  return (
    <div className="space-y-6" data-testid="image-studio">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ImageIcon
                className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <CardTitle>Image Studio</CardTitle>
            </div>
            <Badge variant="success">Private R2 • Short-Lived Signed URLs</Badge>
          </div>
          <CardDescription>
            Generate images across your BYOK image providers (Cloudflare FLUX,
            Runware, Pollinations, BigModel, Agnes) with automatic failover.
          </CardDescription>
        </CardHeader>

        <CardContent>
          <form onSubmit={(e) => void handleGenerate(e)} className="space-y-4">
            <div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label
                  htmlFor="image-prompt-input"
                  className="text-xs font-semibold text-zinc-800 dark:text-zinc-200"
                >
                  Visual Prompt
                </label>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void handleEnhancePrompt()}
                  disabled={enhancing || generating || !prompt.trim()}
                  data-testid="enhance-prompt-btn"
                >
                  {enhancing ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <Wand2 className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  <span>{enhancing ? "Enhancing..." : "Enhance Prompt"}</span>
                </Button>
              </div>
              <textarea
                id="image-prompt-input"
                rows={3}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="Describe the scene, lighting, composition, and mood..."
                className="mt-1.5 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder:text-zinc-400"
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-3">
              <fieldset>
                <legend className="text-xs font-semibold text-zinc-800 dark:text-zinc-200">
                  Aspect Ratio
                </legend>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {ASPECT_RATIOS.map((ratio) => (
                    <Button
                      key={ratio}
                      type="button"
                      size="sm"
                      variant={aspectRatio === ratio ? "primary" : "outline"}
                      aria-pressed={aspectRatio === ratio}
                      onClick={() => setAspectRatio(ratio)}
                    >
                      {ratio}
                    </Button>
                  ))}
                </div>
              </fieldset>

              <div>
                <label
                  htmlFor="image-style-select"
                  className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
                >
                  Style Preset
                </label>
                <select
                  id="image-style-select"
                  value={stylePreset}
                  onChange={(e) => setStylePreset(e.target.value)}
                  className="mt-1.5 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
                >
                  {STYLE_PRESETS.map((preset) => (
                    <option key={preset.label} value={preset.value}>
                      {preset.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label
                  htmlFor="image-model-select"
                  className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
                >
                  Image Model
                </label>
                <select
                  id="image-model-select"
                  value={selectedModel}
                  onChange={(e) => setSelectedModel(e.target.value)}
                  className="mt-1.5 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
                >
                  <option value="auto">Auto Mode (Best Healthy Image Key)</option>
                  {imageModels.length > 0 ? (
                    <optgroup label="Compatible Image Models (image_gen)">
                      {imageModels.map((m) => (
                        <option key={m.model_id} value={m.model_id}>
                          {m.display_name} ({m.provider_id})
                        </option>
                      ))}
                    </optgroup>
                  ) : null}
                  {nonImageModels.length > 0 ? (
                    <optgroup label="Incompatible (Text-Only — Disabled)">
                      {nonImageModels.map((m) => (
                        <option key={m.model_id} value={m.model_id} disabled>
                          {m.display_name} — lacks image_gen
                        </option>
                      ))}
                    </optgroup>
                  ) : null}
                </select>
                {selectedModelMeta?.provider_terms?.ui_badge ? (
                  <p className="mt-1 text-[11px] text-zinc-600 dark:text-zinc-400">
                    Terms: {selectedModelMeta.provider_terms.ui_badge}
                  </p>
                ) : null}
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <p
                role="status"
                aria-live="polite"
                className="text-xs text-zinc-600 dark:text-zinc-300"
              >
                {statusMessage}
              </p>
              <Button
                type="submit"
                disabled={generating || !prompt.trim()}
                data-testid="generate-image-btn"
              >
                {generating ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <Sparkles className="h-4 w-4" aria-hidden="true" />
                )}
                <span>{generating ? "Generating..." : "Generate Image"}</span>
              </Button>
            </div>
          </form>

          {error ? (
            <div
              role="alert"
              className="mt-4 flex items-center gap-2 rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{error}</span>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <section aria-label="Private Image Gallery" className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-zinc-950 dark:text-zinc-50">
            Your Private Gallery ({gallery.length})
          </h2>
          <Link
            href="/onboarding"
            className="text-xs font-medium text-emerald-700 hover:underline dark:text-emerald-400"
          >
            Manage Image Provider Keys →
          </Link>
        </div>

        {loadingGallery || generating ? (
          <div
            data-testid="image-gallery-loading"
            aria-live="polite"
            className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
          >
            {[0, 1, 2].map((slot) => (
              <div
                key={slot}
                className="h-64 animate-pulse rounded-xl border border-zinc-200 bg-zinc-100 dark:border-zinc-800 dark:bg-zinc-900"
              />
            ))}
          </div>
        ) : null}

        {!loadingGallery && gallery.length === 0 ? (
          <Card data-testid="image-gallery-empty">
            <CardContent className="space-y-3 py-8 text-center">
              <p className="text-sm font-medium text-zinc-800 dark:text-zinc-200">
                No generated images yet. Pick a starter prompt or write your own above.
              </p>
              <div className="flex flex-wrap justify-center gap-2">
                {STARTER_PROMPTS.map((chip) => (
                  <Button
                    key={chip}
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => setPrompt(chip)}
                  >
                    {chip}
                  </Button>
                ))}
              </div>
            </CardContent>
          </Card>
        ) : null}

        {gallery.length > 0 ? (
          <div
            data-testid="image-gallery-grid"
            className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
          >
            {gallery.map((item) => (
              <Card
                key={item.asset_id}
                data-testid={`gallery-card-${item.asset_id}`}
                className="overflow-hidden"
              >
                <div className="relative aspect-square bg-zinc-100 dark:bg-zinc-950">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={item.download_url}
                    alt={
                      item.asset.prompt_summary ??
                      `Generated image ${item.asset.original_filename}`
                    }
                    className="h-full w-full object-cover"
                  />
                </div>
                <CardContent className="space-y-3 pt-4">
                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <Badge variant="default">{item.provider_id}</Badge>
                    <span className="text-[11px] text-zinc-600 dark:text-zinc-400">
                      {item.aspect_ratio}
                    </span>
                  </div>
                  <p className="line-clamp-2 text-xs text-zinc-700 dark:text-zinc-300">
                    {item.asset.prompt_summary ?? item.asset.original_filename}
                  </p>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => void handleVariation(item)}
                      disabled={varyingAssetId === item.asset_id}
                    >
                      <Layers className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>
                        {varyingAssetId === item.asset_id
                          ? "Varying..."
                          : "Generate Variation"}
                      </span>
                    </Button>
                    <Button asChild size="sm" variant="outline">
                      <a
                        href={item.download_url}
                        download={item.asset.original_filename}
                        rel="noopener noreferrer"
                      >
                        <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Download</span>
                      </a>
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      aria-label={`Report and take down ${item.asset.original_filename}`}
                      onClick={() => setReportTarget(item)}
                      data-testid={`report-asset-${item.asset_id}`}
                    >
                      <Flag className="h-3.5 w-3.5 text-red-700 dark:text-red-400" aria-hidden="true" />
                      <span>Report / Takedown</span>
                    </Button>
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>
        ) : null}
      </section>

      <ReportTakedownModal
        assetId={reportTarget?.asset_id ?? null}
        assetLabel={reportTarget?.asset.original_filename}
        open={reportTarget !== null}
        onOpenChange={(open) => {
          if (!open) setReportTarget(null);
        }}
        onTakenDown={handleTakenDown}
        client={client}
      />
    </div>
  );
}

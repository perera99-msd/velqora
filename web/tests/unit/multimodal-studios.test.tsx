import * as React from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { ImageStudio } from "@/components/studios/ImageStudio";
import { VoiceStudio } from "@/components/studios/VoiceStudio";
import { VideoStudio } from "@/components/studios/VideoStudio";
import { ReportTakedownModal } from "@/components/studios/ReportTakedownModal";
import {
  StudiosApiClient,
  type StudioImageAssetItem,
  type VideoStudioJobResponse,
} from "@/lib/studios";

const SAMPLE_IMAGE_URL =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=";

function makeImageItem(id: string, prompt: string): StudioImageAssetItem {
  return {
    asset_id: id,
    asset: {
      asset_id: id,
      thread_id: null,
      studio_type: "image",
      direction: "generated",
      original_filename: `velqora-image-${id.slice(0, 6)}.png`,
      mime_type: "image/png",
      byte_size: 128,
      sha256_hex: "0".repeat(64),
      scan_status: "clean",
      provider_id: "cloudflare-workers-ai",
      model_id: "@cf/black-forest-labs/flux-1-schnell",
      prompt_summary: prompt,
      expires_at: "2026-12-31T00:00:00Z",
      created_at: "2026-12-08T00:00:00Z",
      updated_at: "2026-12-08T00:00:00Z",
    },
    download_url: SAMPLE_IMAGE_URL,
    expires_in_seconds: 300,
    expires_at: "2026-12-08T00:05:00Z",
    aspect_ratio: "16:9",
    style_preset: "cinematic photography",
    provider_id: "cloudflare-workers-ai",
    model_id: "@cf/black-forest-labs/flux-1-schnell",
  };
}

function makeStoryboardJob(): VideoStudioJobResponse {
  return {
    job_id: "job-sb-0001",
    status: "succeeded",
    mode: "storyboard",
    progress_pct: 100,
    prompt_summary: "Ocean lighthouse at twilight",
    aspect_ratio: "16:9",
    retry_count: 0,
    max_retries: 2,
    max_duration_seconds: 300,
    asset_id: null,
    download_url: null,
    expires_in_seconds: null,
    frames: [1, 2, 3, 4].map((idx) => ({
      frame_index: idx,
      scene_description: `Shot ${idx}: coastal lighthouse sequence`,
      asset_id: `frame-asset-${idx}`,
      download_url: SAMPLE_IMAGE_URL,
      expires_in_seconds: 300,
      provider_id: "cloudflare-workers-ai",
      model_id: "@cf/black-forest-labs/flux-1-schnell",
    })),
    provider_id: "cloudflare-workers-ai",
    model_id: "@cf/black-forest-labs/flux-1-schnell",
    error_code: null,
    error_message: null,
    created_at: "2026-12-08T00:00:00Z",
    updated_at: "2026-12-08T00:00:01Z",
  };
}

describe("Sprint 4 Part C — Multimodal Studios Component & State Tests", () => {
  it("Image Studio: enhances prompt, generates image into gallery, and removes asset via Report/Takedown", async () => {
    const user = userEvent.setup();
    const mockClient = new StudiosApiClient({ baseUrl: "http://localhost:8000" });

    vi.spyOn(mockClient, "enhanceImagePrompt").mockResolvedValue({
      original_prompt: "glass observatory",
      enhanced_prompt:
        "glass observatory above misty alpine peaks, golden hour cinematic detail",
      provider_id: "groq",
      model_id: "openai/gpt-oss-120b",
    });
    const generated = makeImageItem(
      "img-asset-0001",
      "glass observatory above misty alpine peaks"
    );
    vi.spyOn(mockClient, "generateImage").mockResolvedValue(generated);
    const reportSpy = vi.spyOn(mockClient, "reportMediaAsset").mockResolvedValue({
      report_id: "rep-0001",
      asset_id: "img-asset-0001",
      reason: "unsafe_content",
      notes: "Test removal",
      status: "taken_down",
      taken_down: true,
      created_at: "2026-12-08T00:00:00Z",
      resolved_at: "2026-12-08T00:00:00Z",
    });

    render(<ImageStudio client={mockClient} skipInitialFetch />);

    expect(screen.getByTestId("image-gallery-empty")).toBeInTheDocument();

    const promptInput = screen.getByLabelText("Visual Prompt");
    await user.type(promptInput, "glass observatory");

    await user.click(screen.getByTestId("enhance-prompt-btn"));
    await waitFor(() =>
      expect(promptInput).toHaveValue(
        "glass observatory above misty alpine peaks, golden hour cinematic detail"
      )
    );

    await user.click(screen.getByTestId("generate-image-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("gallery-card-img-asset-0001")).toBeInTheDocument()
    );

    await user.click(screen.getByTestId("report-asset-img-asset-0001"));
    expect(screen.getByTestId("report-takedown-modal")).toBeInTheDocument();

    await user.click(screen.getByTestId("confirm-takedown-btn"));
    await waitFor(() => expect(reportSpy).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(
        screen.queryByTestId("gallery-card-img-asset-0001")
      ).not.toBeInTheDocument()
    );
  });

  it("Voice Studio: polls ClamAV pending_scan -> clean STT transcript & blocks infected uploads; supports TTS", async () => {
    const user = userEvent.setup();
    const mockClient = new StudiosApiClient({ baseUrl: "http://localhost:8000" });

    // 1. Clean flow: pending_scan -> clean -> STT transcript + summary + action items
    vi.spyOn(mockClient, "uploadMedia").mockResolvedValueOnce({
      asset_id: "audio-clean-1",
      thread_id: null,
      studio_type: "audio_stt",
      direction: "uploaded",
      original_filename: "standup.wav",
      mime_type: "audio/wav",
      byte_size: 1024,
      sha256_hex: "a".repeat(64),
      scan_status: "pending_scan",
      provider_id: null,
      model_id: null,
      prompt_summary: null,
      expires_at: null,
      created_at: "2026-12-08T00:00:00Z",
      updated_at: "2026-12-08T00:00:00Z",
    });
    vi.spyOn(mockClient, "getMediaAsset").mockResolvedValueOnce({
      asset_id: "audio-clean-1",
      thread_id: null,
      studio_type: "audio_stt",
      direction: "uploaded",
      original_filename: "standup.wav",
      mime_type: "audio/wav",
      byte_size: 1024,
      sha256_hex: "a".repeat(64),
      scan_status: "clean",
      provider_id: null,
      model_id: null,
      prompt_summary: null,
      expires_at: null,
      created_at: "2026-12-08T00:00:00Z",
      updated_at: "2026-12-08T00:00:01Z",
    });
    vi.spyOn(mockClient, "transcribeVoice").mockResolvedValueOnce({
      asset_id: "audio-clean-1",
      transcript_asset_id: "tr-0001",
      transcript: "Ship Sprint 4 Multimodal Studios UI and run WCAG checks.",
      summary: "Team aligned on Sprint 4 UI launch.",
      action_items: ["Run axe-core checks", "Verify Playwright E2E"],
      language: "en",
      provider_id: "groq",
      model_id: "whisper-large-v3-turbo",
      summary_provider_id: "groq",
      summary_model_id: "openai/gpt-oss-120b",
    });

    render(<VoiceStudio client={mockClient} pollIntervalMs={5} />);

    const fileInput = screen.getByTestId("stt-file-input") as HTMLInputElement;
    const wavFile = new File(["RIFF"], "standup.wav", { type: "audio/wav" });
    await user.upload(fileInput, wavFile);
    await user.click(screen.getByTestId("run-stt-btn"));

    await waitFor(() =>
      expect(screen.getByTestId("stt-results")).toBeInTheDocument()
    );
    expect(screen.getByText(/Verified Clean/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Ship Sprint 4 Multimodal Studios UI/i)
    ).toBeInTheDocument();
    expect(screen.getByText("Run axe-core checks")).toBeInTheDocument();

    // 2. Infected flow: pending_scan -> infected -> Blocked banner
    vi.spyOn(mockClient, "uploadMedia").mockResolvedValueOnce({
      asset_id: "audio-infected-2",
      thread_id: null,
      studio_type: "audio_stt",
      direction: "uploaded",
      original_filename: "infected.wav",
      mime_type: "audio/wav",
      byte_size: 512,
      sha256_hex: "b".repeat(64),
      scan_status: "pending_scan",
      provider_id: null,
      model_id: null,
      prompt_summary: null,
      expires_at: null,
      created_at: "2026-12-08T00:00:00Z",
      updated_at: "2026-12-08T00:00:00Z",
    });
    vi.spyOn(mockClient, "getMediaAsset").mockResolvedValueOnce({
      asset_id: "audio-infected-2",
      thread_id: null,
      studio_type: "audio_stt",
      direction: "uploaded",
      original_filename: "infected.wav",
      mime_type: "audio/wav",
      byte_size: 512,
      sha256_hex: "b".repeat(64),
      scan_status: "infected",
      provider_id: null,
      model_id: null,
      prompt_summary: null,
      expires_at: null,
      created_at: "2026-12-08T00:00:00Z",
      updated_at: "2026-12-08T00:00:01Z",
    });

    await user.upload(
      fileInput,
      new File(["EICAR"], "infected.wav", { type: "audio/wav" })
    );
    await user.click(screen.getByTestId("run-stt-btn"));

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        /Blocked: Malware detected/i
      )
    );

    // 3. TTS Tab: synthesize audio and render player + download link
    vi.spyOn(mockClient, "synthesizeSpeech").mockResolvedValueOnce({
      asset_id: "tts-0001",
      asset: {
        asset_id: "tts-0001",
        thread_id: null,
        studio_type: "audio_tts",
        direction: "generated",
        original_filename: "velqora-tts.mp3",
        mime_type: "audio/mpeg",
        byte_size: 4096,
        sha256_hex: "c".repeat(64),
        scan_status: "clean",
        provider_id: "groq",
        model_id: "orpheus-v1-english",
        prompt_summary: "Hello VELQORA",
        expires_at: null,
        created_at: "2026-12-08T00:00:00Z",
        updated_at: "2026-12-08T00:00:00Z",
      },
      download_url: "https://r2.velqora.invalid/users/u1/tts-0001.mp3?X-Amz-Expires=300",
      expires_in_seconds: 300,
      expires_at: "2026-12-08T00:05:00Z",
      format: "mp3",
      voice_id: "en-alloy",
      provider_id: "groq",
      model_id: "orpheus-v1-english",
    });

    await user.click(screen.getByRole("tab", { name: /Text-to-Speech/i }));
    await user.type(screen.getByLabelText("Script to Synthesize"), "Hello VELQORA");
    await user.click(screen.getByTestId("synthesize-tts-btn"));

    await waitFor(() =>
      expect(screen.getByTestId("tts-result-card")).toBeInTheDocument()
    );
    expect(screen.getByRole("link", { name: /Download MP3/i })).toBeInTheDocument();
  });

  it("Video Studio: gates Alibaba Wan behind Free-Quota modal, polls async job, and renders 4-frame Storyboard", async () => {
    const user = userEvent.setup();
    const mockClient = new StudiosApiClient({ baseUrl: "http://localhost:8000" });

    const submitSpy = vi
      .spyOn(mockClient, "submitVideoJob")
      .mockResolvedValueOnce({
        job_id: "job-vid-0001",
        status: "queued",
        mode: "video",
        progress_pct: 10,
        prompt_summary: "Bamboo rain forest",
        aspect_ratio: "16:9",
        retry_count: 0,
        max_retries: 2,
        max_duration_seconds: 300,
        asset_id: null,
        download_url: null,
        expires_in_seconds: null,
        frames: [],
        provider_id: "alibaba-model-studio-sg",
        model_id: "wan-2.5-t2v",
        error_code: null,
        error_message: null,
        created_at: "2026-12-08T00:00:00Z",
        updated_at: "2026-12-08T00:00:00Z",
      })
      .mockResolvedValueOnce(makeStoryboardJob());

    vi.spyOn(mockClient, "getVideoJob").mockResolvedValueOnce({
      job_id: "job-vid-0001",
      status: "succeeded",
      mode: "video",
      progress_pct: 100,
      prompt_summary: "Bamboo rain forest",
      aspect_ratio: "16:9",
      retry_count: 0,
      max_retries: 2,
      max_duration_seconds: 300,
      asset_id: "vid-asset-0001",
      download_url: "https://r2.velqora.invalid/users/u1/vid-0001.mp4?X-Amz-Expires=300",
      expires_in_seconds: 300,
      frames: [],
      provider_id: "alibaba-model-studio-sg",
      model_id: "wan-2.5-t2v",
      error_code: null,
      error_message: null,
      created_at: "2026-12-08T00:00:00Z",
      updated_at: "2026-12-08T00:00:02Z",
    });

    render(<VideoStudio client={mockClient} pollIntervalMs={5} />);

    await user.type(
      screen.getByLabelText("Video Scene Prompt"),
      "Bamboo rain forest"
    );
    await user.selectOptions(
      screen.getByLabelText("Video Model"),
      "wan-2.5-t2v"
    );
    await user.click(screen.getByTestId("submit-video-job-btn"));

    // Alibaba modal MUST block submission until acknowledged
    expect(screen.getByTestId("alibaba-free-quota-modal")).toBeInTheDocument();
    expect(submitSpy).not.toHaveBeenCalled();

    await user.click(screen.getByTestId("confirm-alibaba-terms-btn"));
    await waitFor(() =>
      expect(submitSpy).toHaveBeenCalledWith(
        expect.objectContaining({ acknowledge_free_quota_terms: true }),
        expect.any(String)
      )
    );
    await waitFor(() =>
      expect(screen.getByTestId("video-player-section")).toBeInTheDocument()
    );

    // Second submit returns 4-frame Storyboard Fallback
    await user.selectOptions(screen.getByLabelText("Video Model"), "auto");
    await user.click(screen.getByTestId("submit-video-job-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("storyboard-fallback-grid")).toBeInTheDocument()
    );
    expect(screen.getByTestId("storyboard-frame-1")).toBeInTheDocument();
    expect(screen.getByTestId("storyboard-frame-4")).toBeInTheDocument();
  });
});

describe.each(["light", "dark"] as const)(
  "WCAG 2.1 AA axe accessibility checks (%s theme) — Multimodal Studios",
  (theme) => {
    it("Image Studio has zero axe violations", async () => {
      document.documentElement.classList.toggle("dark", theme === "dark");
      const { container } = render(
        <ImageStudio
          skipInitialFetch
          initialGallery={[makeImageItem("axe-img-1", "Alpine dawn")]}
        />
      );
      const res = await axe.run(container);
      expect(res.violations).toEqual([]);
    });

    it("Voice Studio (STT & TTS tabs) has zero axe violations", async () => {
      document.documentElement.classList.toggle("dark", theme === "dark");
      const { container: sttContainer } = render(<VoiceStudio initialTab="stt" />);
      expect((await axe.run(sttContainer)).violations).toEqual([]);

      const { container: ttsContainer } = render(<VoiceStudio initialTab="tts" />);
      expect((await axe.run(ttsContainer)).violations).toEqual([]);
    });

    it("Video Studio (Empty & Storyboard Fallback) has zero axe violations", async () => {
      document.documentElement.classList.toggle("dark", theme === "dark");
      const { container: emptyContainer } = render(<VideoStudio />);
      expect((await axe.run(emptyContainer)).violations).toEqual([]);

      const { container: sbContainer } = render(
        <VideoStudio initialJob={makeStoryboardJob()} />
      );
      expect((await axe.run(sbContainer)).violations).toEqual([]);
    });

    it("Report / Takedown Modal has zero axe violations", async () => {
      document.documentElement.classList.toggle("dark", theme === "dark");
      render(
        <ReportTakedownModal
          assetId="axe-asset-1"
          assetLabel="sample.png"
          open
          onOpenChange={() => {}}
          onTakenDown={() => {}}
        />
      );
      expect((await axe.run(document.body)).violations).toEqual([]);
    });
  }
);

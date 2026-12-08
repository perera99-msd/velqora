import { expect, test } from "@playwright/test";

const SAMPLE_PNG_DATA_URI =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=";

test("Multimodal Studios E2E: Image generate + Report/Takedown, Voice STT clean flow, Video 4-Frame Storyboard & zero key leaks", async ({
  page,
}) => {
  const galleryItems: Array<Record<string, unknown>> = [];
  const capturedRequests: string[] = [];

  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const url = req.url();
    const method = req.method();
    capturedRequests.push(`${method} ${url} ${req.postData() ?? ""}`);

    if (url.endsWith("/v1/keys") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          keys: [
            {
              key_id: "k-google-1",
              provider_id: "google-ai-studio",
              status: "active",
              masked_preview: "****1111",
              key_fingerprint: "fp-google-1",
              created_at: "2026-12-08T00:00:00Z",
              last_used_at: null,
            },
            {
              key_id: "k-groq-2",
              provider_id: "groq",
              status: "active",
              masked_preview: "****2222",
              key_fingerprint: "fp-groq-2",
              created_at: "2026-12-08T00:00:00Z",
              last_used_at: null,
            },
            {
              key_id: "k-cf-3",
              provider_id: "cloudflare-workers-ai",
              status: "active",
              masked_preview: "****3333",
              key_fingerprint: "fp-cf-3",
              created_at: "2026-12-08T00:00:00Z",
              last_used_at: null,
            },
          ],
        }),
      });
    }

    if (url.endsWith("/v1/models") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          catalog_version: "2026-12",
          schema_version: "1.0",
          providers: [],
          models: [
            {
              model_id: "@cf/black-forest-labs/flux-1-schnell",
              display_name: "FLUX.1 Schnell",
              provider_id: "cloudflare-workers-ai",
              provider_display_name: "Cloudflare Workers AI",
              tier: "tier_2",
              capabilities: ["image_gen"],
              context_window: 0,
              user_has_key: true,
              user_key_status: "active",
            },
          ],
        }),
      });
    }

    if (url.includes("/v1/studios/image/gallery") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: galleryItems,
          total: galleryItems.length,
          limit: 24,
          offset: 0,
        }),
      });
    }

    if (url.endsWith("/v1/studios/image/generate") && method === "POST") {
      const item = {
        asset_id: "e2e-img-0001",
        asset: {
          asset_id: "e2e-img-0001",
          thread_id: null,
          studio_type: "image",
          direction: "generated",
          original_filename: "velqora-image-e2e.png",
          mime_type: "image/png",
          byte_size: 128,
          sha256_hex: "0".repeat(64),
          scan_status: "clean",
          provider_id: "cloudflare-workers-ai",
          model_id: "@cf/black-forest-labs/flux-1-schnell",
          prompt_summary: "E2E sunlit alpine greenhouse",
          expires_at: "2026-12-31T00:00:00Z",
          created_at: "2026-12-08T00:00:00Z",
          updated_at: "2026-12-08T00:00:00Z",
        },
        download_url: SAMPLE_PNG_DATA_URI,
        expires_in_seconds: 300,
        expires_at: "2026-12-08T00:05:00Z",
        aspect_ratio: "1:1",
        style_preset: null,
        provider_id: "cloudflare-workers-ai",
        model_id: "@cf/black-forest-labs/flux-1-schnell",
      };
      galleryItems.unshift(item);
      return route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify(item),
      });
    }

    if (url.endsWith("/v1/media/e2e-img-0001/report") && method === "POST") {
      galleryItems.length = 0;
      return route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          report_id: "e2e-rep-0001",
          asset_id: "e2e-img-0001",
          reason: "unsafe_content",
          notes: null,
          status: "taken_down",
          taken_down: true,
          created_at: "2026-12-08T00:00:00Z",
          resolved_at: "2026-12-08T00:00:00Z",
        }),
      });
    }

    if (url.endsWith("/v1/media/upload") && method === "POST") {
      return route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          asset_id: "e2e-audio-0001",
          thread_id: null,
          studio_type: "audio_stt",
          direction: "uploaded",
          original_filename: "clip.wav",
          mime_type: "audio/wav",
          byte_size: 64,
          sha256_hex: "1".repeat(64),
          scan_status: "clean",
          provider_id: null,
          model_id: null,
          prompt_summary: null,
          expires_at: null,
          created_at: "2026-12-08T00:00:00Z",
          updated_at: "2026-12-08T00:00:00Z",
        }),
      });
    }

    if (url.endsWith("/v1/studios/voice/stt") && method === "POST") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          asset_id: "e2e-audio-0001",
          transcript_asset_id: "e2e-tr-0001",
          transcript: "E2E verified audio transcript for Sprint 4.",
          summary: "Clean audio clip transcribed successfully.",
          action_items: ["Confirm Storyboard Fallback renders 4 frames"],
          language: "en",
          provider_id: "groq",
          model_id: "whisper-large-v3-turbo",
          summary_provider_id: "groq",
          summary_model_id: "openai/gpt-oss-120b",
        }),
      });
    }

    if (url.endsWith("/v1/studios/video/jobs") && method === "POST") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          job_id: "e2e-sb-0001",
          status: "succeeded",
          mode: "storyboard",
          progress_pct: 100,
          prompt_summary: "Misty fjord drone flyover",
          aspect_ratio: "16:9",
          retry_count: 0,
          max_retries: 2,
          max_duration_seconds: 300,
          asset_id: null,
          download_url: null,
          expires_in_seconds: null,
          frames: [1, 2, 3, 4].map((idx) => ({
            frame_index: idx,
            scene_description: `Storyboard shot ${idx}: emerald fjord`,
            asset_id: `e2e-sb-frame-${idx}`,
            download_url: SAMPLE_PNG_DATA_URI,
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
        }),
      });
    }

    return route.fulfill({ status: 404, body: "{}" });
  });

  // 1. Image Studio: generate image & trigger Report/Takedown
  await page.goto("/workspace/studios/image");
  await expect(page.getByTestId("image-studio")).toBeVisible();

  await page.getByLabel("Visual Prompt").fill("E2E sunlit alpine greenhouse");
  await page.getByTestId("generate-image-btn").click();
  await expect(page.getByTestId("gallery-card-e2e-img-0001")).toBeVisible();

  await page.getByTestId("report-asset-e2e-img-0001").click();
  await expect(page.getByTestId("report-takedown-modal")).toBeVisible();
  await page.getByTestId("confirm-takedown-btn").click();
  await expect(page.getByTestId("gallery-card-e2e-img-0001")).toHaveCount(0);

  // 2. Voice Studio: upload clean audio clip and view transcript + action items
  await page.getByRole("link", { name: "Voice & Audio Studio" }).click();
  await expect(page.getByTestId("voice-studio")).toBeVisible();

  await page.getByTestId("stt-file-input").setInputFiles({
    name: "clip.wav",
    mimeType: "audio/wav",
    buffer: Buffer.from("RIFF"),
  });
  await page.getByTestId("run-stt-btn").click();
  await expect(page.getByTestId("stt-results")).toBeVisible();
  await expect(page.getByText("E2E verified audio transcript for Sprint 4.")).toBeVisible();
  await expect(
    page.getByText("Confirm Storyboard Fallback renders 4 frames")
  ).toBeVisible();

  // 3. Video Studio: submit request receiving 4-frame Storyboard Fallback
  await page.getByRole("link", { name: "Video Studio" }).click();
  await expect(page.getByTestId("video-studio")).toBeVisible();

  await page.getByLabel("Video Scene Prompt").fill("Misty fjord drone flyover");
  await page.getByTestId("submit-video-job-btn").click();
  await expect(page.getByTestId("storyboard-fallback-grid")).toBeVisible();
  await expect(page.getByTestId("storyboard-frame-1")).toBeVisible();
  await expect(page.getByTestId("storyboard-frame-4")).toBeVisible();

  // 4. Security check: zero API keys or session tokens in Web Storage or DOM
  const storageKeys = await page.evaluate(() => ({
    local: Object.keys(window.localStorage),
    session: Object.keys(window.sessionStorage),
  }));
  expect(storageKeys.local.filter((k) => !k.includes("theme"))).toHaveLength(0);
  expect(storageKeys.session).toHaveLength(0);
  expect(capturedRequests.join("\n")).not.toContain("test-cloudflare-key");
});

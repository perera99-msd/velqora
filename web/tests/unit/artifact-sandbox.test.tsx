import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import {
  buildArtifactCspHeader,
  buildArtifactSecurityHeaders,
  isArtifactHostRequest,
  isTrustedAppOrigin,
} from "@/lib/artifacts/security";
import {
  ArtifactPreviewDrawer,
  buildArtifactPayload,
} from "@/components/workspace/ArtifactPreviewDrawer";
import { ArtifactViewerClient } from "@/app/artifact-viewer/artifact-viewer-client";

describe("Trust Zone 2 — Artifact Sandbox Security & Headers", () => {
  it("enforces strict CSP (connect-src 'none', frame-ancestors) and host isolation", () => {
    const csp = buildArtifactCspHeader({
      appOrigin: "https://app.velqora.example",
      artifactOrigin: "https://usercontent.velqora.example",
    });
    expect(csp).toContain("connect-src 'none'");
    expect(csp).toContain("form-action 'none'");
    expect(csp).toContain("base-uri 'none'");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("frame-ancestors https://app.velqora.example");

    const headers = buildArtifactSecurityHeaders({
      appOrigin: "https://app.velqora.example",
      artifactOrigin: "https://usercontent.velqora.example",
    });
    expect(headers["X-Content-Type-Options"]).toBe("nosniff");
    expect(headers["Referrer-Policy"]).toBe("no-referrer");
    expect(headers["X-Frame-Options"]).toBeUndefined();

    expect(
      isArtifactHostRequest(
        "usercontent.velqora.example",
        "https://usercontent.velqora.example",
        "https://app.velqora.example"
      )
    ).toBe(true);
    expect(
      isArtifactHostRequest(
        "app.velqora.example",
        "https://usercontent.velqora.example",
        "https://app.velqora.example"
      )
    ).toBe(false);

    expect(
      isTrustedAppOrigin(
        "https://app.velqora.example",
        "https://app.velqora.example"
      )
    ).toBe(true);
    expect(
      isTrustedAppOrigin("https://evil.invalid", "https://app.velqora.example")
    ).toBe(false);
    expect(isTrustedAppOrigin("null", "https://app.velqora.example")).toBe(false);
  });

  it("mounts iframe strictly with sandbox='allow-scripts' (no allow-same-origin) and supports Preview/Source toggle", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const artifact = buildArtifactPayload({
      language: "html",
      content: "<h1>Sandbox Preview</h1>",
      title: "Landing Hero",
    });

    render(
      <ArtifactPreviewDrawer
        artifact={artifact}
        theme="dark"
        artifactOrigin="http://127.0.0.1:3001"
        onClose={onClose}
      />
    );

    const iframe = screen.getByTestId("artifact-sandbox-iframe");
    expect(iframe).toHaveAttribute(
      "src",
      "http://127.0.0.1:3001/artifact-viewer"
    );
    expect(iframe).toHaveAttribute("sandbox", "allow-scripts");
    expect(iframe.getAttribute("sandbox")).not.toContain("allow-same-origin");
    expect(iframe.getAttribute("sandbox")).not.toContain("allow-top-navigation");
    expect(iframe.getAttribute("sandbox")).not.toContain("allow-forms");
    expect(iframe.getAttribute("sandbox")).not.toContain("allow-popups");
    expect(iframe).toHaveAttribute("referrerpolicy", "no-referrer");

    expect(screen.getByText("Isolated Sandbox")).toBeInTheDocument();
    expect(screen.getByText("HTML")).toBeInTheDocument();

    // Toggle to Source view -> displays raw code
    await user.click(screen.getByRole("button", { name: "Source" }));
    expect(screen.getByTestId("artifact-source-code")).toHaveTextContent(
      "<h1>Sandbox Preview</h1>"
    );

    // Toggle back to Preview -> iframe mounts again
    await user.click(screen.getByRole("button", { name: "Preview" }));
    expect(screen.getByTestId("artifact-sandbox-iframe")).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Close artifact preview drawer" })
    );
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("rejects postMessage from untrusted origins and renders HTML, React, and Mermaid from trusted app origin", async () => {
    render(<ArtifactViewerClient trustedAppOrigin="http://localhost:3000" />);

    expect(screen.getByTestId("artifact-viewer-waiting")).toBeInTheDocument();

    // 1. Untrusted origin MUST be ignored
    fireEvent(
      window,
      new MessageEvent("message", {
        origin: "https://attacker.invalid",
        data: {
          type: "velqora:render-artifact",
          artifactId: "art-evil",
          kind: "html",
          code: "<p>Should never render</p>",
          theme: "light",
        },
      })
    );
    expect(screen.queryByText("Should never render")).not.toBeInTheDocument();
    expect(screen.getByTestId("artifact-viewer-waiting")).toBeInTheDocument();

    // 2. Trusted HTML artifact renders cleanly
    fireEvent(
      window,
      new MessageEvent("message", {
        origin: "http://localhost:3000",
        data: {
          type: "velqora:render-artifact",
          artifactId: "art-html",
          kind: "html",
          code: "<section><h2>Trusted HTML OK</h2></section>",
          theme: "light",
        },
      })
    );
    await waitFor(() => {
      expect(screen.getByText("Trusted HTML OK")).toBeInTheDocument();
    });

    // 3. Trusted React/JSX artifact compiles & renders interactively
    fireEvent(
      window,
      new MessageEvent("message", {
        origin: "http://localhost:3000",
        data: {
          type: "velqora:render-artifact",
          artifactId: "art-react",
          kind: "react",
          code: `export default function DemoCard() {
            const [count, setCount] = useState(1);
            return <div className="p-2"><span>Counter: {count}</span><button onClick={() => setCount(count + 1)}>Inc</button></div>;
          }`,
          theme: "dark",
        },
      })
    );
    await waitFor(() => {
      expect(screen.getByText("Counter: 1")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Inc" }));
    expect(screen.getByText("Counter: 2")).toBeInTheDocument();

    // 4. Trusted Mermaid diagram renders SVG cleanly in dark theme
    fireEvent(
      window,
      new MessageEvent("message", {
        origin: "http://localhost:3000",
        data: {
          type: "velqora:render-artifact",
          artifactId: "art-mermaid",
          kind: "mermaid",
          code: "flowchart LR\n  A[Browser Zone 1] --> B[Sandbox Zone 2]",
          theme: "dark",
        },
      })
    );
    await waitFor(() => {
      const mermaidRoot = screen.getByTestId("artifact-mermaid-root");
      expect(mermaidRoot.querySelector("svg")).not.toBeNull();
      expect(mermaidRoot).toHaveTextContent("Browser Zone 1");
      expect(mermaidRoot).toHaveTextContent("Sandbox Zone 2");
    });
  });
});

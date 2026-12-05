/**
 * Zero-network deterministic SVG Mermaid diagram renderer (Light & Dark themes).
 * Supports flowchart / graph (TD, TB, LR, RL), sequenceDiagram, and stateDiagram.
 */

function escapeXml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

interface Palette {
  bg: string;
  nodeFill: string;
  nodeStroke: string;
  text: string;
  edge: string;
  edgeLabelBg: string;
}

function getPalette(theme: "light" | "dark"): Palette {
  if (theme === "dark") {
    return {
      bg: "#09090b",
      nodeFill: "#18181b",
      nodeStroke: "#10b981",
      text: "#f4f4f5",
      edge: "#a1a1aa",
      edgeLabelBg: "#27272a",
    };
  }
  return {
    bg: "#ffffff",
    nodeFill: "#ecfdf5",
    nodeStroke: "#047857",
    text: "#09090b",
    edge: "#52525b",
    edgeLabelBg: "#f4f4f5",
  };
}

interface FlowNode {
  id: string;
  label: string;
}

interface FlowEdge {
  from: string;
  to: string;
  label?: string;
}

function parseNodeToken(token: string): FlowNode {
  const trimmed = token.trim();
  const bracket = trimmed.match(/^([A-Za-z0-9_.-]+)\s*(?:\["?([^"\]]+)"?\]|\("?([^")]+)"?\)|\{"?([^"}]+)"?\})$/);
  if (bracket) {
    return {
      id: bracket[1],
      label: (bracket[2] ?? bracket[3] ?? bracket[4] ?? bracket[1]).trim(),
    };
  }
  const cleanId = trimmed.replace(/[^A-Za-z0-9_.-]/g, "") || trimmed;
  return { id: cleanId, label: trimmed };
}

function renderFlowchartSvg(
  lines: string[],
  horizontal: boolean,
  theme: "light" | "dark"
): string {
  const palette = getPalette(theme);
  const nodesMap = new Map<string, FlowNode>();
  const edges: FlowEdge[] = [];

  for (const rawLine of lines.slice(1)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("%%")) {
      continue;
    }
    const edgeMatch = line.match(
      /^(.+?)\s*(?:--\|([^|]+)\|-->|-->\|([^|]+)\||-->|---)\s*(.+)$/
    );
    if (edgeMatch) {
      const fromNode = parseNodeToken(edgeMatch[1]);
      const toNode = parseNodeToken(edgeMatch[4]);
      const label = (edgeMatch[2] ?? edgeMatch[3] ?? "").trim() || undefined;
      if (!nodesMap.has(fromNode.id) || fromNode.label !== fromNode.id) {
        nodesMap.set(fromNode.id, fromNode);
      }
      if (!nodesMap.has(toNode.id) || toNode.label !== toNode.id) {
        nodesMap.set(toNode.id, toNode);
      }
      edges.push({ from: fromNode.id, to: toNode.id, label });
    } else {
      const single = parseNodeToken(line);
      if (single.id) {
        nodesMap.set(single.id, single);
      }
    }
  }

  const nodes = Array.from(nodesMap.values());
  if (nodes.length === 0) {
    throw new Error("Mermaid flowchart has no recognizable nodes.");
  }

  const boxW = 156;
  const boxH = 44;
  const gap = 56;
  const pad = 28;

  const coords = new Map<string, { x: number; y: number }>();
  nodes.forEach((node, idx) => {
    const x = horizontal ? pad + idx * (boxW + gap) : pad;
    const y = horizontal ? pad + 12 : pad + idx * (boxH + gap);
    coords.set(node.id, { x, y });
  });

  const width = horizontal
    ? pad * 2 + nodes.length * boxW + Math.max(0, nodes.length - 1) * gap
    : Math.max(320, pad * 2 + boxW);
  const height = horizontal
    ? pad * 2 + boxH + 24
    : pad * 2 + nodes.length * boxH + Math.max(0, nodes.length - 1) * gap;

  const edgeSvg = edges
    .map((e) => {
      const a = coords.get(e.from);
      const b = coords.get(e.to);
      if (!a || !b) {
        return "";
      }
      const x1 = horizontal ? a.x + boxW : a.x + boxW / 2;
      const y1 = horizontal ? a.y + boxH / 2 : a.y + boxH;
      const x2 = horizontal ? b.x : b.x + boxW / 2;
      const y2 = horizontal ? b.y + boxH / 2 : b.y;
      const midX = (x1 + x2) / 2;
      const midY = (y1 + y2) / 2;

      return [
        `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${palette.edge}" stroke-width="2" marker-end="url(#vq-arrow)" />`,
        e.label
          ? `<rect x="${midX - 36}" y="${midY - 10}" width="72" height="18" rx="4" fill="${palette.edgeLabelBg}" /><text x="${midX}" y="${midY + 3}" text-anchor="middle" font-size="10" fill="${palette.text}">${escapeXml(e.label)}</text>`
          : "",
      ].join("");
    })
    .join("");

  const nodeSvg = nodes
    .map((node) => {
      const pos = coords.get(node.id)!;
      return [
        `<rect x="${pos.x}" y="${pos.y}" width="${boxW}" height="${boxH}" rx="8" fill="${palette.nodeFill}" stroke="${palette.nodeStroke}" stroke-width="1.75" />`,
        `<text x="${pos.x + boxW / 2}" y="${pos.y + boxH / 2 + 4}" text-anchor="middle" font-size="12" font-family="ui-sans-serif, system-ui, sans-serif" font-weight="600" fill="${palette.text}">${escapeXml(node.label)}</text>`,
      ].join("");
    })
    .join("");

  return `<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Mermaid flowchart diagram" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" style="max-width:100%;height:auto;background:${palette.bg};border-radius:8px;">
  <defs>
    <marker id="vq-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="${palette.edge}" />
    </marker>
  </defs>
  ${edgeSvg}
  ${nodeSvg}
</svg>`;
}

function renderSequenceSvg(lines: string[], theme: "light" | "dark"): string {
  const palette = getPalette(theme);
  const actors: string[] = [];
  const messages: Array<{ from: string; to: string; text: string }> = [];

  const ensureActor = (name: string) => {
    if (!actors.includes(name)) {
      actors.push(name);
    }
  };

  for (const rawLine of lines.slice(1)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("%%")) {
      continue;
    }
    const partMatch = line.match(/^participant\s+([A-Za-z0-9_.-]+)(?:\s+as\s+(.+))?$/i);
    if (partMatch) {
      ensureActor(partMatch[1]);
      continue;
    }
    const msgMatch = line.match(/^([A-Za-z0-9_.-]+)\s*-+>+?\s*([A-Za-z0-9_.-]+)\s*:\s*(.+)$/);
    if (msgMatch) {
      ensureActor(msgMatch[1]);
      ensureActor(msgMatch[2]);
      messages.push({
        from: msgMatch[1],
        to: msgMatch[2],
        text: msgMatch[3].trim(),
      });
    }
  }

  if (actors.length === 0) {
    throw new Error("Mermaid sequenceDiagram has no recognizable participants.");
  }

  const colW = 160;
  const pad = 24;
  const topY = 20;
  const boxH = 34;
  const rowH = 44;
  const width = pad * 2 + actors.length * colW;
  const height = topY + boxH + 36 + Math.max(1, messages.length) * rowH + 24;

  const actorX = (name: string) => pad + actors.indexOf(name) * colW + colW / 2;

  const lifelines = actors
    .map((actor) => {
      const cx = actorX(actor);
      return [
        `<rect x="${cx - 56}" y="${topY}" width="112" height="${boxH}" rx="6" fill="${palette.nodeFill}" stroke="${palette.nodeStroke}" stroke-width="1.5" />`,
        `<text x="${cx}" y="${topY + 21}" text-anchor="middle" font-size="12" font-weight="600" fill="${palette.text}">${escapeXml(actor)}</text>`,
        `<line x1="${cx}" y1="${topY + boxH}" x2="${cx}" y2="${height - 16}" stroke="${palette.edge}" stroke-dasharray="4 4" stroke-width="1.25" />`,
      ].join("");
    })
    .join("");

  const arrows = messages
    .map((msg, idx) => {
      const y = topY + boxH + 34 + idx * rowH;
      const x1 = actorX(msg.from);
      const x2 = actorX(msg.to);
      const midX = (x1 + x2) / 2;
      return [
        `<line x1="${x1}" y1="${y}" x2="${x2}" y2="${y}" stroke="${palette.edge}" stroke-width="1.75" marker-end="url(#vq-seq-arrow)" />`,
        `<text x="${midX}" y="${y - 6}" text-anchor="middle" font-size="11" fill="${palette.text}">${escapeXml(msg.text)}</text>`,
      ].join("");
    })
    .join("");

  return `<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Mermaid sequence diagram" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" style="max-width:100%;height:auto;background:${palette.bg};border-radius:8px;">
  <defs>
    <marker id="vq-seq-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="${palette.edge}" />
    </marker>
  </defs>
  ${lifelines}
  ${arrows}
</svg>`;
}

export function renderMermaidToSvg(
  source: string,
  theme: "light" | "dark"
): string {
  const lines = source
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l.length > 0);
  if (lines.length === 0) {
    throw new Error("Mermaid diagram source is empty.");
  }

  const header = lines[0];
  if (/^(flowchart|graph)\s+(LR|RL)\b/i.test(header)) {
    return renderFlowchartSvg(lines, true, theme);
  }
  if (/^(flowchart|graph)\b/i.test(header) || /^stateDiagram/i.test(header)) {
    return renderFlowchartSvg(lines, false, theme);
  }
  if (/^sequenceDiagram\b/i.test(header)) {
    return renderSequenceSvg(lines, theme);
  }

  throw new Error(
    `Unsupported Mermaid diagram header "${header}". Supported: flowchart, graph, sequenceDiagram, stateDiagram.`
  );
}

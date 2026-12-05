/**
 * Lightweight zero-CDN React/JSX preview compiler for Trust Zone 2 (`/artifact-viewer`).
 * Transforms JSX elements into `React.createElement(...)` calls using the locally bundled
 * React runtime so strict `connect-src 'none'` CSP requires zero external CDN fetches.
 */

import * as React from "react";

function findMatchingBrace(src: string, openIdx: number): number {
  let depth = 0;
  let inString: string | null = null;
  for (let i = openIdx; i < src.length; i += 1) {
    const ch = src[i];
    if (inString) {
      if (ch === "\\" && i + 1 < src.length) {
        i += 1;
        continue;
      }
      if (ch === inString) {
        inString = null;
      }
      continue;
    }
    if (ch === '"' || ch === "'" || ch === "`") {
      inString = ch;
    } else if (ch === "{") {
      depth += 1;
    } else if (ch === "}") {
      depth -= 1;
      if (depth === 0) {
        return i;
      }
    }
  }
  throw new Error("Unclosed '{' expression in JSX artifact.");
}

function parseAttributes(rawAttrs: string): string {
  const props: string[] = [];
  let i = 0;
  const len = rawAttrs.length;

  while (i < len) {
    while (i < len && /\s/.test(rawAttrs[i])) {
      i += 1;
    }
    if (i >= len) {
      break;
    }
    const nameStart = i;
    while (i < len && /[A-Za-z0-9_:-]/.test(rawAttrs[i])) {
      i += 1;
    }
    const name = rawAttrs.slice(nameStart, i);
    if (!name) {
      i += 1;
      continue;
    }
    while (i < len && /\s/.test(rawAttrs[i])) {
      i += 1;
    }
    if (rawAttrs[i] !== "=") {
      props.push(`${JSON.stringify(name)}: true`);
      continue;
    }
    i += 1; // skip '='
    while (i < len && /\s/.test(rawAttrs[i])) {
      i += 1;
    }
    if (rawAttrs[i] === '"' || rawAttrs[i] === "'") {
      const quote = rawAttrs[i];
      i += 1;
      const valStart = i;
      while (i < len && rawAttrs[i] !== quote) {
        if (rawAttrs[i] === "\\") {
          i += 2;
        } else {
          i += 1;
        }
      }
      const val = rawAttrs.slice(valStart, i);
      i += 1;
      props.push(`${JSON.stringify(name)}: ${JSON.stringify(val)}`);
    } else if (rawAttrs[i] === "{") {
      const endBrace = findMatchingBrace(rawAttrs, i);
      const expr = transpileJsx(rawAttrs.slice(i + 1, endBrace));
      props.push(`${JSON.stringify(name)}: (${expr})`);
      i = endBrace + 1;
    }
  }

  return props.length > 0 ? `{ ${props.join(", ")} }` : "null";
}

function parseJsxElement(src: string, start: number): { code: string; end: number } {
  // Fragment <>...</>
  if (src.startsWith("<>", start)) {
    const { children, end } = parseJsxChildren(src, start + 2, "");
    return {
      code: `React.createElement(React.Fragment, null${children.length ? `, ${children.join(", ")}` : ""})`,
      end,
    };
  }

  const tagMatch = src.slice(start).match(/^<([A-Za-z][A-Za-z0-9_.]*)/);
  if (!tagMatch) {
    return { code: "<", end: start + 1 };
  }
  const tagName = tagMatch[1];
  let i = start + tagMatch[0].length;
  const attrStart = i;

  // Scan until closing '>' or '/>', skipping quoted strings and '{...}'
  let selfClosing = false;
  while (i < src.length) {
    const ch = src[i];
    if (ch === '"' || ch === "'") {
      const q = ch;
      i += 1;
      while (i < src.length && src[i] !== q) {
        i += src[i] === "\\" ? 2 : 1;
      }
      i += 1;
      continue;
    }
    if (ch === "{") {
      i = findMatchingBrace(src, i) + 1;
      continue;
    }
    if (src[i] === "/" && src[i + 1] === ">") {
      selfClosing = true;
      break;
    }
    if (ch === ">") {
      break;
    }
    i += 1;
  }

  const rawAttrs = src.slice(attrStart, i);
  const propsCode = parseAttributes(rawAttrs);
  const tagExpr = /^[A-Z]/.test(tagName) ? tagName : JSON.stringify(tagName);

  if (selfClosing) {
    return {
      code: `React.createElement(${tagExpr}, ${propsCode})`,
      end: i + 2,
    };
  }

  const { children, end } = parseJsxChildren(src, i + 1, tagName);
  return {
    code: `React.createElement(${tagExpr}, ${propsCode}${children.length ? `, ${children.join(", ")}` : ""})`,
    end,
  };
}

function parseJsxChildren(
  src: string,
  start: number,
  closingTag: string
): { children: string[]; end: number } {
  const closeToken = `</${closingTag}>`;
  const children: string[] = [];
  let i = start;
  let textBuf = "";

  const flushText = () => {
    const normalized = textBuf.replace(/\s+/g, " ");
    if (normalized.trim().length > 0) {
      children.push(JSON.stringify(normalized));
    }
    textBuf = "";
  };

  while (i < src.length) {
    if (src.startsWith(closeToken, i)) {
      flushText();
      return { children, end: i + closeToken.length };
    }
    if (src[i] === "{") {
      flushText();
      const endBrace = findMatchingBrace(src, i);
      const inner = src.slice(i + 1, endBrace).trim();
      if (inner.length > 0) {
        children.push(`(${transpileJsx(inner)})`);
      }
      i = endBrace + 1;
      continue;
    }
    if (src[i] === "<" && (src[i + 1] === ">" || /[A-Za-z]/.test(src[i + 1] ?? ""))) {
      flushText();
      const parsed = parseJsxElement(src, i);
      children.push(parsed.code);
      i = parsed.end;
      continue;
    }
    textBuf += src[i];
    i += 1;
  }

  throw new Error(`Unclosed JSX tag <${closingTag || "Fragment"}>.`);
}

export function transpileJsx(source: string): string {
  let out = "";
  let i = 0;

  while (i < source.length) {
    const ch = source[i];
    if (ch === '"' || ch === "'" || ch === "`") {
      const q = ch;
      const start = i;
      i += 1;
      while (i < source.length && source[i] !== q) {
        i += source[i] === "\\" ? 2 : 1;
      }
      i += 1;
      out += source.slice(start, i);
      continue;
    }
    // Line comment
    if (ch === "/" && source[i + 1] === "/") {
      const nl = source.indexOf("\n", i);
      if (nl === -1) {
        break;
      }
      out += source.slice(i, nl + 1);
      i = nl + 1;
      continue;
    }
    // JSX tag start after punctuation/keyword/whitespace (not a comparison operator like a < b)
    if (
      ch === "<" &&
      (source[i + 1] === ">" || /[A-Za-z]/.test(source[i + 1] ?? ""))
    ) {
      const prevNonSpace = out.trimEnd().slice(-1);
      const looksLikeJsxStart =
        prevNonSpace === "" ||
        "(=,:?[!&|;>{".includes(prevNonSpace) ||
        /\breturn$/.test(out.trimEnd());
      if (looksLikeJsxStart) {
        const parsed = parseJsxElement(source, i);
        out += parsed.code;
        i = parsed.end;
        continue;
      }
    }
    out += ch;
    i += 1;
  }

  return out;
}

export function compileReactArtifact(rawSource: string): React.ComponentType {
  // Strip ES module import lines (React hooks are injected directly)
  let cleaned = rawSource
    .replace(/^\s*import\s+[\s\S]*?from\s+["'][^"']+["'];?\s*$/gm, "")
    .trim();

  let exportedName: string | null = null;
  if (/export\s+default\s+function\s+([A-Za-z0-9_]+)/.test(cleaned)) {
    cleaned = cleaned.replace(
      /export\s+default\s+function\s+([A-Za-z0-9_]+)/,
      (_m, name: string) => {
        exportedName = name;
        return `function ${name}`;
      }
    );
  } else if (/export\s+default\s+function\s*\(/.test(cleaned)) {
    exportedName = "__VelqoraArtifactDefault";
    cleaned = cleaned.replace(
      /export\s+default\s+function\s*\(/,
      "function __VelqoraArtifactDefault("
    );
  } else if (/export\s+default\s+/.test(cleaned)) {
    exportedName = "__VelqoraArtifactDefault";
    cleaned = cleaned.replace(
      /export\s+default\s+/,
      "const __VelqoraArtifactDefault = "
    );
  } else if (cleaned.startsWith("<")) {
    exportedName = "__VelqoraArtifactDefault";
    cleaned = `const __VelqoraArtifactDefault = () => (${cleaned});`;
  } else {
    exportedName = "App";
  }

  const transpiled = transpileJsx(cleaned);
  const body = `
    "use strict";
    const { useState, useEffect, useMemo, useRef, useCallback, Fragment } = React;
    ${transpiled}
    return typeof ${exportedName} === "function" ? ${exportedName} : null;
  `;

  // Execute strictly inside the isolated Trust Zone 2 iframe (sandbox="allow-scripts", connect-src 'none')
  const factory = new Function("React", body) as (
    reactLib: typeof React
  ) => React.ComponentType | null;
  const Component = factory(React);
  if (!Component) {
    throw new Error(
      "React artifact must export a default component or define function App()."
    );
  }
  return Component;
}

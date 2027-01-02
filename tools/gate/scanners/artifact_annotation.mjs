// Scanner: artifact_annotation. In tracked HTML, an
// annotation-marked element carrying sentence-form prose
// is explanation rendered with the artifact; see
// tools/gate/scanners.md.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { formatResult, makeFinding, runScannerCli, withTempDir, writeFile } from "../common.mjs";
import { relPosix, walkTracked } from "../population.mjs";

const WORD_BAR = 10;
const CONFIG_REL = "tools/gate/scanner-config.json";
const TOKENS = new Set(["caption", "annotation", "explainer", "commentary", "note", "hint"]);
const OPEN_RE = /<([a-zA-Z][\w-]*)((?:\s[^>]*)?)>/g;

function attrTokens(attrs) {
  const out = new Set();
  const m = /(?:class|id)\s*=\s*"([^"]*)"|(?:class|id)\s*=\s*'([^']*)'/g;
  let g;
  while ((g = m.exec(attrs)) !== null) {
    const value = (g[1] ?? g[2] ?? "").toLowerCase();
    for (const part of value.split(/[^a-z0-9]+/)) {
      if (part) out.add(part);
    }
  }
  return out;
}

function isMarked(tag, attrs) {
  if (tag === "figcaption") return true;
  const tokens = attrTokens(attrs);
  return [...TOKENS].some((t) => tokens.has(t));
}

function wordCount(inner) {
  const text = inner
    .replace(/<[^>]*>/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return text === "" ? 0 : text.split(" ").length;
}

// The close is the first matching close tag after the
// open; a marked element nesting its own tag is outside
// the bound the contract states.
function markedElements(text) {
  const hits = [];
  OPEN_RE.lastIndex = 0;
  let m;
  while ((m = OPEN_RE.exec(text)) !== null) {
    const tag = m[1].toLowerCase();
    if (m[0].endsWith("/>") || !isMarked(tag, m[2] || "")) continue;
    const close = `</${tag}>`;
    const end = text.toLowerCase().indexOf(close, OPEN_RE.lastIndex);
    if (end === -1) continue;
    const inner = text.slice(OPEN_RE.lastIndex, end);
    const line = text.slice(0, m.index).split("\n").length;
    hits.push({ line, words: wordCount(inner) });
    OPEN_RE.lastIndex = end + close.length;
  }
  return hits;
}

// The configured bar from the tracked scanner-config
// file; an absent file, key, or invalid value reads
// as the default, never as off.
function wordBar(root) {
  try {
    const data = JSON.parse(fs.readFileSync(path.join(root, CONFIG_REL), "utf8"));
    const value = data?.artifact_annotation?.word_bar;
    if (Number.isInteger(value) && value > 0) return value;
  } catch {
    return WORD_BAR;
  }
  return WORD_BAR;
}

export function scan(root) {
  const bar = wordBar(root);
  const files = walkTracked(root, [".html"]);
  const findings = [];
  for (const p of files) {
    let text;
    try {
      text = fs.readFileSync(p, "utf8");
    } catch {
      continue;
    }
    for (const hit of markedElements(text)) {
      if (hit.words >= bar) {
        findings.push(
          makeFinding({
            rule: "artifact_annotation/caption-prose",
            path: relPosix(root, p),
            line: hit.line,
            detail:
              `annotation element carries sentence-form prose (${hit.words} words); ` +
              "explanation lives in the decisions record, not the artifact",
          }),
        );
      }
    }
  }
  return formatResult({
    name: "artifact_annotation",
    population: { files: files.length, bar },
    findings,
  });
}

function selfTest() {
  let ok = true;
  const expect = (cond, label) => {
    if (!cond) {
      console.error(`  [self-test] FAIL: ${label}`);
      ok = false;
    }
  };
  const prose = "This caption explains why the design above was picked for the owner review round.";
  withTempDir("artifact-annotation-", (dir) => {
    writeFile(dir, "a.html", `<figure><figcaption>Original</figcaption></figure>\n`);
    expect(scan(dir).verdict === "PASS", "a label caption passes");
  });
  withTempDir("artifact-annotation-", (dir) => {
    writeFile(dir, "a.html", `<figure><figcaption>${prose}</figcaption></figure>\n`);
    const res = scan(dir);
    expect(res.errors === 1 && res.findings[0].line === 1, "explanatory figcaption convicts");
  });
  withTempDir("artifact-annotation-", (dir) => {
    writeFile(dir, "a.html", `<div class="figure-caption">${prose}</div>\n`);
    expect(scan(dir).errors === 1, "a class-marked caption convicts");
  });
  withTempDir("artifact-annotation-", (dir) => {
    writeFile(dir, "a.html", `<div class="body-text">${prose}</div>\n`);
    expect(scan(dir).verdict === "PASS", "unmarked prose is not this leg's class");
  });
  withTempDir("artifact-annotation-", (dir) => {
    writeFile(dir, "a.html", `<p class="annotation">Short note.</p>\n`);
    expect(scan(dir).verdict === "PASS", "a short annotation passes");
  });
  withTempDir("artifact-annotation-", (dir) => {
    writeFile(dir, "a.html", `<aside class="note">${prose}</aside>\n`);
    expect(scan(dir).errors === 1, "a note-class element convicts");
  });
  const mid =
    "One two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen.";
  withTempDir("artifact-annotation-", (dir) => {
    writeFile(
      dir,
      "tools/gate/scanner-config.json",
      JSON.stringify({ artifact_annotation: { word_bar: 20 } }),
    );
    writeFile(dir, "a.html", `<figcaption>${mid}</figcaption>\n`);
    expect(scan(dir).verdict === "PASS", "a configured bar of 20 passes a 15-word caption");
  });
  withTempDir("artifact-annotation-", (dir) => {
    writeFile(
      dir,
      "tools/gate/scanner-config.json",
      JSON.stringify({ artifact_annotation: { word_bar: 0 } }),
    );
    writeFile(dir, "a.html", `<figcaption>${mid}</figcaption>\n`);
    expect(scan(dir).errors === 1, "an invalid configured value reads as the default");
  });
  return ok;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  runScannerCli({ name: "artifact_annotation" }, scan, selfTest);
}

import { readdir, readFile } from "node:fs/promises";
import { extname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontendRoot = resolve(fileURLToPath(new URL("..", import.meta.url)));
const sourceRoot = join(frontendRoot, "src");
const stylesRoot = join(sourceRoot, "shared", "styles");
const tokenFile = join(stylesRoot, "tokens.css");

const cssFiles = await filesUnder(sourceRoot, ".css");
const sources = new Map(
  await Promise.all(cssFiles.map(async (file) => [file, await readFile(file, "utf8")]))
);

const declaredVariables = new Set();
for (const source of sources.values()) {
  for (const match of source.matchAll(/(--[a-z0-9-]+)\s*:/gi)) {
    declaredVariables.add(match[1]);
  }
}

const failures = [];
for (const [file, source] of sources) {
  const displayPath = relative(frontendRoot, file);

  for (const match of source.matchAll(/var\(\s*(--[a-z0-9-]+)/gi)) {
    if (!declaredVariables.has(match[1])) {
      failures.push(`${displayPath}:${lineAt(source, match.index)} uses undefined ${match[1]}`);
    }
  }

  checkPattern(
    source,
    /var\(\s*--[a-z0-9-]+\s*,/gi,
    displayPath,
    "uses a custom-property fallback instead of the declared token contract",
    failures
  );

  if (file !== tokenFile) {
    checkPattern(
      source,
      /#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/gi,
      displayPath,
      "contains a color literal outside tokens.css",
      failures
    );
  }

  checkPattern(
    source,
    /transition\s*:\s*all\b/gi,
    displayPath,
    "uses transition: all",
    failures
  );

  if (file !== tokenFile) {
    checkPattern(
      source,
      /font-weight\s*:\s*[0-9]+\s*;/gi,
      displayPath,
      "uses a numeric font weight instead of a shared token",
      failures
    );
  }
}

if (failures.length > 0) {
  console.error("Style contract violations:");
  for (const failure of failures) console.error(`- ${failure}`);
  process.exitCode = 1;
} else {
  console.log(`Style contract passed for ${cssFiles.length} CSS files.`);
}

async function filesUnder(directory, extension) {
  const entries = await readdir(directory, { withFileTypes: true });
  const nested = await Promise.all(entries.map(async (entry) => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return filesUnder(path, extension);
    return extname(entry.name) === extension ? [path] : [];
  }));
  return nested.flat().sort();
}

function checkPattern(source, pattern, displayPath, message, output) {
  for (const match of source.matchAll(pattern)) {
    output.push(`${displayPath}:${lineAt(source, match.index)} ${message}`);
  }
}

function lineAt(source, index = 0) {
  return source.slice(0, index).split("\n").length;
}

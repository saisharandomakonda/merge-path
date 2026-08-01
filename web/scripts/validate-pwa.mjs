import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const manifest = JSON.parse(await readFile(path.join(root, "public", "manifest.webmanifest"), "utf8"));

assert.equal(manifest.name, "Mergepath Pulse");
assert.equal(manifest.short_name, "Pulse");
assert.equal(manifest.id, "/pulse");
assert.equal(manifest.start_url, "/pulse");
assert.equal(manifest.scope, "/");
assert.equal(manifest.display, "standalone");
assert.match(manifest.theme_color, /^#[0-9a-f]{6}$/i);
assert.match(manifest.background_color, /^#[0-9a-f]{6}$/i);

const requiredIcons = new Map([
  ["/icons/icon-192.png", [192, 192, "any"]],
  ["/icons/icon-512.png", [512, 512, "any"]],
  ["/icons/maskable-192.png", [192, 192, "maskable"]],
  ["/icons/maskable-512.png", [512, 512, "maskable"]],
]);

for (const icon of manifest.icons) {
  const expected = requiredIcons.get(icon.src);
  if (!expected) continue;
  const [width, height, purpose] = expected;
  assert.equal(icon.type, "image/png", `${icon.src} must declare image/png`);
  assert.equal(icon.purpose, purpose, `${icon.src} has the wrong purpose`);
  assert.equal(icon.sizes, `${width}x${height}`, `${icon.src} has the wrong declared size`);
  const dimensions = await pngDimensions(path.join(root, "public", icon.src.replace(/^\//, "")));
  assert.deepEqual(dimensions, { width, height }, `${icon.src} has the wrong PNG dimensions`);
  requiredIcons.delete(icon.src);
}
assert.equal(requiredIcons.size, 0, `Missing manifest icons: ${[...requiredIcons.keys()].join(", ")}`);

assert.deepEqual(
  await pngDimensions(path.join(root, "public", "icons", "apple-touch-icon.png")),
  { width: 180, height: 180 },
  "Apple touch icon must be 180x180",
);

const serviceWorker = await readFile(path.join(root, "public", "sw.js"), "utf8");
assert.match(serviceWorker, /request\.mode === "navigate"/, "Navigations must use an explicit strategy");
assert.match(serviceWorker, /url\.pathname\.startsWith\("\/api\/"\)/, "API requests must be bypassed");
assert.match(serviceWorker, /url\.pathname\.startsWith\("\/_next\/static\/"\)/, "Hashed static assets must be cacheable");
assert.match(serviceWorker, /fetch\(request, \{ cache: "no-store" \}\)/, "Static assets must refresh from the network before cache fallback");
assert.doesNotMatch(serviceWorker, /cache\.put\(request,[\s\S]{0,180}request\.mode === "navigate"/, "Navigation HTML must not be cached");

const layout = await readFile(path.join(root, "app", "layout.tsx"), "utf8");
assert.match(layout, /appleWebApp:\s*{/, "Apple web app metadata is missing");
assert.match(layout, /viewportFit:\s*"cover"/, "Safe-area viewport configuration is missing");
assert.match(layout, /apple-touch-icon\.png/, "Apple touch icon metadata is missing");

console.log("PWA validation passed: manifest, iOS metadata, icons, and cache boundaries are valid.");

async function pngDimensions(file) {
  const data = await readFile(file);
  assert.deepEqual([...data.subarray(0, 8)], [137, 80, 78, 71, 13, 10, 26, 10], `${file} is not a PNG`);
  return { width: data.readUInt32BE(16), height: data.readUInt32BE(20) };
}

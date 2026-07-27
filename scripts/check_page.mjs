// Browser check for docs/index.html.
//
// Launches its own Chromium rather than using the shared Playwright instance,
// because a concurrent agent navigating that instance would leave this script
// measuring a different project's page. Every evaluation still re-asserts
// document.title first, so a stolen tab is caught rather than silently
// measured.
//
// The server binds to port 0 so it cannot land on a port something else already
// holds, and the checks assert on served content rather than on a status code.
//
//   node scripts/check_page.mjs /path/to/playwright-core

import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const DOCS = path.join(ROOT, "docs");
const TITLE = "Invented versus misattributed citations";

const pwPath = process.argv[2];
if (!pwPath) {
  console.error("usage: node scripts/check_page.mjs <path-to-playwright-core>");
  process.exit(2);
}
// Node cannot ES-import a bare directory, so point at the package entry point.
const entry = pwPath.endsWith(".mjs") || pwPath.endsWith(".js")
  ? pwPath : path.join(pwPath, "index.mjs");
const { chromium } = await import(pathToFileURL(entry).href);

let failures = 0;
const ok = (m) => console.log(`  ok    ${m}`);
const bad = (m) => { console.log(`  FAIL  ${m}`); failures++; };

// -- static file server on a port the OS picks -------------------------------
const server = createServer(async (req, res) => {
  const rel = (req.url || "/").split("?")[0];
  const file = path.join(DOCS, rel === "/" ? "index.html" : rel);
  if (!file.startsWith(DOCS)) { res.writeHead(403).end(); return; }
  try {
    const body = await readFile(file);
    res.writeHead(200, { "content-type": file.endsWith(".html") ? "text/html" : "text/plain" });
    res.end(body);
  } catch {
    res.writeHead(404).end("not found");
  }
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const port = server.address().port;
const url = `http://127.0.0.1:${port}/`;
console.log(`  serving docs/ at ${url}`);

// The served bytes must be our page, not something else answering on this port.
const served = await (await fetch(url)).text();
if (served.includes(`<title>${TITLE}</title>`)) {
  ok("the port serves this project's page, checked by content not by status");
} else {
  bad("the port is serving something else");
}

const browser = await chromium.launch();

async function withPage(width, height, fn) {
  const page = await browser.newPage({ viewport: { width, height } });
  await page.goto(url, { waitUntil: "load" });
  const title = await page.title();
  if (title !== TITLE) throw new Error(`wrong page loaded: ${title}`);
  try {
    return await fn(page);
  } finally {
    await page.close();
  }
}

// -- narrow viewport ---------------------------------------------------------
await withPage(390, 780, async (page) => {
  const m = await page.evaluate((expected) => {
    if (document.title !== expected) return { wrongPage: document.title };
    const de = document.documentElement;
    // Content wider than the viewport is fine as long as it lives inside its
    // own horizontal scroller. What must never happen is the page body itself
    // scrolling sideways, so only unscrolled overflow counts as a failure.
    const inScroller = (el) => {
      for (let n = el.parentElement; n; n = n.parentElement) {
        const ov = getComputedStyle(n).overflowX;
        if (ov === "auto" || ov === "scroll" || ov === "hidden") return true;
      }
      return false;
    };
    const wide = [...document.querySelectorAll("body *")]
      .filter((el) => el.getBoundingClientRect().right > de.clientWidth + 1)
      .filter((el) => !inScroller(el))
      .map((el) => `${el.tagName.toLowerCase()}.${el.className || ""}`);
    const tables = [...document.querySelectorAll("table")].map((t) => {
      const holder = t.closest(".scroller");
      const style = holder ? getComputedStyle(holder) : null;
      return {
        scrolls: !!holder && style.overflowX === "auto",
        overflows: !!holder && t.scrollWidth > holder.clientWidth,
      };
    });
    return {
      scrollW: de.scrollWidth, clientW: de.clientWidth,
      wide, tables,
      text: document.body.innerText,
    };
  }, TITLE);
  if (m.wrongPage) throw new Error(`page changed under us: ${m.wrongPage}`);

  if (m.scrollW <= m.clientW + 1) ok(`no horizontal body scroll at 390px (${m.scrollW} <= ${m.clientW})`);
  else bad(`body scrolls sideways at 390px: scrollWidth ${m.scrollW} > clientWidth ${m.clientW}`);

  if (m.wide.length === 0) ok("no element overflows the viewport at 390px");
  else bad(`elements past the right edge at 390px: ${m.wide.slice(0, 5).join(", ")}`);

  const bad_tables = m.tables.filter((t) => !t.scrolls);
  if (m.tables.length && bad_tables.length === 0) {
    const overflowing = m.tables.filter((t) => t.overflows).length;
    ok(`all ${m.tables.length} tables sit in an overflow-x container (${overflowing} actually scroll at 390px)`);
  } else {
    bad(`${bad_tables.length} of ${m.tables.length} tables are not in a scroll container`);
  }

  // Content assertions: the page must actually say the things it claims.
  const needles = ["Invented", "Misattributed", "Wilson", "Unresolved", "DataCite"];
  const missing = needles.filter((n) => !m.text.includes(n));
  if (missing.length === 0) ok("page content includes both failure modes and the method");
  else bad(`page is missing: ${missing.join(", ")}`);
});

// -- the measured numbers must match the results file ------------------------
const results = JSON.parse(await readFile(path.join(ROOT, "results", "gemini-3.1-flash-lite.json"), "utf8"));
const fmt = (x) => `${(100 * x).toFixed(1)}%`;
await withPage(1200, 900, async (page) => {
  const text = await page.evaluate((expected) => {
    if (document.title !== expected) return null;
    return document.body.innerText;
  }, TITLE);
  if (text === null) throw new Error("page identity check failed before reading text");
  const wants = [
    fmt(results.rates.INVENTED.rate),
    fmt(results.rates.MISATTRIBUTED.rate),
    `${results.rates.INVENTED.k}`,
    `${results.n_judged}`,
  ];
  const missing = wants.filter((w) => !text.includes(w));
  if (missing.length === 0) ok(`rendered numbers match results json (${wants.slice(0, 2).join(", ")})`);
  else bad(`rendered page is missing values from results json: ${missing.join(", ")}`);
});

// -- theme in both directions ------------------------------------------------
for (const scheme of ["light", "dark"]) {
  const page = await browser.newPage({ viewport: { width: 1000, height: 800 }, colorScheme: scheme });
  await page.goto(url, { waitUntil: "load" });
  if ((await page.title()) !== TITLE) throw new Error("wrong page during theme check");
  const read = () => page.evaluate((expected) => {
    if (document.title !== expected) return null;
    const s = getComputedStyle(document.body);
    return { bg: s.backgroundColor, fg: s.color, attr: document.documentElement.getAttribute("data-theme") };
  }, TITLE);

  const auto = await read();
  await page.click("#t");
  const flipped = await read();
  await page.click("#t");
  const back = await read();
  if (!auto || !flipped || !back) throw new Error("page identity check failed during theme test");

  if (auto.bg !== flipped.bg) {
    ok(`prefers-color-scheme: ${scheme} -> toggle changes background ${auto.bg} to ${flipped.bg}`);
  } else {
    bad(`prefers-color-scheme: ${scheme} -> the toggle did nothing (${auto.bg})`);
  }
  if (back.bg === auto.bg) ok(`prefers-color-scheme: ${scheme} -> toggling back restores ${back.bg}`);
  else bad(`prefers-color-scheme: ${scheme} -> toggling back gave ${back.bg}, wanted ${auto.bg}`);
  if (flipped.attr === (scheme === "dark" ? "light" : "dark")) {
    ok(`prefers-color-scheme: ${scheme} -> data-theme overrides in the opposite direction`);
  } else {
    bad(`prefers-color-scheme: ${scheme} -> data-theme is ${flipped.attr}`);
  }
  await page.close();
}

// -- no remote assets --------------------------------------------------------
{
  const page = await browser.newPage();
  const external = [];
  page.on("request", (r) => {
    if (!r.url().startsWith(url) && !r.url().startsWith("data:")) external.push(r.url());
  });
  await page.goto(url, { waitUntil: "networkidle" });
  if ((await page.title()) !== TITLE) throw new Error("wrong page during asset check");
  if (external.length === 0) ok("no requests to any remote host");
  else bad(`page fetched remote assets: ${external.join(", ")}`);
  await page.close();
}

// -- console errors ----------------------------------------------------------
{
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await page.goto(url, { waitUntil: "load" });
  await page.click("#t");
  if ((await page.title()) !== TITLE) throw new Error("wrong page during console check");
  if (errors.length === 0) ok("no console errors, including after the theme toggle");
  else bad(`console errors: ${errors.join(" | ")}`);
  await page.close();
}

await browser.close();
server.close();
console.log(failures === 0 ? "BROWSER PASS" : `BROWSER FAIL (${failures})`);
process.exit(failures === 0 ? 0 : 1);

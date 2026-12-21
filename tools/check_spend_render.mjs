// Открывает вкладку «Расход» в headless Chrome и выводит текст, который
// реально отрисовался: заголовки, строки таблиц, сводку. Так проверяется,
// что вкладка работает, а не только отдаёт 200.
import { spawn } from "node:child_process";

const chromePath = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const port = 9333 + Math.floor(Math.random() * 200);
const chrome = spawn(chromePath, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars", `--remote-debugging-port=${port}`,
  `--user-data-dir=${process.env.TEMP || "C:/Windows/Temp"}/llmbench-cdp-${port}`, "about:blank",
], { stdio: "ignore" });

const pause = ms => new Promise(r => setTimeout(r, ms));
let socketUrl;
for (let i = 0; i < 40; i++) {
  try {
    const pages = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
    socketUrl = pages.find(p => p.type === "page")?.webSocketDebuggerUrl;
    if (socketUrl) break;
  } catch {}
  await pause(100);
}
if (!socketUrl) { chrome.kill(); throw new Error("Chrome DevTools недоступен"); }

const ws = new WebSocket(socketUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
let nextId = 0; const pending = new Map();
ws.onmessage = e => {
  const m = JSON.parse(e.data);
  if (!m.id || !pending.has(m.id)) return;
  const { resolve, reject } = pending.get(m.id); pending.delete(m.id);
  m.error ? reject(new Error(m.error.message)) : resolve(m.result);
};
const cdp = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++nextId; pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, method, params }));
});

try {
  await cdp("Page.enable");
  await cdp("Emulation.setDeviceMetricsOverride", { width: 1460, height: 1200, deviceScaleFactor: 1, mobile: false });
  await cdp("Page.navigate", { url: "http://127.0.0.1:8787/" });
  await pause(2500);
  await cdp("Runtime.evaluate", { expression: `document.querySelector('[data-tab="spend"]').click()` });
  await pause(15000);

  const out = await cdp("Runtime.evaluate", {
    expression: `JSON.stringify({
      visible: !document.querySelector('#tab-spend').classList.contains('hide'),
      stats: document.querySelector('#spendStats').innerText.replace(/\\n+/g,' | '),
      meta: document.querySelector('#spendMeta').innerText,
      panels: [...document.querySelectorAll('#tab-spend h2')].map(h=>h.innerText.replace(/\\n/g,' ')),
      providers: [...document.querySelectorAll('#spendProviders tr')].slice(0,6).map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      models: [...document.querySelectorAll('#spendModels tr')].slice(0,5).map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      months: [...document.querySelectorAll('#spendMonths tr')].map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      codex: [...document.querySelectorAll('#spendCodex tr')].map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      bench: [...document.querySelectorAll('#spendBench tr')].slice(0,4).map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      sources: [...document.querySelectorAll('#spendSources tr')].map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      errors: window.__errs || []
    })`,
    returnByValue: true,
  });
  const data = JSON.parse(out.result.value);
  console.log("вкладка видима:", data.visible);
  console.log("сводка:", data.stats);
  console.log("мета:", data.meta);
  console.log("\nпанели:", data.panels.join(" / "));
  console.log("\nПРОВАЙДЕРЫ:"); data.providers.forEach(r => console.log("  " + r));
  console.log("\nМОДЕЛИ:"); data.models.forEach(r => console.log("  " + r));
  console.log("\nМЕСЯЦЫ:"); data.months.forEach(r => console.log("  " + r));
  console.log("\nCODEX:"); data.codex.forEach(r => console.log("  " + r));
  console.log("\nBENCH:"); data.bench.forEach(r => console.log("  " + r));
  console.log("\nИСТОЧНИКИ:"); data.sources.forEach(r => console.log("  " + r));
} finally {
  ws.close(); chrome.kill();
}

// Проверяет автономную страницу spend.html, открытую по file:// (без сервера).
// Печатает реально отрисованный текст и ищет ошибки в консоли.
import { spawn } from "node:child_process";
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";

const file = resolve(process.argv[2] || "spend.html");
const chromePath = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const port = 9333 + Math.floor(Math.random() * 200);
const chrome = spawn(chromePath, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars", "--allow-file-access-from-files",
  `--remote-debugging-port=${port}`,
  `--user-data-dir=${process.env.TEMP || "C:/Windows/Temp"}/llmbench-file-${port}`, "about:blank",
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
const consoleErrors = [];
ws.onmessage = e => {
  const m = JSON.parse(e.data);
  if (m.method === "Runtime.exceptionThrown") {
    consoleErrors.push(m.params.exceptionDetails?.exception?.description || m.params.exceptionDetails?.text);
  }
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") {
    consoleErrors.push(m.params.args.map(a => a.value || a.description).join(" "));
  }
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
  await cdp("Runtime.enable");
  await cdp("Emulation.setDeviceMetricsOverride", { width: 1460, height: 1200, deviceScaleFactor: 1, mobile: false });
  await cdp("Page.navigate", { url: pathToFileURL(file).href });
  await pause(2500);

  const out = await cdp("Runtime.evaluate", {
    expression: `JSON.stringify({
      title: document.title,
      stats: document.querySelector('#stats').innerText.replace(/\\n+/g,' | '),
      meta: document.querySelector('#meta').innerText.replace(/\\n+/g,' | '),
      providers: [...document.querySelectorAll('#providers tr')].slice(0,6).map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      models: [...document.querySelectorAll('#models tr')].slice(0,4).map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      months: [...document.querySelectorAll('#months tr')].map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      codex: [...document.querySelectorAll('#codex tr')].map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      bench: [...document.querySelectorAll('#bench tr')].slice(0,3).map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      insights: [...document.querySelectorAll('.insight')].map(d=>d.innerText.trim()),
      sources: [...document.querySelectorAll('#sources tr')].map(r=>[...r.children].map(c=>c.innerText.trim()).join(' | ')),
      overflow: document.documentElement.scrollWidth > innerWidth,
      scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight]
    })`,
    returnByValue: true,
  });
  const d = JSON.parse(out.result.value);
  console.log("ЗАГОЛОВОК:", d.title);
  console.log("СВОДКА:  ", d.stats);
  console.log("МЕТА:    ", d.meta);
  console.log("\nПРОВАЙДЕРЫ:"); d.providers.forEach(r => console.log("  " + r));
  console.log("\nМОДЕЛИ:"); d.models.forEach(r => console.log("  " + r));
  console.log("\nМЕСЯЦЫ:"); d.months.forEach(r => console.log("  " + r));
  console.log("\nCODEX:"); d.codex.forEach(r => console.log("  " + r));
  console.log("\nBENCH:"); d.bench.forEach(r => console.log("  " + r));
  console.log("\nВЫВОДЫ:"); d.insights.forEach(r => console.log("  • " + r));
  console.log("\nИСТОЧНИКИ:"); d.sources.forEach(r => console.log("  " + r));
  console.log("\nгоризонтальный overflow:", d.overflow, "| размер:", d.scroll.join("x"));
  console.log("ошибки в консоли:", consoleErrors.length ? consoleErrors : "нет");
  if (consoleErrors.length) process.exitCode = 1;
} finally {
  ws.close(); chrome.kill();
}

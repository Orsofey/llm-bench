// Проверяет автономную страницу на узких экранах: реальный viewport + overflow.
import { spawn } from "node:child_process";
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";

const file = resolve(process.argv[2] || "spend.html");
const sizes = [[390, 844], [768, 1024], [1280, 900]];

const chromePath = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const port = 9333 + Math.floor(Math.random() * 200);
const chrome = spawn(chromePath, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars", "--allow-file-access-from-files",
  `--remote-debugging-port=${port}`,
  `--user-data-dir=${process.env.TEMP || "C:/Windows/Temp"}/llmbench-resp-${port}`, "about:blank",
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

let bad = 0;
try {
  await cdp("Page.enable");
  await cdp("Page.navigate", { url: pathToFileURL(file).href });
  await pause(2000);

  for (const [w, h] of sizes) {
    await cdp("Emulation.setDeviceMetricsOverride", {
      width: w, height: h, deviceScaleFactor: 1, mobile: w < 700,
      screenWidth: w, screenHeight: h,
    });
    await pause(700);
    const out = await cdp("Runtime.evaluate", {
      expression: `JSON.stringify({
        vw: innerWidth, vh: innerHeight,
        sw: document.documentElement.scrollWidth,
        overflow: document.documentElement.scrollWidth > innerWidth + 1,
        wide: [...document.querySelectorAll('body *')]
          .filter(e => e.getBoundingClientRect().right > innerWidth + 1)
          .slice(0, 6).map(e => e.tagName + '.' + (e.className || '').toString().slice(0, 24)),
        statsCols: getComputedStyle(document.querySelector('.stats')).flexDirection,
        gridCols: getComputedStyle(document.querySelector('.grid2')).gridTemplateColumns.split(' ').length
      })`,
      returnByValue: true,
    });
    const d = JSON.parse(out.result.value);
    const ok = !d.overflow && d.vw === w;
    if (!ok) bad++;
    console.log(`${ok ? "OK  " : "FAIL"} ${w}x${h} → viewport=${d.vw}x${d.vh}, scrollW=${d.sw}, overflow=${d.overflow}, grid=${d.gridCols} кол., wide=${JSON.stringify(d.wide)}`);
  }
} finally {
  ws.close(); chrome.kill();
}
console.log(bad ? `\nFAILED: ${bad}` : "\nALL SIZES OK");
process.exit(bad ? 1 : 0);

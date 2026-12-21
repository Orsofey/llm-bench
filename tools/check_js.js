// Извлекает inline-скрипт из index.html и проверяет синтаксис через new Function.
const fs = require("fs");
const html = fs.readFileSync(process.argv[2], "utf8");

const scripts = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/gi)]
  .map(m => m[1]);

let bad = 0;
scripts.forEach((code, i) => {
  if (!code.trim()) return;
  try {
    new Function(code);
    console.log(`script #${i}: OK (${code.length} chars)`);
  } catch (e) {
    bad++;
    console.log(`script #${i}: SYNTAX ERROR -> ${e.message}`);
    const m = /(\d+)/.exec(e.stack || "");
    if (m) {
      const lines = code.split("\n");
      const ln = parseInt(m[1], 10);
      for (let l = Math.max(0, ln - 3); l < Math.min(lines.length, ln + 3); l++)
        console.log(`   ${l + 1}: ${lines[l]}`);
    }
  }
});
console.log(bad ? `FAILED: ${bad} script(s)` : "ALL SCRIPTS PARSE OK");
process.exit(bad ? 1 : 0);

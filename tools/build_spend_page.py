#!/usr/bin/env python3
"""Собирает автономную HTML-страницу «Расход токенов».

Страница открывается двойным кликом в браузере — сервер и команды не нужны.
Данные встраиваются в файл на момент сборки; чтобы обновить, запусти скрипт
заново (или открой приложение LLM Bench — вкладка «Расход» обновляется сама).

  python tools\\build_spend_page.py
"""
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

import spend

OUT = ROOT / "spend.html"


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def n(v):
    return f"{int(v or 0):,}".replace(",", " ")


def usd(v):
    return f"${float(v or 0):,.2f}"


def usd_short(v):
    x = float(v or 0)
    if x >= 1000:
        return f"${x / 1000:,.1f}k".replace(",", " ")
    if x >= 1:
        return f"${x:,.2f}"
    if x > 0:
        return f"${x:,.3f}"
    return "—"


def rows(obj):
    return [{"key": k, **v} for k, v in (obj or {}).items()]


def build_payload():
    data = spend.report(ROOT / "results")
    oc = data["totals"]["opencode"]
    cx = data["totals"]["codex"]
    ag = data["totals"]["antigravity"]
    bn = data["totals"]["bench"]

    top_prov = next(iter(data["opencode"]["by_provider"].items()), None)
    top_model = next(iter(data["opencode"]["by_model"].items()), None)

    insights = []
    if top_model and top_prov and oc["cost"] > 0:
        share = top_model[1]["cost"] / oc["cost"] * 100
        insights.append(
            f"Основной потребитель — <b>{esc(top_model[0])}</b> через провайдера "
            f"<b>{esc(top_prov[0])}</b>: {n(top_model[1]['requests'])} запросов, "
            f"{n(top_model[1]['input'])} input-токенов, {usd(top_model[1]['cost'])} "
            f"из {usd(oc['cost'])} общей оценки ({share:.0f}%).")
    months = data["opencode"]["by_month"]
    if len(months) >= 2:
        m = list(months.items())
        best = max(m, key=lambda kv: kv[1]["cost"])
        worst = min(m, key=lambda kv: kv[1]["cost"])
        insights.append(
            f"Самый дорогой месяц — <b>{esc(best[0])}</b> ({usd(best[1]['cost'])}, "
            f"{n(best[1]['requests'])} запросов); самый дешёвый — <b>{esc(worst[0])}</b> "
            f"({usd(worst[1]['cost'])}).")
    days = data["opencode"]["by_day"]
    if days:
        d, v = next(iter(days.items()))
        insights.append(f"Самый дорогой день — <b>{esc(d)}</b>: {n(v['requests'])} запросов, {usd(v['cost'])}.")
    if oc["cache_read"] > 0 and oc["input"] > 0:
        insights.append(
            f"Кэш работает: {n(oc['cache_read'])} токенов прочитано из кэша против "
            f"{n(oc['input'])} input — чтение из кэша заметно дешевле прямого ввода.")
    if cx["input"] > 0:
        insights.append(
            f"Codex съел {n(cx['input'])} input-токенов ({n(cx['cache_read'])} из кэша), "
            f"но это подписка ChatGPT Plus — API-кредиты за это не списываются.")
    if ag["input"] > 0:
        insights.append(
            f"Antigravity: {n(ag['requests'])} ответов, {n(ag['input'])} input-токенов "
            f"и {n(ag['output'])} output. Это локальная статистика подписки, а не API-списание.")

    return {
        "generated": data["generated"],
        "platform": data["platform"],
        "sources": data["sources"],
        "totals": data["totals"],
        "opencode": data["opencode"],
        "codex": data["codex"],
        "antigravity": data["antigravity"],
        "bench": data["bench"],
        "insights": insights,
    }


TEMPLATE = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Расход LLM-токенов — Orsofey</title>
<style>
:root{
  --bg:#07070d;--bg2:#0c0c16;--panel:rgba(19,19,32,.72);--panel2:rgba(29,28,48,.82);
  --line:rgba(184,171,255,.12);--line2:rgba(173,157,255,.28);
  --tx:#f5f3ff;--tx2:#aaa6bd;--tx3:#716d84;
  --ac:#9b87f5;--ac2:#56e0d2;--violet:#7257e8;--ok:#54dfb0;--mid:#f6c86f;--bad:#ff718d;
  --font:Inter,"Segoe UI Variable","Segoe UI",Roboto,system-ui,sans-serif;
  --mono:"Cascadia Code","SFMono-Regular",Consolas,monospace;
}
*{box-sizing:border-box}
html{background:var(--bg);color-scheme:dark;scroll-behavior:smooth}
body{margin:0;font-family:var(--font);font-size:14px;letter-spacing:-.006em;color:var(--tx);
  background-image:radial-gradient(1100px 700px at 7% -18%,rgba(114,87,232,.15),transparent 66%),
  radial-gradient(900px 600px at 96% 4%,rgba(86,224,210,.065),transparent 64%);min-height:100vh}
body::before{content:"";position:fixed;inset:0;pointer-events:none;opacity:.26;z-index:-1;
  background-image:linear-gradient(rgba(255,255,255,.018) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.018) 1px,transparent 1px);
  background-size:56px 56px;mask-image:linear-gradient(to bottom,#000,transparent 85%)}
::selection{background:rgba(155,135,245,.36);color:#fff}
::-webkit-scrollbar{width:8px;height:8px}::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:#2c293d;border-radius:20px;border:2px solid transparent;background-clip:padding-box}
.wrap{max-width:1460px;margin:0 auto;padding:26px 30px 50px}
header{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:22px}
.brand-mark{width:44px;height:44px;display:grid;place-items:center;border-radius:14px;flex:none;
  background:linear-gradient(145deg,rgba(155,135,245,.18),rgba(86,224,210,.07));border:1px solid rgba(174,157,255,.26);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.08),0 10px 40px rgba(89,60,196,.18)}
.brand-mark svg{width:31px;height:31px}
.brand-copy{display:flex;flex-direction:column;line-height:1.05}
.brand-name{font-size:20px;font-weight:730;letter-spacing:-.045em;color:#f8f6ff}
.brand-sub{font-size:9px;letter-spacing:.16em;color:#716d84;text-transform:uppercase;margin-top:4px}
.hero{position:relative;overflow:hidden;padding:30px 31px;border-radius:22px;margin-bottom:16px;
  background:linear-gradient(120deg,rgba(40,31,71,.6),rgba(16,19,31,.74) 60%,rgba(16,38,42,.34));
  border:1px solid var(--line)}
.hero::after{content:"";position:absolute;width:300px;height:300px;right:-50px;top:-140px;border-radius:50%;
  border:1px solid rgba(155,135,245,.12);box-shadow:0 0 0 48px rgba(155,135,245,.025),0 0 0 96px rgba(86,224,210,.018)}
.eyebrow{font-size:9px;letter-spacing:.18em;color:#a99bd0;margin-bottom:10px}
.hero h1{position:relative;z-index:1;margin:0 0 9px;font-size:32px;line-height:1.13;letter-spacing:-.045em;font-weight:680}
.hero h1 em{font-style:normal;background:linear-gradient(100deg,#b5a3ff,#61e0d2);-webkit-background-clip:text;background-clip:text;color:transparent}
.hero p{position:relative;z-index:1;margin:0;color:#9690a6;font-size:12px;line-height:1.6}
.stats{position:relative;z-index:1;display:flex;gap:24px;flex-wrap:wrap;margin-top:19px}
.stats div{display:flex;align-items:baseline;gap:7px}
.stats b{font-size:22px;font-weight:650;letter-spacing:-.04em;color:#ded5f5}
.stats span{font-size:9px;text-transform:uppercase;letter-spacing:.1em;color:#777083}
.meta{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:16px;padding-top:15px;
  border-top:1px solid rgba(173,153,255,.08);font-size:11px;color:#7d748c}
.meta b{color:#b3a6c9;font-weight:560}
.panel{border:1px solid var(--line);border-radius:20px;background:var(--panel);backdrop-filter:blur(14px);
  padding:22px 23px;margin-bottom:16px;animation:rise .4s ease-out;min-width:0;overflow:hidden}
@keyframes rise{from{opacity:0;transform:translateY(9px)}to{opacity:1;transform:none}}
.panel h2{margin:0 0 15px;font-size:14px;font-weight:620;letter-spacing:-.02em;color:#ded6eb;
  display:flex;align-items:baseline;gap:9px;flex-wrap:wrap}
.panel h2 .hint{font-size:10px;color:#716d84;font-weight:400;letter-spacing:0}
.grid2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.scroll{overflow:auto;max-height:70vh;border-radius:13px;border:1px solid rgba(173,153,255,.07);
  max-width:100%;-webkit-overflow-scrolling:touch}
table{width:100%;border-collapse:collapse;font-size:12px;min-width:640px}
th{position:sticky;top:0;z-index:2;background:#171522;padding:11px 12px;text-align:left;
  font-size:9px;letter-spacing:.07em;text-transform:uppercase;color:#8c849a;white-space:nowrap;font-weight:600}
th.num,td.num{text-align:right;font-variant-numeric:tabular-nums}
td{padding:11px 12px;border-bottom:1px solid rgba(173,153,255,.07);color:#c2b9d6;white-space:nowrap}
tbody tr{transition:background .2s}
tbody tr:hover{background:rgba(155,135,245,.03)}
tbody tr:last-child td{border-bottom:0}
td.name{font-family:var(--mono);font-size:11px;color:#cfc3e8}
td.name .sub{display:block;font-family:var(--font);margin-top:3px;color:#736a81;font-size:9px}
.total-row td{background:rgba(155,135,245,.05);font-weight:600;color:#e4dbf5;border-top:1px solid rgba(173,153,255,.12)}
.bar-wrap{background:rgba(255,255,255,.05);border-radius:4px;overflow:hidden;margin-top:5px;min-width:70px}
.bar{height:4px;border-radius:4px;background:linear-gradient(90deg,var(--violet),var(--ac2))}
.none{color:var(--tx3);font-size:11px}
.insight{display:flex;gap:11px;padding:11px 13px;border-radius:12px;background:rgba(7,7,14,.3);
  border:1px solid rgba(173,153,255,.07);margin-bottom:8px;font-size:12px;line-height:1.6;color:#a49ab8}
.insight:last-child{margin-bottom:0}
.insight .dot{flex:none;width:6px;height:6px;border-radius:50%;background:var(--ac);margin-top:7px;
  box-shadow:0 0 8px rgba(155,135,245,.7)}
.insight b{color:#d8cbea;font-weight:600}
.note{font-size:11px;color:#7d748c;line-height:1.65}
.note b{color:var(--mid)}
.src-ok{color:var(--ok)}.src-no{color:var(--mid)}
footer{display:flex;justify-content:space-between;gap:14px;flex-wrap:wrap;padding:20px 4px 0;
  color:#5f586e;font-size:10px;letter-spacing:.08em;text-transform:uppercase}
@media(max-width:900px){.grid2{grid-template-columns:1fr}.wrap{padding:18px 15px 34px}.hero{padding:24px 21px}.hero h1{font-size:26px}.stats{gap:15px}.stats b{font-size:19px}}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand-mark">
      <svg viewBox="0 0 24 24" fill="none" stroke="#9b87f5" stroke-width="1.5">
        <path d="M12 3v18M17 7H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/>
      </svg>
    </div>
    <div class="brand-copy">
      <span class="brand-name">Расход LLM-токенов</span>
      <span class="brand-sub">Orsofey · LLM Bench</span>
    </div>
  </header>

  <section class="hero">
    <div class="eyebrow">SPEND · LOCAL LOGS · NO KEYS SENT</div>
    <h1>Куда ушли токены.<br><em>И сколько это стоило.</em></h1>
    <p>Данные собраны из локальных логов opencode, Codex, Antigravity и прогонов LLM Bench. Ключи и запросы наружу не отправлялись.</p>
    <div class="stats" id="stats"></div>
    <div class="meta" id="meta"></div>
  </section>

  <div class="grid2">
    <section class="panel">
      <h2>По провайдеру</h2>
      <div class="scroll"><table id="providers"></table></div>
    </section>
    <section class="panel">
      <h2>По модели</h2>
      <div class="scroll"><table id="models"></table></div>
    </section>
  </div>

  <section class="panel">
    <h2>По месяцам</h2>
    <div class="scroll"><table id="months"></table></div>
  </section>

  <section class="panel">
    <h2>По дням <span class="hint">— 30 самых дорогих</span></h2>
    <div class="scroll"><table id="days"></table></div>
  </section>

  <section class="panel">
    <h2>Antigravity <span class="hint">— локальные записи usage, подписка</span></h2>
    <div class="scroll"><table id="antigravity"></table></div>
  </section>

  <div class="grid2">
    <section class="panel">
      <h2>Codex <span class="hint">— подписка, не API-кредиты</span></h2>
      <div class="scroll"><table id="codex"></table></div>
    </section>
    <section class="panel">
      <h2>Прогоны LLM Bench</h2>
      <div class="scroll"><table id="bench"></table></div>
    </section>
  </div>

  <section class="panel">
    <h2>Что показывают цифры</h2>
    <div id="insights"></div>
  </section>

  <section class="panel">
    <h2>Где берутся данные</h2>
    <div class="scroll"><table id="sources"></table></div>
    <p class="note" style="margin:14px 0 0"><b>Оговорка.</b> Сумма в долларах — это оценка по официальным ценам
      models.dev. Реселлеры закупают дешевле и продают с наценкой, поэтому фактический чек выше.
      Точную цифру даёт только панель реселлера.</p>
  </section>

  <footer>
    <span>LOCAL LLM EVALUATION</span>
    <span>LLM Bench · crafted by Orsofey</span>
  </footer>
</div>

<script id="payload" type="application/json">__PAYLOAD__</script>
<script>
const DATA = JSON.parse(document.getElementById("payload").textContent);
const $ = s => document.querySelector(s);
const n = v => Number(v || 0).toLocaleString("ru-RU");
const usd = v => "$" + Number(v || 0).toLocaleString("ru-RU", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const usdShort = v => {
  const x = Number(v || 0);
  if (x >= 1000) return "$" + (x / 1000).toLocaleString("ru-RU", {maximumFractionDigits: 1}) + "k";
  if (x >= 1) return "$" + x.toLocaleString("ru-RU", {maximumFractionDigits: 2});
  if (x > 0) return "$" + x.toLocaleString("ru-RU", {maximumFractionDigits: 3});
  return "—";
};
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

function bar(value, max){
  const pct = max > 0 ? Math.max(2, Math.round(value / max * 100)) : 0;
  return `<div class="bar-wrap"><div class="bar" style="width:${pct}%"></div></div>`;
}

function table(id, list, opts){
  const t = $("#" + id);
  if (!list.length){ t.innerHTML = `<tr><td class="none">Нет данных</td></tr>`; return; }
  const max = Math.max(...list.map(r => r.cost || 0), 0.0001);
  const head = `<tr><th>${opts.nameHead}</th><th class="num">Запросов</th><th class="num">Вход</th>
    <th class="num">Выход</th><th class="num">Reasoning</th><th class="num">Кэш (чтение)</th>
    <th class="num">Кэш (запись)</th><th class="num">Оценка</th></tr>`;
  const body = list.map(r => `<tr>
      <td class="name">${esc(opts.renderName ? opts.renderName(r) : r.key)}</td>
      <td class="num">${n(r.requests)}</td>
      <td class="num">${n(r.input)}</td>
      <td class="num">${n(r.output)}</td>
      <td class="num">${r.reasoning ? n(r.reasoning) : "—"}</td>
      <td class="num">${r.cache_read ? n(r.cache_read) : "—"}</td>
      <td class="num">${r.cache_write ? n(r.cache_write) : "—"}</td>
      <td class="num">${r.cost > 0 ? usdShort(r.cost) + bar(r.cost, max) : `<span class="none">нет цены</span>`}</td>
    </tr>`).join("");
  t.innerHTML = head + body;
}

function totalRow(label, r){
  return `<tr class="total-row"><td class="name">${label}</td><td class="num">${n(r.requests)}</td>
    <td class="num">${n(r.input)}</td><td class="num">${n(r.output)}</td>
    <td class="num">${r.reasoning ? n(r.reasoning) : "—"}</td>
    <td class="num">${r.cache_read ? n(r.cache_read) : "—"}</td>
    <td class="num">${r.cache_write ? n(r.cache_write) : "—"}</td>
    <td class="num">${usd(r.cost)}</td></tr>`;
}

const oc = DATA.totals.opencode, cx = DATA.totals.codex, ag = DATA.totals.antigravity, bn = DATA.totals.bench;

$("#stats").innerHTML =
  `<div><b>${usdShort(oc.cost)}</b><span>оценка расхода</span></div>` +
  `<div><b>${n(oc.requests + cx.requests + ag.requests + bn.requests)}</b><span>запросов</span></div>` +
  `<div><b>${n(oc.input + cx.input + ag.input + bn.input)}</b><span>входных токенов</span></div>` +
  `<div><b>${n(oc.output + cx.output + ag.output + bn.output)}</b><span>выходных токенов</span></div>` +
  `<div><b>${n(oc.cache_read + cx.cache_read + ag.cache_read)}</b><span>из кэша</span></div>`;

$("#meta").innerHTML = `<span>Данные на <b>${esc(DATA.generated)}</b></span><span>·</span>` +
  `<span>Оценка в долларах — по прайсу models.dev</span><span>·</span>` +
  `<span>Страница собрана ${esc(new Date().toLocaleDateString("ru-RU"))}</span>`;

const toRows = o => Object.entries(o || {}).map(([key, v]) => ({key, ...v}));
table("providers", toRows(DATA.opencode.by_provider), {nameHead: "Провайдер"});
table("models", toRows(DATA.opencode.by_model), {nameHead: "Модель"});
table("months", toRows(DATA.opencode.by_month), {nameHead: "Месяц"});
table("days", toRows(DATA.opencode.by_day), {nameHead: "День"});

// итоговая строка под таблицей провайдеров
$("#providers").insertAdjacentHTML("beforeend", totalRow("Итого", oc));

const agRows = toRows(DATA.antigravity.by_model);
$("#antigravity").innerHTML = `<tr><th>Модель</th><th class="num">Запросов</th><th class="num">Вход</th>
  <th class="num">Кэш</th><th class="num">Выход</th><th class="num">Reasoning</th></tr>` +
  (agRows.length ? agRows.map(r => `<tr><td class="name">${esc(r.key)}</td><td class="num">${n(r.requests)}</td>
    <td class="num">${n(r.input)}</td><td class="num">${n(r.cache_read)}</td>
    <td class="num">${n(r.output)}</td><td class="num">${r.reasoning ? n(r.reasoning) : "—"}</td></tr>`).join("")
   : `<tr><td class="none">${esc(DATA.sources.antigravity?.reason || "Нет данных")}</td></tr>`);

const cxRows = toRows(DATA.codex.by_model);
$("#codex").innerHTML = `<tr><th>Модель</th><th class="num">Запросов</th><th class="num">Вход</th>
  <th class="num">Кэш</th><th class="num">Выход</th><th class="num">Reasoning</th></tr>` +
  (cxRows.length ? cxRows.map(r => `<tr><td class="name">${esc(r.key)}</td><td class="num">${n(r.requests)}</td>
    <td class="num">${n(r.input)}</td><td class="num">${n(r.cache_read)}</td>
    <td class="num">${n(r.output)}</td><td class="num">${r.reasoning ? n(r.reasoning) : "—"}</td></tr>`).join("")
   : `<tr><td class="none">Нет данных</td></tr>`);

const runs = DATA.bench.runs || [];
$("#bench").innerHTML = `<tr><th>Прогон</th><th class="num">Запросов</th><th class="num">Вход</th>
  <th class="num">Выход</th><th>Endpoint</th></tr>` +
  (runs.length ? runs.map(r => `<tr><td class="name">${esc(r.label)}<span class="sub">${esc(r.date || "")}</span></td>
    <td class="num">${n(r.requests)}</td><td class="num">${n(r.input)}</td><td class="num">${n(r.output)}</td>
    <td class="note">${esc(r.base_url || "")}</td></tr>`).join("")
   : `<tr><td class="none">Нет данных</td></tr>`);

$("#insights").innerHTML = (DATA.insights || []).map(t =>
  `<div class="insight"><span class="dot"></span><span>${t}</span></div>`).join("");

const s = DATA.sources || {};
const srcRow = (name, ok, detail) => `<tr><td class="name">${name}</td>
  <td class="${ok ? "src-ok" : "src-no"}">${ok ? "● доступен" : "○ нет данных"}</td>
  <td class="note">${esc(detail || "")}</td></tr>`;
$("#sources").innerHTML = `<tr><th>Источник</th><th>Статус</th><th>Что читается</th></tr>` +
  srcRow("opencode", s.opencode?.available, s.opencode?.available ? `${n(s.opencode.requests)} записей о токенах` : s.opencode?.reason) +
  srcRow("Codex", s.codex?.available, s.codex?.available ? `${n(s.codex.requests)} записей о токенах` : s.codex?.reason) +
  srcRow("Antigravity", s.antigravity?.available, s.antigravity?.available ? `${n(s.antigravity.requests)} записей о токенах` : s.antigravity?.reason) +
  srcRow("LLM Bench", s.bench?.available, s.bench?.available ? `${n(s.bench.runs)} прогонов` : s.bench?.reason) +
  srcRow("models.dev (цены)", s.prices?.available, s.prices?.available ? `${n(s.prices.count)} моделей с ценами` : "кэш цен не найден");
</script>
</body>
</html>
"""


def main():
    payload = build_payload()
    # безопасно встраиваем JSON: экранируем </script>
    blob = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.replace("__PAYLOAD__", blob)
    OUT.write_text(html, encoding="utf-8")
    print(f"[Записано] {OUT}  ({OUT.stat().st_size:,} байт)")


if __name__ == "__main__":
    main()

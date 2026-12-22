#!/usr/bin/env python3
"""Собирает Markdown-отчёт о расходе LLM-токенов.

Использует общий модуль spend.py — те же данные, что показывает вкладка
«Расход» в приложении. Результат пишется в LLM_SPEND_REPORT.md.

  python tools\\llm_spend.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

import spend

OUT = []


def p(s=""):
    print(s)
    OUT.append(s)


def n(v):
    return f"{int(v or 0):,}".replace(",", " ")


def usd(v):
    return f"${float(v or 0):,.2f}"


def build(results_dir):
    data = spend.report(results_dir)
    oc = data["totals"]["opencode"]
    cx = data["totals"]["codex"]
    ag = data["totals"]["antigravity"]
    bn = data["totals"]["bench"]
    src = data["sources"]

    p("# Расход LLM-токенов")
    p("")
    p(f"Собрано {data['generated']}. Источники: логи opencode, Codex, Antigravity, прогоны LLM Bench.")
    p("Оценка в долларах — по прайсу models.dev из локального кеша.")
    p("")

    p("## Коротко")
    p("")
    p(f"- **opencode**: {n(oc['requests'])} запросов, {n(oc['input'])} input, "
      f"{n(oc['output'])} output, {n(oc['cache_read'])} cache read → **{usd(oc['cost'])}**")
    p(f"- **Codex** (подписка ChatGPT Plus, не API-кредиты): {n(cx['requests'])} запросов, "
      f"{n(cx['input'])} input (из них {n(cx['cache_read'])} кэш)")
    p(f"- **Antigravity** (подписка, фактический model_usage): {n(ag['requests'])} запросов, "
      f"{n(ag['input'])} input, {n(ag['output'])} output, {n(ag['cache_read'])} cache read")
    p(f"- **LLM Bench**: {n(bn['requests'])} запросов, {n(bn['input'])} input, {n(bn['output'])} output")
    p("")

    top_prov = next(iter(data["opencode"]["by_provider"].items()), None)
    top_model = next(iter(data["opencode"]["by_model"].items()), None)
    if top_prov and top_model:
        p(f"Основной потребитель — `{top_model[0]}` через `{top_prov[0]}`: "
          f"{n(top_model[1]['requests'])} запросов, {usd(top_model[1]['cost'])} "
          f"из {usd(oc['cost'])} общей оценки.")
        p("")

    p("## 1. opencode — по провайдеру")
    p("")
    p("| Провайдер | Запросов | Input | Output | Reasoning | Cache read | Cache write | Оценка $ |")
    p("|---|---:|---:|---:|---:|---:|---:|---:|")
    for k, v in data["opencode"]["by_provider"].items():
        p(f"| `{k}` | {n(v['requests'])} | {n(v['input'])} | {n(v['output'])} | {n(v['reasoning'])} | "
          f"{n(v['cache_read'])} | {n(v['cache_write'])} | {v['cost']:,.2f} |")
    p(f"| **Итого** | **{n(oc['requests'])}** | **{n(oc['input'])}** | **{n(oc['output'])}** | "
      f"**{n(oc['reasoning'])}** | **{n(oc['cache_read'])}** | **{n(oc['cache_write'])}** | **{oc['cost']:,.2f}** |")
    p("")

    p("## 2. opencode — по модели")
    p("")
    p("| Модель | Запросов | Input | Output | Reasoning | Cache read | Оценка $ |")
    p("|---|---:|---:|---:|---:|---:|---:|")
    for k, v in data["opencode"]["by_model"].items():
        p(f"| `{k}` | {n(v['requests'])} | {n(v['input'])} | {n(v['output'])} | {n(v['reasoning'])} | "
          f"{n(v['cache_read'])} | {v['cost']:,.2f} |")
    p("")

    p("## 3. opencode — по месяцам")
    p("")
    p("| Месяц | Запросов | Input | Output | Cache read | Cache write | Оценка $ |")
    p("|---|---:|---:|---:|---:|---:|---:|")
    for k, v in data["opencode"]["by_month"].items():
        p(f"| {k} | {n(v['requests'])} | {n(v['input'])} | {n(v['output'])} | "
          f"{n(v['cache_read'])} | {n(v['cache_write'])} | {v['cost']:,.2f} |")
    p("")

    p("## 4. opencode — 30 самых дорогих дней")
    p("")
    p("| День | Запросов | Input | Output | Оценка $ |")
    p("|---|---:|---:|---:|---:|")
    for k, v in data["opencode"]["by_day"].items():
        p(f"| {k} | {n(v['requests'])} | {n(v['input'])} | {n(v['output'])} | {v['cost']:,.2f} |")
    p("")

    p("## 5. Codex")
    p("")
    p("Codex Desktop работает через подписку ChatGPT Plus, поэтому API-кредиты не списываются — платится фиксированная подписка.")
    p("")
    p("| Модель | Запросов | Input | Cache read | Output | Reasoning |")
    p("|---|---:|---:|---:|---:|---:|")
    for k, v in data["codex"]["by_model"].items():
        p(f"| `{k}` | {n(v['requests'])} | {n(v['input'])} | {n(v['cache_read'])} | "
          f"{n(v['output'])} | {n(v['reasoning'])} |")
    p(f"| **Итого** | **{n(cx['requests'])}** | **{n(cx['input'])}** | **{n(cx['cache_read'])}** | "
      f"**{n(cx['output'])}** | **{n(cx['reasoning'])}** |")
    p("")

    p("## 6. Antigravity")
    p("")
    p("Фактический `ModelUsageStats` из локальных conversation DB. `output` уже включает reasoning; "
      "input и cache read показаны отдельно. Маркетинговые имена моделей в metadata не сохраняются, "
      "поэтому указаны числовой ID и API-провайдер.")
    p("")
    p("| Модель | Запросов | Input | Cache read | Cache write | Output | Reasoning |")
    p("|---|---:|---:|---:|---:|---:|---:|")
    for k, v in data["antigravity"]["by_model"].items():
        p(f"| `{k}` | {n(v['requests'])} | {n(v['input'])} | {n(v['cache_read'])} | "
          f"{n(v['cache_write'])} | {n(v['output'])} | {n(v['reasoning'])} |")
    p(f"| **Итого** | **{n(ag['requests'])}** | **{n(ag['input'])}** | **{n(ag['cache_read'])}** | "
      f"**{n(ag['cache_write'])}** | **{n(ag['output'])}** | **{n(ag['reasoning'])}** |")
    p("")

    p("## 7. Прогоны LLM Bench")
    p("")
    p("| Label | Запросов | Input | Output | Ошибок | Endpoint |")
    p("|---|---:|---:|---:|---:|---|")
    for r in sorted(data["bench"]["runs"], key=lambda x: -x["input"]):
        p(f"| `{r['label']}` | {n(r['requests'])} | {n(r['input'])} | {n(r['output'])} | "
          f"{n(r['errors'])} | `{r['base_url']}` |")
    p(f"| **Итого** | **{n(bn['requests'])}** | **{n(bn['input'])}** | **{n(bn['output'])}** | **{n(bn['errors'])}** | |")
    p("")

    p("## 8. Где берутся данные")
    p("")
    p("| Источник | Статус | Что читается |")
    p("|---|---|---|")
    for label, key, detail in (
        ("opencode", "opencode", "логи opencode: токены по каждому ответу"),
        ("Codex", "codex", "rollout-файлы Codex: токены по каждому запросу"),
        ("Antigravity", "antigravity", "conversation DB: steps.metadata.model_usage"),
        ("LLM Bench", "bench", "папка прогонов: токены каждого прогона"),
        ("models.dev", "prices", "кэш цен: input/output/cache за 1M токенов"),
    ):
        s = src.get(key, {})
        ok = s.get("available")
        status = "● доступен" if ok else f"○ {s.get('reason') or 'нет данных'}"
        if ok:
            count = s.get("count", s.get("requests", s.get("runs", 0)))
            detail = f"{detail} — {n(count)} записей"
        p(f"| {label} | {status} | {detail} |")
    p("")
    p("> **Оговорка**: сумма в долларах — это оценка по официальным ценам models.dev. "
      "Реселлеры закупают дешевле и продают с наценкой, поэтому фактический чек выше. "
      "Точную цифру даёт только панель реселлера.")
    p("")


def main():
    results = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "results"
    build(results)
    out = ROOT / "LLM_SPEND_REPORT.md"
    out.write_text("\n".join(OUT), encoding="utf-8")
    print(f"\n[Записано] {out}")


if __name__ == "__main__":
    main()

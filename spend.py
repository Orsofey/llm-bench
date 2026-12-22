#!/usr/bin/env python3
"""Сбор статистики расхода LLM-токенов из локальных логов.

Источники:
  · opencode  — ~/.local/share/opencode/opencode.db (session_message.data.tokens)
  · Codex     — ~/.codex/sessions/**/rollout-*.jsonl (token_usage_record)
  · Antigravity — ~/.gemini/antigravity/conversations/*.db (steps.metadata.model_usage)
  · LLM Bench — <results>/*.json (tokens)
  · цены      — models.dev кэш (catalog_cache/models_dev.json)

Модуль ничего не пишет и не меняет: только читает. Если источник недоступен —
он просто пропускается, а отчёт остаётся рабочим.
"""
import json
import os
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from antigravity_spend import collect_antigravity

ROOT = Path(__file__).resolve().parent.parent

# --- расположение источников (переопределяется через переменные окружения) ---
OPENCODE_DB = Path(os.environ.get("LLMB_OPENCODE_DB", Path.home() / ".local/share/opencode/opencode.db"))
CODEX_SESSIONS = Path(os.environ.get("LLMB_CODEX_SESSIONS", Path.home() / ".codex/sessions"))
PRICE_CACHE_ENV = os.environ.get("LLMB_PRICE_CACHE", "")

MIB = 1_000_000


def _opencode_db():
    """Пути к базам opencode на разных платформах."""
    cands = [OPENCODE_DB]
    for var in ("LOCALAPPDATA", "APPDATA"):
        root = os.environ.get(var)
        if root:
            cands.append(Path(root) / "opencode" / "opencode.db")
    for c in cands:
        if c and Path(c).is_file():
            return Path(c)
    return None


def _price_cache_path(results_dir=None):
    """Путь к кэшу models.dev.

    Каталог кеша лежит рядом с папкой прогонов (results.parent / "catalog_cache") —
    так же, как его ищет model_catalog. Для собранного приложения это
    %LOCALAPPDATA%/Orsofey/LLM Bench/catalog_cache.
    """
    if PRICE_CACHE_ENV:
        return Path(PRICE_CACHE_ENV)
    candidates = []
    if results_dir:
        candidates.append(Path(results_dir).parent / "catalog_cache" / "models_dev.json")
    candidates.append(ROOT / "catalog_cache" / "models_dev.json")
    candidates.append(ROOT / "results" / "catalog_cache" / "models_dev.json")
    for c in candidates:
        if c.is_file():
            return c
    return candidates[0]


def _prices(results_dir=None):
    """Прайсы из models.dev: {model_id_lower: {input, output, cache_read, cache_write}}.

    Одну и ту же модель продают десятки провайдеров, и цены у них разные
    (например, kimi-k3.1-pro — от 0,24 до 3,76 $ за 1M input). Для оценки
    берётся самый дешёвый вариант с полным набором цен: без цены чтения из
    кэша 2,1 млрд cache-read токенов посчитались бы по цене input и завысили
    сумму в разы. Варианты с нулевой ценой (token-планы, подписки) отбрасываются.
    """
    out = {}
    path = _price_cache_path(results_dir)
    if not path.is_file():
        return out
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return out
    for _provider, pdata in raw.items():
        if not isinstance(pdata, dict):
            continue
        for model_id, model in (pdata.get("models") or {}).items():
            cost = model.get("cost") or {}
            entry = {
                "input": cost.get("input"),
                "output": cost.get("output"),
                "cache_read": cost.get("cache_read"),
                "cache_write": cost.get("cache_write"),
            }
            if not entry["input"] or not entry["output"]:
                continue  # token-планы и подписки: цена нулевая, для оценки не годятся
            key = str(model_id).lower()
            current = out.get(key)
            if current is None or _price_score(entry) < _price_score(current):
                out[key] = entry
    return out


def _price_score(entry):
    """Ключ для выбора самого дешёвого варианта.

    Вариант без цены чтения из кэша проигрывает любому полному: иначе
    2+ млрд cache-read токенов посчитались бы по цене input. Сначала
    сравнивается полнота прайса, затем — сумма цен input+output.
    """
    complete = 1 if entry.get("cache_read") is not None else 0
    return (-complete, (entry.get("input") or 0) + (entry.get("output") or 0))


def _cost(prices, model_id, tokens):
    """Стоимость запроса в долларах по прайсу. None — если цены для модели нет."""
    pr = prices.get(str(model_id).lower())
    if not pr or pr.get("input") is None:
        return None
    cr = pr["cache_read"] if pr.get("cache_read") is not None else (pr["input"] or 0)
    cw = pr["cache_write"] if pr.get("cache_write") is not None else (pr["input"] or 0)
    return (tokens.get("input", 0) / MIB * (pr["input"] or 0)
            + tokens.get("output", 0) / MIB * (pr["output"] or 0)
            + tokens.get("cache_read", 0) / MIB * cr
            + tokens.get("cache_write", 0) / MIB * cw)


def _bucket():
    return {"requests": 0, "input": 0, "output": 0, "reasoning": 0,
            "cache_read": 0, "cache_write": 0, "cost": 0.0, "priced": 0}


def _add(bucket, tokens, cost):
    bucket["requests"] += 1
    for k in ("input", "output", "reasoning", "cache_read", "cache_write"):
        bucket[k] += tokens.get(k, 0) or 0
    if cost is not None:
        bucket["cost"] += cost
        bucket["priced"] += 1


def _ts(value):
    """Миллисекунды epoch -> datetime."""
    if not value:
        return None
    try:
        return datetime.fromtimestamp(value / 1000, timezone.utc)
    except Exception:
        return None


def collect_opencode(prices):
    """Токены и стоимость по каждому ответу opencode."""
    db = _opencode_db()
    if not db:
        return {"available": False, "reason": "база opencode не найдена", "records": []}

    records = []
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        cur = con.cursor()
        rows = cur.execute("SELECT time_created, data FROM session_message WHERE type='assistant'")
        for row in rows:
            try:
                msg = json.loads(row["data"]) if row["data"] else {}
            except Exception:
                continue
            usage = msg.get("tokens") or msg.get("usage") or {}
            if not usage:
                continue
            model = msg.get("model") or {}
            if isinstance(model, str):
                model_id, provider = model, "unknown"
            else:
                model_id = model.get("id") or "unknown"
                provider = model.get("providerID") or "unknown"
            cache = usage.get("cache") or {}
            tokens = {
                "input": usage.get("input") or 0,
                "output": usage.get("output") or 0,
                "reasoning": usage.get("reasoning") or 0,
                "cache_read": cache.get("read") or 0,
                "cache_write": cache.get("write") or 0,
            }
            records.append({
                "ts": row["time_created"], "model": model_id, "provider": provider,
                "tokens": tokens, "cost": _cost(prices, model_id, tokens),
            })
        con.close()
    except Exception as e:
        return {"available": False, "reason": f"ошибка чтения базы: {e}", "records": []}

    return {"available": True, "reason": "", "records": records}


def collect_codex():
    """Токены Codex Desktop из rollout-файлов."""
    if not CODEX_SESSIONS.is_dir():
        return {"available": False, "reason": "папка сессий Codex не найдена", "records": []}

    records = []
    try:
        files = sorted(CODEX_SESSIONS.rglob("*.jsonl"))
    except Exception as e:
        return {"available": False, "reason": f"не удалось прочитать папку: {e}", "records": []}

    for path in files:
        try:
            with path.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"token_usage_record"' not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    payload = rec.get("payload") or {}
                    usage = payload.get("usage") or {}
                    if not usage:
                        continue
                    stamp = rec.get("timestamp")
                    ts = None
                    if stamp:
                        try:
                            ts = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                        except Exception:
                            ts = None
                    tokens = {
                        "input": usage.get("input_tokens") or 0,
                        "output": usage.get("output_tokens") or 0,
                        "reasoning": usage.get("reasoning_output_tokens") or 0,
                        "cache_read": usage.get("cached_input_tokens") or 0,
                        "cache_write": usage.get("cache_write_input_tokens") or 0,
                    }
                    records.append({
                        "ts": ts, "model": payload.get("model") or "unknown",
                        "provider": "codex", "tokens": tokens, "cost": None,
                    })
        except Exception:
            continue

    return {"available": True, "reason": "", "records": records}


def collect_bench(results_dir):
    """Расход прогонов LLM Bench."""
    results_dir = Path(results_dir)
    if not results_dir.is_dir():
        return {"available": False, "reason": "папка прогонов не найдена", "runs": []}

    runs = []
    for path in sorted(results_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        tokens = data.get("tokens") or {}
        if not tokens:
            continue
        runs.append({
            "label": data.get("label") or path.stem,
            "provider": data.get("provider") or "",
            "base_url": data.get("base_url") or "",
            "date": data.get("date") or "",
            "requests": int(tokens.get("requests") or 0),
            "input": int(tokens.get("in") or 0),
            "output": int(tokens.get("out") or 0),
            "errors": int(tokens.get("errors") or 0),
        })

    return {"available": True, "reason": "", "runs": runs}


def _accumulate(bucket, tokens, cost):
    """Добавляет токены и стоимость в накопитель."""
    bucket["requests"] += 1
    for k in ("input", "output", "reasoning", "cache_read", "cache_write"):
        bucket[k] += tokens.get(k, 0) or 0
    if cost is not None:
        bucket["cost"] += cost
        bucket["priced"] += 1


def _merge_totals(target, buckets):
    """Складывает несколько накопителей в один."""
    for b in buckets:
        for k in ("requests", "input", "output", "reasoning", "cache_read", "cache_write", "priced"):
            target[k] += b[k]
        target["cost"] += b["cost"]
    return target


def _group(records, key_fn):
    """Группировка записей по ключу с суммированием токенов и стоимости."""
    groups = defaultdict(_bucket)
    for rec in records:
        _accumulate(groups[key_fn(rec)], rec["tokens"], rec.get("cost"))
    return groups


def _serialize(bucket):
    return {
        "requests": bucket["requests"],
        "input": bucket["input"],
        "output": bucket["output"],
        "reasoning": bucket["reasoning"],
        "cache_read": bucket["cache_read"],
        "cache_write": bucket["cache_write"],
        "cost": round(bucket["cost"], 4),
        "priced": bucket["priced"],
    }


def report(results_dir):
    """Полный отчёт о расходе."""
    prices = _prices(results_dir)
    oc = collect_opencode(prices)
    cx = collect_codex()
    ag = collect_antigravity()
    bn = collect_bench(results_dir)

    oc_records = oc["records"]
    cx_records = cx["records"]
    ag_records = ag["records"]

    # --- сводка по провайдеру ---
    by_provider = defaultdict(_bucket)
    by_model = defaultdict(_bucket)
    by_month = defaultdict(_bucket)
    by_day = defaultdict(_bucket)

    for rec in oc_records:
        tok = rec["tokens"]
        _accumulate(by_provider[rec["provider"]], tok, rec.get("cost"))
        _accumulate(by_model[rec["model"]], tok, rec.get("cost"))
        dt = _ts(rec["ts"])
        if dt:
            _accumulate(by_month[dt.strftime("%Y-%m")], tok, rec.get("cost"))
            _accumulate(by_day[dt.strftime("%Y-%m-%d")], tok, rec.get("cost"))

    # --- сводка по модели для Codex ---
    cx_by_model = defaultdict(_bucket)
    for rec in cx_records:
        _accumulate(cx_by_model[rec["model"]], rec["tokens"], None)

    cx_by_day = defaultdict(_bucket)
    for rec in cx_records:
        dt = rec.get("ts")
        if dt:
            _accumulate(cx_by_day[dt.strftime("%Y-%m-%d")], rec["tokens"], None)

    # --- Antigravity: фактический usage подписки из conversation DB ---
    ag_by_model = defaultdict(_bucket)
    ag_by_day = defaultdict(_bucket)
    for rec in ag_records:
        _accumulate(ag_by_model[rec["model"]], rec["tokens"], None)
        dt = rec.get("ts")
        if dt:
            _accumulate(ag_by_day[dt.strftime("%Y-%m-%d")], rec["tokens"], None)

    oc_total = _merge_totals(_bucket(), by_provider.values())
    cx_total = _merge_totals(_bucket(), cx_by_model.values())
    ag_total = _merge_totals(_bucket(), ag_by_model.values())

    bench_totals = {
        "requests": sum(r["requests"] for r in bn["runs"]),
        "input": sum(r["input"] for r in bn["runs"]),
        "output": sum(r["output"] for r in bn["runs"]),
        "errors": sum(r["errors"] for r in bn["runs"]),
    }

    return {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "platform": "android" if os.environ.get("LLM_BENCH_PLATFORM") == "android" else "desktop",
        "sources": {
            "opencode": {"available": oc["available"], "reason": oc["reason"], "requests": len(oc_records)},
            "codex": {"available": cx["available"], "reason": cx["reason"], "requests": len(cx_records)},
            "antigravity": {"available": ag["available"], "reason": ag["reason"],
                            "requests": len(ag_records), "files": ag.get("files", 0),
                            "conflicts": ag.get("conflicts", 0)},
            "bench": {"available": bn["available"], "reason": bn["reason"], "runs": len(bn["runs"])},
            "prices": {"available": bool(prices), "count": len(prices)},
        },
        "totals": {
            "opencode": _serialize(oc_total),
            "codex": _serialize(cx_total),
            "antigravity": _serialize(ag_total),
            "bench": bench_totals,
        },
        "opencode": {
            "by_provider": {k: _serialize(v) for k, v in sorted(by_provider.items(), key=lambda kv: -kv[1]["cost"])},
            "by_model": {k: _serialize(v) for k, v in sorted(by_model.items(), key=lambda kv: -kv[1]["cost"])},
            "by_month": {k: _serialize(v) for k, v in sorted(by_month.items())},
            "by_day": {k: _serialize(v) for k, v in sorted(by_day.items(), key=lambda kv: -kv[1]["cost"])[:30]},
        },
        "codex": {
            "by_model": {k: _serialize(v) for k, v in sorted(cx_by_model.items(), key=lambda kv: -kv[1]["input"])},
            "by_day": {k: _serialize(v) for k, v in sorted(cx_by_day.items())},
        },
        "antigravity": {
            "by_model": {k: _serialize(v) for k, v in sorted(ag_by_model.items(), key=lambda kv: -kv[1]["input"])},
            "by_day": {k: _serialize(v) for k, v in sorted(ag_by_day.items())},
        },
        "bench": {"runs": bn["runs"]},
    }


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    res = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "results"
    print(json.dumps(report(res), ensure_ascii=False, indent=2))

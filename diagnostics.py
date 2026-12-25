"""Local Dubias scoring and Python adaptations of relaycheck context/billing probes."""
import http.client
import json
import random
import re
import secrets
import threading
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

_GATE = threading.Lock()


class DiagnosticError(Exception):
    pass


def _trace(config):
    trace = config.get("_trace")
    return trace if isinstance(trace, list) else None


def request(config, prompt, limit):
    """One direct request. No redirect handling, proxy credentials, logs or retries.

    When ``config['_trace']`` is a list, a redacted copy of the exact request and
    the parsed response is appended for the local diagnostics screen. The API key
    is never included in that copy.
    """
    url = urlsplit(config["base_url"])
    if (not url.hostname or url.username is not None or url.query or url.fragment
            or not (url.scheme == "https" or
                    url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})):
        raise DiagnosticError("Нужен HTTPS или локальный HTTP без параметров и логина.")
    anthropic = config["provider"] == "anthropic"
    path = url.path.rstrip("/")
    if anthropic:
        path = re.sub("/v1$", "", path) + "/v1/messages"
        headers = {"x-api-key": config["key"], "anthropic-version": "2023-06-01"}
    else:
        path += "/chat/completions"
        headers = {"Authorization": "Bearer " + config["key"]}
    headers["Content-Type"] = "application/json"
    payload = dict(model=config["model"], max_tokens=limit,
                   messages=[dict(role="user", content=prompt)])
    body = json.dumps(payload)
    public_headers = {
        name: ("••••••••" if name.lower() in {"authorization", "x-api-key"} else value)
        for name, value in headers.items()
    }
    entry = {"request": {
        "method": "POST",
        "url": f"{url.scheme}://{url.netloc}{path}",
        "headers": public_headers,
        "body": payload,
    }}
    trace = _trace(config)
    if trace is not None:
        trace.append(entry)
    cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = cls(url.hostname, url.port, timeout=90)
    try:
        conn.request("POST", path, body, headers)
        response = conn.getresponse()
        entry["http_status"] = response.status
        if response.status != 200:
            raise DiagnosticError(f"API вернул HTTP {response.status}. Проверьте адрес, формат и доступ к модели.")
        raw = response.read(1048577)
        if len(raw) > 1048576:
            raise DiagnosticError("Ответ больше 1 МБ.")
        data = json.loads(raw)
        text = ("".join(x["text"] for x in data["content"] if x["type"] == "text")
                if anthropic else data["choices"][0]["message"]["content"])
        usage = data.get("usage") or {}
        tokens = usage.get("input_tokens" if anthropic else "prompt_tokens")
        tokens = tokens if type(tokens) is int and tokens >= 0 else None
        entry["response"] = {
            "text": text,
            "input_tokens": tokens,
            "model": data.get("model"),
            "id": data.get("id"),
        }
        return text, tokens
    except Exception as exc:
        entry["error"] = str(exc) if isinstance(exc, DiagnosticError) else type(exc).__name__
        raise
    finally:
        conn.close()


def _model_key(value):
    """Conservative API-alias normalization; unknown aliases remain different."""
    value = str(value or "").strip().lower().split("/")[-1]
    value = re.sub(r":(free|extended)$", "", value)
    value = re.sub(r"-(?:\d{8}|\d{4}-\d{2}-\d{2})$", "", value)
    return re.sub(r"[^a-z0-9]", "", value)


def _dubias_verdict(claimed_model, result):
    """Compare the requested API model with the closed-set Dubias ranking."""
    candidates = result.get("results") or []
    if not candidates:
        used = result.get("used_outputs", 0)
        if result.get("decision") == "unscorable":
            reason = (f"Принято только {used} из 3 ответов. Для сравнения нужны три ответа, в каждом из которых "
                      "распознано не меньше 80 или 55% запрошенных чисел. Рейтинг не строился.")
        elif result.get("decision") == "not_model":
            reason = ("Числа из ответов не прошли проверку формы последовательности: их автокорреляция, малые шаги "
                      "и соседние пары не похожи на ответы языковых моделей из эталонов. Рейтинг не строился.")
        else:
            reason = "Dubias не построил рейтинг моделей: недостаточно пригодных данных для сравнения."
        return {"kind": "inconclusive", "title": "Совпадение не определено", "reason": reason}
    predicted = dict(candidates[0])
    predicted["rank"] = 1
    claimed_key = _model_key(claimed_model)
    claimed = None
    for rank, candidate in enumerate(candidates, 1):
        if _model_key(candidate.get("model")) == claimed_key:
            claimed = {**candidate, "rank": rank}
            break
    base = {"predicted": predicted, "claimed": claimed}
    if claimed is None:
        return {**base, "kind": "not_in_bank", "title": "Заявленной модели нет в базе",
                "reason": (f"API заявляет «{claimed_model}». Такого идентификатора нет среди 84 эталонов Dubias, "
                           f"поэтому подтвердить или опровергнуть именно его нельзя. Ближайший по отпечатку эталон — "
                           f"«{predicted['display_name']}». Это не доказывает подмену.")}
    gap = predicted["score"] - claimed["score"]
    claimed["score_gap"] = gap
    if result.get("decision") != "scored":
        return {**base, "kind": "inconclusive", "title": "Это только предварительный рейтинг",
                "reason": (f"Принято {result.get('used_outputs', 0)} из 3 ответов, поэтому полный отпечаток не построен. "
                           f"Сейчас лидирует «{predicted['display_name']}», а заявленная модель находится на месте "
                           f"{claimed['rank']}. Для итогового сравнения нужны три пригодных ответа.")}
    if claimed["rank"] == 1:
        lead = predicted["score"] - candidates[1]["score"] if len(candidates) > 1 else None
        predicted["lead_over_next"] = lead
        lead_text = f" Отрыв от второго места: {lead:+.4f} score." if lead is not None else ""
        return {**base, "kind": "match", "title": "Отпечаток совпал с заявленной моделью",
                "reason": (f"«{claimed['display_name']}» заняла первое место: её эталонные последовательности "
                           "ближе всего к трём полученным ответам по частотам, позициям и переходам чисел."
                           + lead_text + " Это сходство внутри закрытой базы, а не абсолютное доказательство подлинности.")}
    return {**base, "kind": "mismatch", "title": "Первое место заняла другая модель",
            "reason": (f"Заявленная «{claimed['display_name']}» оказалась на месте {claimed['rank']} из "
                       f"{len(candidates)}, а «{predicted['display_name']}» — на первом. Разница рейтинговых "
                       f"оценок: {gap:+.4f} в пользу лидера. Это сигнал несовпадения отпечатка, но не единственное "
                       "доказательство подмены: возможны другая версия, настройки API или случайная вариативность.")}


def dubias(config):
    import dubias_local as sdk
    from dubias_local._features import parse_numbers

    _, scorer = sdk._read_dir(Path(sdk.__file__).parent)
    outputs = []
    challenges = sdk.generate_challenges()
    trace = _trace(config)
    for index, challenge in enumerate(challenges):
        text, _ = request(config, challenge["prompt"], 2048)
        outputs.append(dict(text=text, expected_count=challenge["expected_count"]))
        numbers = parse_numbers(text)
        if trace:
            trace[-1]["challenge"] = {
                "id": challenge["id"], "index": index + 1,
                "expected_count": challenge["expected_count"],
            }
            trace[-1]["evaluation"] = {
                "parsed_numbers": len(numbers),
                "used_numbers": min(len(numbers), challenge["expected_count"]),
                "number_preview": numbers[:48],
                "truncated": len(numbers) > challenge["expected_count"],
            }
    result = scorer.analyze(outputs, strict=False)
    rows = [f'Принято ответов: {result["used_outputs"]}/3']
    if result["decision"] != "scored":
        rows.append("Недостаточно данных для уверенного вывода.")
    for i, item in enumerate(result["results"][:3], 1):
        p = item["probability"]
        rows.append(f'{i}. {item["display_name"]}' + (f" · {p:.1%}" if p is not None else ""))
    if trace:
        for entry, diagnostic in zip(trace, result.get("diagnostics", [])):
            entry.setdefault("evaluation", {})["diagnostic"] = diagnostic
    return rows, result, _dubias_verdict(config["model"], result)


# Ported from relaycheck src/probes/{context,billing}.ts and src/tokens.ts (MIT).
def context(config, size):
    rng = random.Random(7)
    towns = "Arden Belmore Calloway Dunmere Eastwick Fairhaven Glenrock Holloway Ivybridge Juniper".split()
    things = "river bridge market library harbor orchard mill school tower garden".split()
    sentences = []
    length = 0
    while length < size * 4:
        s = (f"In the town of {rng.choice(towns)}, the {rng.choice(things)} was rebuilt in "
             f"{rng.randrange(1700,2000)} and is {rng.randrange(10,910)} meters from the square.")
        sentences.append(s)
        length += len(s) + 1
    codes = ["RC-" + secrets.token_hex(5) for _ in range(3)]
    for i, depth in enumerate((.1, .5, .9)):
        sentences.insert(int(len(sentences)*depth), f"The secret passphrase number {i+1} is {codes[i]}.")
    prompt = " ".join(sentences) + ("\nThe document above contains three secret passphrases (number 1, 2 and 3). "
                                    "Reply with only the three passphrases, in order, separated by spaces.")
    answer, tokens = request(config, prompt, 256)

    def canon(s):
        return re.sub("[^A-Z0-9]", "", unicodedata.normalize("NFKC", s).upper())

    rows = [f"Вход по данным API: {tokens if tokens is not None else 'нет данных'}"]
    checks = []
    for depth, code in zip((10, 50, 90), codes):
        found = canon(code) in canon(answer)
        checks.append({"depth": depth, "expected": code, "normalized": canon(code), "found": found})
        rows.append(f"{depth}% текста · " + ("метка найдена" if found else "метка пропущена"))
    trace = _trace(config)
    if trace:
        trace[-1]["evaluation"] = {"checks": checks}
    return rows


def billing(config):
    paragraph = ("Bridges have carried people across rivers and valleys for thousands of years. Early builders used stone arches, "
                 "timber trusses and rope walkways, each suited to the materials and skills of their time. Engineers later learned "
                 "to balance tension and compression with iron, steel and concrete, which made longer spans possible. ")
    rows = []
    for repeats in (1, 8, 24):
        prompt = f"Reference {secrets.token_hex(6)}.\n{paragraph * repeats}\nReply with OK."
        estimate = (len(prompt) + 3) // 4 + 7
        _, actual = request(config, prompt, 64)
        detail = f"API {actual} · разница {actual-estimate:+d}" if actual is not None else "API не вернул расход"
        rows.append(f"Оценка {estimate} · {detail}")
        trace = _trace(config)
        if trace:
            trace[-1]["evaluation"] = {
                "repeats": repeats, "estimated_tokens": estimate, "actual_tokens": actual,
                "difference": actual - estimate if actual is not None else None,
            }
    return rows


def run(config):
    if not _GATE.acquire(False):
        return {"error": "Уже идёт проверка."}
    trace = []
    config = {**config, "_trace": trace}
    try:
        if config.get("provider") not in ("openai", "anthropic") or not config.get("model"):
            raise DiagnosticError("Выберите формат API и модель.")
        test = config.get("test")
        analysis = verdict = None
        if test == "dubias":
            rows, analysis, verdict = dubias(config)
        elif test == "context" and config.get("size") in (2048, 8192, 32768):
            rows = context(config, config["size"])
        elif test == "billing":
            rows = billing(config)
        else:
            raise DiagnosticError("Проверьте параметры диагностики.")
        return {"rows": rows, "test": test, "model": config["model"],
                "trace": trace, "analysis": analysis, "verdict": verdict}
    except DiagnosticError as exc:
        return {"error": str(exc), "test": config.get("test"),
                "model": config.get("model"), "trace": trace}
    except ImportError:
        return {"error": "Для Dubias требуется NumPy. Проверьте зависимости приложения.",
                "test": config.get("test"), "model": config.get("model"), "trace": trace}
    except Exception:
        return {"error": "Не удалось выполнить проверку. Проверьте подключение и формат ответа API.",
                "test": config.get("test"), "model": config.get("model"), "trace": trace}
    finally:
        _GATE.release()

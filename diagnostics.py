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


def request(config, prompt, limit):
    """One direct request. No redirect handling, proxy credentials, logs or retries."""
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
    body = json.dumps(dict(model=config["model"], max_tokens=limit,
                           messages=[dict(role="user", content=prompt)]))
    cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = cls(url.hostname, url.port, timeout=90)
    try:
        conn.request("POST", path, body, headers)
        response = conn.getresponse()
        if response.status != 200:
            raise DiagnosticError(f"API вернул HTTP {response.status}. Проверьте адрес, формат и доступ к модели.")
        raw = response.read(1048577)
        if len(raw) > 1048576:
            raise DiagnosticError("Ответ больше 1 МБ.")
        data = json.loads(raw)
    finally:
        conn.close()
    text = ("".join(x["text"] for x in data["content"] if x["type"] == "text")
            if anthropic else data["choices"][0]["message"]["content"])
    usage = data.get("usage") or {}
    tokens = usage.get("input_tokens" if anthropic else "prompt_tokens")
    return text, tokens if type(tokens) is int and tokens >= 0 else None


def dubias(config):
    import dubias_local as sdk
    _, scorer = sdk._read_dir(Path(sdk.__file__).parent)
    outputs = []
    for challenge in sdk.generate_challenges():
        text, _ = request(config, challenge["prompt"], 2048)
        outputs.append(dict(text=text, expected_count=challenge["expected_count"]))
    result = scorer.analyze(outputs, strict=False)
    rows = [f'Принято ответов: {result["used_outputs"]}/3']
    if result["decision"] != "scored":
        rows.append("Недостаточно данных для уверенного вывода.")
    for i, item in enumerate(result["results"][:3], 1):
        p = item["probability"]
        rows.append(f'{i}. {item["display_name"]}' + (f" · {p:.1%}" if p is not None else ""))
    return rows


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
    for depth, code in zip((10, 50, 90), codes):
        found = canon(code) in canon(answer)
        rows.append(f"{depth}% текста · " + ("метка найдена" if found else "метка пропущена"))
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
    return rows


def run(config):
    if not _GATE.acquire(False):
        return {"error": "Уже идёт проверка."}
    try:
        if config.get("provider") not in ("openai", "anthropic") or not config.get("model"):
            raise DiagnosticError("Выберите формат API и модель.")
        if config["test"] == "dubias":
            rows = dubias(config)
        elif config["test"] == "context" and config["size"] in (2048, 8192, 32768):
            rows = context(config, config["size"])
        elif config["test"] == "billing":
            rows = billing(config)
        else:
            raise DiagnosticError("Проверьте параметры диагностики.")
        return {"rows": rows}
    except DiagnosticError as exc:
        return {"error": str(exc)}
    except ImportError:
        return {"error": "Для Dubias требуется NumPy. Проверьте зависимости приложения."}
    except Exception:
        return {"error": "Не удалось выполнить проверку. Проверьте подключение и формат ответа API."}
    finally:
        _GATE.release()

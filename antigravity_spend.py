#!/usr/bin/env python3
"""Фактический расход токенов Antigravity из локальных conversation DB.

Читаются только steps.metadata (CortexStepMetadata) и committed WAL. Содержимое
переписок в step_payload не запрашивается. Protobuf разбирается без внешних
зависимостей: нужны лишь ModelUsageStats и timestamps.
"""
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

ANTIGRAVITY_CONVERSATIONS = Path(os.environ.get(
    "LLMB_ANTIGRAVITY_CONVERSATIONS",
    Path.home() / ".gemini" / "antigravity" / "conversations",
))

# Подпись провайдера фактическая; маркетинговое имя модели в metadata не хранится.
API_PROVIDERS = {
    24: "Google Gemini",
    26: "Anthropic Vertex",
}


def _varint(data, pos):
    value = 0
    shift = 0
    for _ in range(10):
        if pos >= len(data):
            raise ValueError("truncated varint")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7f) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise ValueError("oversized varint")


def _protobuf_fields(data):
    """Возвращает {field_number: [(wire_type, value), ...]} без схемы."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ValueError("protobuf value is not bytes")
    data = bytes(data)
    fields = {}
    pos = 0
    while pos < len(data):
        key, pos = _varint(data, pos)
        number, wire = key >> 3, key & 7
        if not number:
            raise ValueError("invalid protobuf field")
        if wire == 0:
            value, pos = _varint(data, pos)
        elif wire == 1:
            if pos + 8 > len(data):
                raise ValueError("truncated fixed64")
            value, pos = data[pos:pos + 8], pos + 8
        elif wire == 2:
            size, pos = _varint(data, pos)
            if size < 0 or pos + size > len(data):
                raise ValueError("truncated protobuf message")
            value, pos = data[pos:pos + size], pos + size
        elif wire == 5:
            if pos + 4 > len(data):
                raise ValueError("truncated fixed32")
            value, pos = data[pos:pos + 4], pos + 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
        fields.setdefault(number, []).append((wire, value))
    return fields


def _values(fields, number, wire=None):
    return [value for w, value in fields.get(number, []) if wire is None or w == wire]


def _first(fields, number, wire=None, default=None):
    values = _values(fields, number, wire)
    return values[0] if values else default


def _text(fields, number):
    value = _first(fields, number, 2, b"")
    try:
        return bytes(value).decode("utf-8")
    except (UnicodeDecodeError, ValueError):
        return ""


def _timestamp(metadata, number):
    value = _first(metadata, number, 2)
    if value is None:
        return None
    try:
        stamp = _protobuf_fields(value)
        seconds = int(_first(stamp, 1, 0, 0))
        nanos = int(_first(stamp, 2, 0, 0))
        return datetime.fromtimestamp(seconds, timezone.utc).replace(microsecond=nanos // 1000)
    except (ValueError, OverflowError, OSError):
        return None


def _usage(data):
    """ModelUsageStats → запись usage и стабильные ключи дедупликации."""
    fields = _protobuf_fields(data)
    model_id = int(_first(fields, 1, 0, 0))
    api_provider = int(_first(fields, 6, 0, 0))
    tokens = {
        "input": int(_first(fields, 2, 0, 0)),
        "output": int(_first(fields, 3, 0, 0)),
        "cache_write": int(_first(fields, 4, 0, 0)),
        "cache_read": int(_first(fields, 5, 0, 0)),
        "reasoning": int(_first(fields, 9, 0, 0)),
    }
    response_output = int(_first(fields, 10, 0, 0))
    ids = {
        "provider_assigned_message_id": _text(fields, 12),
        "response_id": _text(fields, 11),
        "message_id": _text(fields, 7),
    }
    if not any(tokens.values()) and not any(ids.values()):
        return None
    provider_name = API_PROVIDERS.get(api_provider, f"api_provider {api_provider}")
    model = f"model {model_id} · {provider_name}" if model_id else f"unknown · {provider_name}"
    # output уже включает thinking + response output; reasoning показываем отдельно,
    # но второй раз к output не прибавляем.
    signature = (model_id, tokens["input"], tokens["output"], tokens["cache_write"],
                 tokens["cache_read"], tokens["reasoning"], response_output)
    return {
        "model": model,
        "api_provider": api_provider,
        "tokens": tokens,
        "ids": ids,
        "signature": signature,
    }


def _dedup_key(usage, conversation_id, step_idx, kind, retry_index):
    provider = usage["api_provider"]
    for name in ("provider_assigned_message_id", "response_id", "message_id"):
        value = usage["ids"].get(name)
        if value:
            return provider, name, value
    return provider, "fallback", conversation_id, step_idx, kind, retry_index


def _read_conversation(path):
    """Читает committed DB+WAL обычным SQLite snapshot-запросом, без immutable=1."""
    uri = "file:" + quote(str(path.resolve()).replace("\\", "/"), safe="/:") + "?mode=ro"
    records = []
    con = sqlite3.connect(uri, uri=True)
    try:
        # Один statement даёт согласованный snapshot и видит committed WAL.
        rows = con.execute("SELECT idx, metadata FROM steps WHERE metadata IS NOT NULL")
        for idx, raw in rows:
            try:
                metadata = _protobuf_fields(raw)
            except (TypeError, ValueError):
                continue
            ts = next((stamp for stamp in (
                _timestamp(metadata, 1),   # created_at
                _timestamp(metadata, 32),  # started_at
                _timestamp(metadata, 7),   # finished_generating_at
                _timestamp(metadata, 8),   # completed_at
            ) if stamp is not None), None)
            usages = []
            main = _first(metadata, 9, 2)
            if main is not None:
                usages.append(("main", 0, main))
            for retry_index, retry_raw in enumerate(_values(metadata, 28, 2)):
                try:
                    retry = _protobuf_fields(retry_raw)
                except ValueError:
                    continue
                retry_usage = _first(retry, 2, 2)
                if retry_usage is not None:
                    usages.append(("retry", retry_index, retry_usage))
            for kind, retry_index, usage_raw in usages:
                try:
                    usage = _usage(usage_raw)
                except ValueError:
                    continue
                if usage is not None:
                    records.append((ts, idx, kind, retry_index, usage))
    finally:
        con.close()
    return records


def collect_antigravity():
    """Собирает main и retry usage, дедуплицирует по provider response/message id."""
    root = Path(ANTIGRAVITY_CONVERSATIONS)
    if not root.is_dir():
        return {"available": False, "reason": "папка conversations Antigravity не найдена", "records": []}
    try:
        files = sorted(root.glob("*.db"))
    except OSError as e:
        return {"available": False, "reason": f"не удалось прочитать папку: {e}", "records": []}
    if not files:
        return {"available": False, "reason": "conversation DB Antigravity не найдены", "records": []}

    records = []
    seen = {}
    conflicts = 0
    unreadable = 0
    readable = 0
    for path in files:
        try:
            rows = _read_conversation(path)
            readable += 1
        except (OSError, sqlite3.Error):
            unreadable += 1
            continue
        conversation_id = path.stem
        for ts, idx, kind, retry_index, usage in rows:
            key = _dedup_key(usage, conversation_id, idx, kind, retry_index)
            previous = seen.get(key)
            if previous is not None:
                if previous != usage["signature"]:
                    conflicts += 1
                continue
            seen[key] = usage["signature"]
            records.append({
                "ts": ts,
                "model": usage["model"],
                "provider": "antigravity",
                "tokens": usage["tokens"],
                "cost": None,
            })

    reasons = []
    if unreadable:
        reasons.append(f"не прочитано БД: {unreadable}")
    if conflicts:
        reasons.append(f"конфликтующих дублей пропущено: {conflicts}")
    if not records and readable:
        reasons.append("записи model_usage не найдены")
    return {
        "available": readable > 0,
        "reason": "; ".join(reasons) if reasons else ("conversation DB не читаются" if not readable else ""),
        "records": records,
        "conflicts": conflicts,
        "files": readable,
    }

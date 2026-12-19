#!/usr/bin/env python3
"""Локальный веб-интерфейс LLM Bench: python app.py → http://127.0.0.1:8787"""
import json, os, shutil, sys, threading, time, traceback, uuid, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import bench
import verify
import public_bench
import model_catalog
import spend

ROOT = Path(os.environ.get("LLM_BENCH_ROOT", str(Path(__file__).parent))).resolve()
PLATFORM = os.environ.get("LLM_BENCH_PLATFORM", "desktop")
if os.environ.get("LLM_BENCH_DATA_DIR"):
    DATA_DIR = Path(os.environ["LLM_BENCH_DATA_DIR"]).expanduser().resolve()
elif getattr(sys, "frozen", False) and os.name == "nt":
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Orsofey" / "LLM Bench"
else:
    DATA_DIR = ROOT
RESULTS = DATA_DIR / "results"
PORT = int(os.environ.get("LLM_BENCH_PORT", 8787))
RUNS = {}  # id -> {"events": [], "status": "running|done|error", "cancel": Event}
SPEND_CACHE = {"data": None, "at": 0.0}
SPEND_TTL = 60.0  # логи большие — перечитываем не чаще раза в минуту


def spend_report(refresh=False):
    """Отчёт о расходе с коротким кешем: сканирование логов небыстрое."""
    now = time.time()
    if not refresh and SPEND_CACHE["data"] is not None and now - SPEND_CACHE["at"] < SPEND_TTL:
        return SPEND_CACHE["data"]
    data = spend.report(RESULTS)
    SPEND_CACHE["data"] = data
    SPEND_CACHE["at"] = now
    return data


def env_info():
    return {"claude_cli": PLATFORM != "android" and bool(shutil.which("claude")),
            "codex_cli": PLATFORM != "android" and bool(shutil.which("codex")),
            "ffmpeg": bool(bench.FFMPEG and bench.FFPROBE),
            "categories": sorted({t["cat"] for t in bench.TASKS} | {"context"}),
            "tiktoken": bool(verify.builtin_refs()), "platform": PLATFORM,
            "supports_cli": PLATFORM != "android", "version": "1.3.4"}


def check_key(cfg):
    res = {}
    if cfg["provider"] == "auto":
        found, tries = bench.detect(cfg.get("base_url"), cfg.get("key"), cfg.get("model"))
        res["tries"] = tries
        if not found:
            uniq = []
            for t in tries:
                if t["error"] not in uniq:
                    uniq.append(t["error"])
            # один и тот же сбой по всем вариантам — показываем его; разные ответы сервера остаются списком
            error = "Не удалось подобрать протокол" + (f": {uniq[0]}" if len(uniq) == 1 else "")
            return {**res, "ok": False, "error": error}
        res["detected"] = found
        cfg = {**cfg, **found}
    cl = bench.Client(cfg["provider"], cfg.get("base_url"), cfg.get("key"), cfg.get("model"), 64, 60, auth=cfg.get("auth"), retries=0)
    try:
        res["models"] = cl.models()
    except Exception as e:
        res["models_error"] = bench.explain(e, cl.base)
    if cl.proxy_note:
        res["note"] = f"системный прокси {cl.proxy_note} обрывал соединение — запросы к сервису идут напрямую"
    if cfg.get("model") or cfg["provider"] in bench.CLI_PROVIDERS:
        try:
            r = cl.chat("Ответь одним словом: ok", max_tokens=32)
            res.update(ok=True, ping_sec=r.get("sec", 0.0), reply=r["text"][:60], served_model=r["served_model"])
        except Exception as e:
            res.update(ok=False, error=bench.explain(e, cl.base))
    else:
        res["ok"] = "models" in res
    return res


def start_run(cfg):
    rid = uuid.uuid4().hex[:8]
    run = {"events": [], "status": "running", "cancel": threading.Event()}
    RUNS[rid] = run

    def emit(ev):
        ev["t"] = time.time()
        run["events"].append(ev)

    def worker():
        try:
            fn = bench.run_benchmark({**cfg, "out": str(RESULTS)}, emit, run["cancel"])
            run["status"] = "done" if fn else "error"
        except Exception as e:
            emit({"type": "error", "message": str(e)[:400], "error_type": type(e).__name__})
            run["status"] = "error"
            try:
                with (DATA_DIR / "errors.log").open("a", encoding="utf-8") as log:
                    log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
                    log.write(traceback.format_exc())
            except Exception:
                pass

    threading.Thread(target=worker, daemon=True).start()
    return rid


def list_results():
    out = []
    for f in sorted(RESULTS.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(d, dict) or "summary" not in d:
            continue
        out.append({"file": f.name, "label": d.get("label"), "date": d.get("date"), "provider": d.get("provider"),
                    "summary": d.get("summary"), "health": d.get("health"), "tokens": d.get("tokens"),
                    "claimed": d.get("claimed"), "verdict": ((d.get("verify") or {}).get("verdict") or {}).get("level"),
                    "has_fp": bool(((d.get("verify") or {}).get("fingerprint") or {}).get("deltas")),
                    "tasks": {t["id"]: t["score"] for t in d.get("tasks", [])}})
    return out


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _local_only(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        origin = self.headers.get("Origin")
        ok = host in ("127.0.0.1", "localhost") and (not origin or urlparse(origin).hostname in ("127.0.0.1", "localhost"))
        if not ok:
            self._json({"error": "forbidden"}, 403)
        return ok

    def _json(self, data, code=200):
        b = json.dumps(data, ensure_ascii=False).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError):
            pass  # вкладку закрыли или перезагрузили

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if not self._local_only():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path in ("/", "/index.html"):
            b = (ROOT / "web" / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(b)
        elif u.path == "/catalog.js":
            b = (ROOT / "web" / "catalog.js").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(b)
        elif u.path == "/api/env":
            self._json(env_info())
        elif u.path == "/api/run":
            run = RUNS.get(q.get("id"))
            if not run:
                return self._json({"error": "not found"}, 404)
            since = int(q.get("since", 0))
            self._json({"status": run["status"], "events": run["events"][since:], "next": len(run["events"])})
        elif u.path == "/api/results":
            self._json(list_results())
        elif u.path == "/api/spend":
            try:
                self._json(spend_report(refresh=q.get("refresh") == "1"))
            except Exception as e:
                self._json({"error": str(e)[:300]}, 500)
        elif u.path == "/api/catalog":
            self._json(model_catalog.catalog(RESULTS, force=q.get("refresh") == "1"))
        elif u.path == "/api/public/status":
            keys = [k for k in q.get("keys", "").split(",") if k in public_bench.PUBLIC] or public_bench.ORDER
            data = public_bench.status(DATA_DIR / "public_cache")
            data["estimated_tokens"] = public_bench.estimate_tokens(keys, DATA_DIR / "public_cache")
            self._json(data)
        elif u.path == "/api/refs":
            self._json([{k: r.get(k) for k in ("name", "family", "model", "date", "builtin", "deltas", "summary", "tok_per_sec")}
                        for r in verify.load_refs(RESULTS)])
        elif u.path == "/api/result":
            f = RESULTS / Path(q.get("file", "")).name
            self._json(json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"error": "not found"})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._local_only():
            return
        u, body = urlparse(self.path), self._body()
        if u.path == "/api/diagnostics":
            from diagnostics import run
            self._json(run(body))
        elif u.path == "/api/check":
            self._json(check_key(body))
        elif u.path == "/api/run":
            self._json({"id": start_run(body)})
        elif u.path == "/api/cancel":
            run = RUNS.get(body.get("id"))
            if run:
                run["cancel"].set()
            self._json({"ok": bool(run)})
        elif u.path == "/api/catalog/refresh":
            self._json(model_catalog.catalog(RESULTS, aa_key=body.get("aa_key", "").strip(), force=True))
        elif u.path == "/api/public/download":
            keys = [k for k in body.get("keys", []) if k in public_bench.PUBLIC]
            if not keys:
                return self._json({"ok": False, "error": "Выберите хотя бы один публичный бенчмарк"}, 400)
            try:
                data = public_bench.download(keys, DATA_DIR / "public_cache", body.get("hf_token", "").strip(), body.get("arc_api_key", "").strip())
                data.update(ok=True, estimated_tokens=public_bench.estimate_tokens(keys, DATA_DIR / "public_cache"))
                self._json(data)
            except public_bench.PublicDataError as e:
                self._json({"ok": False, "error": str(e)})
        elif u.path == "/api/refs/add":
            f = RESULTS / Path(body.get("file", "")).name
            try:
                run = json.loads(f.read_text(encoding="utf-8"))
                verify.save_ref(RESULTS, run, (body.get("name") or run.get("model") or "эталон").strip())
                self._json({"ok": True})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
        elif u.path == "/api/refs/delete":
            verify.delete_ref(RESULTS, body.get("name", ""))
            self._json({"ok": True})
        elif u.path == "/api/delete":
            f = RESULTS / Path(body.get("file", "")).name
            if f.is_file():
                f.unlink()
            self._json({"ok": True})
        else:
            self._json({"error": "not found"}, 404)


class BenchServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def create_server(port=None):
    """Создаёт локальный сервер; port=0 выбирает свободный порт для нативной оболочки."""
    RESULTS.mkdir(parents=True, exist_ok=True)
    return BenchServer(("127.0.0.1", PORT if port is None else port), H)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    srv = create_server()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    print(f"LLM Bench: {url}  (Ctrl+C — выход)")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

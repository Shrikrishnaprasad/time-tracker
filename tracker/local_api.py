"""
local_api.py – Tiny localhost-only HTTP API for summary.html.

Runs in a daemon thread while the tracker is active. The summary page stays
file://; JS calls this API (CORS enabled) to read/write settings and browse
day history.
"""
from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Optional
from urllib.parse import parse_qs, urlparse

from tracker import config as config_mod

logger = logging.getLogger(__name__)

_server: Optional[HTTPServer] = None
_thread: Optional[threading.Thread] = None

_CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
}


def _day_payload(date_str: str) -> dict:
    """Load one logical day from SQLite and return a summary payload."""
    from tracker import day, notifier, storage

    try:
        d = day.parse_date(date_str)
    except ValueError as exc:
        raise ValueError("invalid date") from exc

    db = storage.Storage()
    try:
        record = db.load_today(d)
        app_counts = db.load_app_usage(d)
        today = day.logical_date(int(config_mod.cfg.get("day_cutoff_hour", 4)))
        target_hours = int(config_mod.cfg.get("target_hours", 8))
        return notifier.build_day_summary(
            date_label=day.format_date(d),
            total_seconds=record.total_active_seconds,
            start_time=record.start_time,
            app_counts=app_counts,
            target_hours=target_hours,
            unproductive={
                "Idle": record.idle_seconds,
                "Break": record.break_seconds,
                "Lunch": record.lunch_seconds,
                "Locked": record.locked_seconds,
                "Sleep": record.sleep_seconds,
            },
            is_today=(d == today),
        )
    finally:
        db.close()


def _days_payload() -> dict:
    from tracker import day, storage

    db = storage.Storage()
    try:
        dates = [day.format_date(d) for d in db.all_dates()]
        today = day.format_date(
            day.logical_date(int(config_mod.cfg.get("day_cutoff_hour", 4)))
        )
        if today not in dates:
            dates.append(today)
            dates.sort()
        return {"dates": dates, "today": today}
    finally:
        db.close()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:  # quiet by default
        logger.debug("local_api: " + fmt, *args)

    def _send(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        for k, v in _CORS.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        for k, v in _CORS.items():
            self.send_header(k, v)
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/config":
            self._send(
                200,
                {
                    "notify_every_hours": int(
                        config_mod.cfg.get("notify_every_hours", 2)
                    ),
                    "target_hours": int(config_mod.cfg.get("target_hours", 8)),
                },
            )
            return

        if path == "/days":
            try:
                self._send(200, _days_payload())
            except Exception as exc:
                logger.exception("local_api /days failed")
                self._send(500, {"error": str(exc)})
            return

        if path == "/day":
            qs = parse_qs(parsed.query)
            date_str = (qs.get("date") or [None])[0]
            if not date_str:
                self._send(400, {"error": "date query param required (YYYY-MM-DD)"})
                return
            try:
                self._send(200, _day_payload(date_str))
            except ValueError as exc:
                self._send(400, {"error": str(exc)})
            except Exception as exc:
                logger.exception("local_api /day failed")
                self._send(500, {"error": str(exc)})
            return

        self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path != "/config":
            self._send(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", 0) or 0)
        try:
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            self._send(400, {"error": "invalid JSON"})
            return

        updates: dict = {}
        if "notify_every_hours" in data:
            try:
                hours = int(data["notify_every_hours"])
            except (TypeError, ValueError):
                self._send(400, {"error": "notify_every_hours must be an integer"})
                return
            if hours < 1 or hours > 8:
                self._send(400, {"error": "notify_every_hours must be 1–8"})
                return
            updates["notify_every_hours"] = hours

        if not updates:
            self._send(400, {"error": "no supported fields"})
            return

        try:
            config_mod.save(updates)
        except Exception as exc:
            logger.exception("Failed to save config via local API")
            self._send(500, {"error": str(exc)})
            return

        self._send(
            200,
            {
                "ok": True,
                "notify_every_hours": int(config_mod.cfg.get("notify_every_hours", 2)),
            },
        )


def start(port: int | None = None) -> bool:
    """Start the localhost API in a daemon thread. Returns True on success."""
    global _server, _thread

    if _thread and _thread.is_alive():
        return True

    port = int(port or config_mod.cfg.get("local_api_port", 18765))
    try:
        # Bind to loopback only — never expose on the LAN
        _server = HTTPServer(("127.0.0.1", port), _Handler)
    except OSError as exc:
        logger.warning("local_api: could not bind 127.0.0.1:%d (%s)", port, exc)
        _server = None
        return False

    _thread = threading.Thread(target=_server.serve_forever, name="local-api", daemon=True)
    _thread.start()
    logger.info("local_api listening on http://127.0.0.1:%d", port)
    return True


def stop() -> None:
    global _server, _thread
    if _server is not None:
        try:
            _server.shutdown()
        except Exception:
            pass
        _server = None
    _thread = None

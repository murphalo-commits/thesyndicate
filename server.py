import os
import json
import time
import threading
from flask import Flask, jsonify, request, send_from_directory

import odds_tracker

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.environ.get("ODDSHUB_DATA_PATH", "/tmp/mobile_data.json")
BUNDLED_DATA_PATH = os.path.join(BASE_DIR, "mobile_data.json")
REFRESH_PIN = os.environ.get("REFRESH_PIN", "").strip()
REFRESH_COOLDOWN_SEC = float(os.environ.get("REFRESH_COOLDOWN_SEC", "10"))

ALLOWED_STATIC_FILES = {
    "index.html",
    "mobile_odds_hub.html",
    "parlay_calculator_mobile.html",
    "manifest.json",
    "icon.png",
    "icon-512.png",
    "apple-touch-icon.png",
}

app = Flask(__name__)

REFRESH_LOCK = threading.Lock()
LAST_REFRESH_TS = 0.0
LATEST_DATA = {
    "updated_at": "",
    "sports_count": 0,
    "matchups_count": 0,
    "outrights_count": 0,
    "arbs_count": 0,
    "props_count": 0,
    "matchups": [],
    "outrights": [],
    "arbs": [],
    "props": [],
}


def _load_initial_data():
    global LATEST_DATA
    for path in (DATA_PATH, BUNDLED_DATA_PATH):
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    parsed = json.load(f)
                if isinstance(parsed, dict) and "matchups" in parsed:
                    LATEST_DATA = parsed
                    print(f"[server] Loaded initial snapshot from {path} ({parsed.get('matchups_count', 0)} matchups)")
                    return
            except Exception as e:
                print(f"[server] Warning: failed to load {path}: {e}")


_load_initial_data()


@app.route("/healthz", methods=["GET"])
def healthz():
    return jsonify({"status": "ok"})


@app.route("/api/config", methods=["GET"])
def api_config():
    resp = jsonify({
        "backend": "cloud_run",
        "pin_required": bool(REFRESH_PIN),
        "updated_at": LATEST_DATA.get("updated_at", ""),
        "matchups_count": LATEST_DATA.get("matchups_count", 0),
        "arbs_count": LATEST_DATA.get("arbs_count", 0),
    })
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/data", methods=["GET"])
@app.route("/mobile_data.json", methods=["GET"])
def api_data():
    resp = jsonify(LATEST_DATA)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/refresh", methods=["POST"])
def api_refresh():
    global LATEST_DATA, LAST_REFRESH_TS

    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        body = {}

    if REFRESH_PIN:
        provided = (request.headers.get("X-Refresh-Pin") or "").strip()
        if not provided:
            provided = str(body.get("pin", "")).strip()
        if provided != REFRESH_PIN:
            return jsonify({
                "ok": False,
                "error": "Invalid or missing Refresh PIN",
                "pin_required": True,
            }), 401

    skip_props = bool(body.get("skip_props", False)) or (
        request.args.get("skip_props", "").lower() in ("1", "true", "yes")
    )

    with REFRESH_LOCK:
        now = time.time()
        if LAST_REFRESH_TS > 0 and (now - LAST_REFRESH_TS) < REFRESH_COOLDOWN_SEC and LATEST_DATA.get("matchups"):
            resp = jsonify({
                "ok": True,
                "cached": True,
                "skip_props": skip_props,
                "duration_sec": 0.0,
                "data": LATEST_DATA,
            })
            resp.headers["Cache-Control"] = "no-store"
            return resp

        t0 = time.time()
        try:
            fresh = odds_tracker.run_refresh(
                write_sheets=True,
                write_sheets_async=True,
                output_path=DATA_PATH,
                skip_props=skip_props,
                existing_props=LATEST_DATA.get("props", []),
            )
            if isinstance(fresh, dict) and "matchups" in fresh:
                LATEST_DATA = fresh
                LAST_REFRESH_TS = time.time()
            elapsed = round(time.time() - t0, 2)
            resp = jsonify({
                "ok": True,
                "cached": False,
                "skip_props": skip_props,
                "duration_sec": elapsed,
                "data": LATEST_DATA,
            })
            resp.headers["Cache-Control"] = "no-store"
            return resp
        except Exception as e:
            print(f"[server] Refresh error: {e}")
            return jsonify({
                "ok": False,
                "error": str(e),
            }), 500


@app.route("/", methods=["GET"])
def root():
    resp = send_from_directory(BASE_DIR, "index.html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/<path:filename>", methods=["GET"])
def static_files(filename):
    if filename in ALLOWED_STATIC_FILES:
        resp = send_from_directory(BASE_DIR, filename)
        if filename.endswith(".html"):
            resp.headers["Cache-Control"] = "no-cache"
        return resp
    return jsonify({"error": "Not found"}), 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    app.run(host="0.0.0.0", port=port, debug=False)

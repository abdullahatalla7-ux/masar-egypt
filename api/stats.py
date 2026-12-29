import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler

REDIS_URL = (os.environ.get("UPSTASH_REDIS_REST_URL") or "").strip().rstrip("/")
REDIS_TOKEN = (os.environ.get("UPSTASH_REDIS_REST_TOKEN") or "").strip()


def egypt_today_key() -> str:
    now_eg = datetime.now(timezone(timedelta(hours=2)))
    return f"bawsala:stats:daily:{now_eg.strftime('%Y-%m-%d')}"


def redis_pipeline(commands):
    if not REDIS_URL or not REDIS_TOKEN:
        return None
    req = urllib.request.Request(
        f"{REDIS_URL}/pipeline",
        data=json.dumps(commands).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {REDIS_TOKEN}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _send_json(handler, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _to_int(val):
    try:
        return int(val or 0)
    except Exception:
        return 0


class handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        if not REDIS_URL or not REDIS_TOKEN:
            _send_json(self, 200, {"ok": False, "message": "not_configured", "likes": {}})
            return
        try:
            res = redis_pipeline([
                ["GET", egypt_today_key()],
                ["GET", "bawsala:stats:total_views"],
                ["HGETALL", "bawsala:likes"],
            ])
            raw_likes = res[2].get("result") if res and len(res) > 2 else []
            likes = {}
            if isinstance(raw_likes, list):
                for i in range(0, len(raw_likes) - 1, 2):
                    likes[str(raw_likes[i])] = max(0, _to_int(raw_likes[i + 1]))
            elif isinstance(raw_likes, dict):
                likes = {str(k): max(0, _to_int(v)) for k, v in raw_likes.items()}

            _send_json(self, 200, {
                "ok": True,
                "today_views": _to_int(res[0].get("result")),
                "total_views": _to_int(res[1].get("result")),
                "likes": likes,
            })
        except Exception:
            _send_json(self, 500, {"ok": False, "message": "redis_error", "likes": {}})

    def do_POST(self):
        if not REDIS_URL or not REDIS_TOKEN:
            _send_json(self, 200, {"ok": False, "message": "not_configured"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(length, 2048)) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")
            event = str(data.get("event") or "").strip()
            uni_id = str(data.get("id") or "").strip()[:48]

            if event == "visit":
                tk = egypt_today_key()
                redis_pipeline([
                    ["INCR", "bawsala:stats:total_views"],
                    ["INCR", tk],
                    ["EXPIRE", tk, 60 * 60 * 24 * 90],
                ])
                _send_json(self, 200, {"ok": True})
            elif event in ("like", "unlike") and uni_id:
                delta = 1 if event == "like" else -1
                res = redis_pipeline([["HINCRBY", "bawsala:likes", uni_id, delta]])
                val = max(0, _to_int(res[0].get("result") if res else 0))
                if delta < 0 and _to_int(res[0].get("result") if res else 0) < 0:
                    redis_pipeline([["HSET", "bawsala:likes", uni_id, 0]])
                _send_json(self, 200, {"ok": True, "id": uni_id, "count": val})
            else:
                _send_json(self, 400, {"ok": False, "message": "invalid_event"})
        except Exception:
            _send_json(self, 500, {"ok": False, "message": "redis_error"})

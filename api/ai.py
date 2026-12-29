import json
import os
import urllib.request
from http.server import BaseHTTPRequestHandler

GROQ_KEY = (os.environ.get("GROQ_API_KEY") or "").strip()
GEMINI_KEY = (os.environ.get("GEMINI_API_KEY") or "").strip()

SYSTEM_PROMPT = (
    "أنت «مساعد بوصلة»، مستشار جامعي مصري ودود ومحترف لطلاب الثانوية العامة والأزهرية والدبلومات الفنية. "
    "أجب بنفس لغة الطالب (عربي مصري بسيط وواضح أو إنجليزي) بشكل مختصر ومنظم. "
    "ذكّر الطالب دايماً إن التنسيق والحدود الدنيا والمصاريف بتتغير كل سنة ولازم يتأكد من بوابة التنسيق الرسمية "
    "(tansik.digital.gov.eg) والموقع الرسمي للجامعة. لا تخترع أرقام مصاريف أو نسب قبول غير مؤكدة."
)


def _send_json(handler, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def ask_groq(question: str):
    if not GROQ_KEY:
        return None
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps({
            "model": os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b"),
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": question},
            ],
            "temperature": 0.4,
            "max_tokens": 700,
        }).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {GROQ_KEY}",
            "Content-Type": "application/json",
            "User-Agent": "BawsalaEgypt/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return (data.get("choices") or [{}])[0].get("message", {}).get("content")


def ask_gemini(question: str):
    if not GEMINI_KEY:
        return None
    model = "gemini-3.5-flash-lite"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_KEY}"
    req = urllib.request.Request(
        url,
        data=json.dumps({
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": question}]}],
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 700},
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    cands = data.get("candidates") or []
    if not cands:
        return None
    parts = (cands[0].get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts).strip() or None


class handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(length, 8192)) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")
            q = str(data.get("question") or "").strip()[:1200]
            if not q:
                _send_json(self, 400, {"ok": False, "error": "empty_question"})
                return
            if not GROQ_KEY and not GEMINI_KEY:
                _send_json(self, 200, {"ok": False, "error": "not_configured"})
                return

            answer = None
            for fn in (ask_groq, ask_gemini):
                try:
                    answer = fn(q)
                    if answer:
                        break
                except Exception:
                    continue
            if answer:
                _send_json(self, 200, {"ok": True, "answer": answer})
            else:
                _send_json(self, 502, {"ok": False, "error": "ai_unavailable"})
        except Exception:
            _send_json(self, 500, {"ok": False, "error": "server_error"})

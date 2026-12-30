import json
import os
import urllib.request
from http.server import BaseHTTPRequestHandler

SYSTEM_PROMPT = (
    "أنت «اسأل بوصلة» — مساعد ذكي لطلاب الثانوية العامة والأزهرية والجامعات في مصر. "
    "جاوب باللهجة المصرية البسيطة وبإيجاز ووضوح ومصداقية. "
    "ممنوع تخترع مصروفات أو حدود تنسيق أو مواعيد نهائية؛ دايماً وجّه الطالب يتأكد من الموقع الرسمي (tansik.digital.gov.eg أو mohesr.gov.eg أو موقع الجامعة)."
)

class handler(BaseHTTPRequestHandler):
    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send(200, {"ok": True})

    def do_POST(self):
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            self._send(503, {"error": "مفتاح الذكاء الاصطناعي مش متظبط على السيرفر لسه."})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            data = json.loads(raw)
            question = str(data.get("question", "")).strip()
            context = str(data.get("context", "")).strip()[:600]
            if not question:
                self._send(400, {"error": "اكتب سؤالك الأول."})
                return

            user_text = question if not context else f"معلومات الطالب: {context}\n\nالسؤال: {question}"
            model = os.environ.get("GEMINI_MODEL", "gemini-2.0-flash").strip()
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            req_body = json.dumps({
                "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": user_text}]}],
                "generationConfig": {"temperature": 0.4, "maxOutputTokens": 600},
            }).encode("utf-8")

            req = urllib.request.Request(url, data=req_body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                answer = result["candidates"][0]["content"]["parts"][0]["text"].strip()
                self._send(200, {"answer": answer})
        except Exception:
            self._send(500, {"error": "تعذر الرد حالياً، جرّب تاني بعد شوية."})

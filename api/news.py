import json
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler


def _send_json(handler, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
    handler.send_header("Cache-Control", "s-maxage=900, stale-while-revalidate=1800")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def fetch_rss_news(query: str, lang: str = "ar", limit: int = 10):
    q = (query or "").strip()
    if lang == "en":
        if not q:
            q = "Egyptian universities higher education admissions"
        hl, gl, ceid = "en-US", "EG", "EG:en"
    else:
        if not q:
            q = "الجامعات المصرية التنسيق التعليم العالي"
        hl, gl, ceid = "ar", "EG", "EG:ar"

    url = (
        f"https://news.google.com/rss/search?"
        f"q={urllib.parse.quote(q)}&hl={hl}&gl={gl}&ceid={ceid}"
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; MasarEgyptBot/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        xml_data = resp.read()

    root = ET.fromstring(xml_data)
    items = []
    for item in root.findall(".//item")[:limit]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        source_el = item.find("source")
        source = (source_el.text or "").strip() if source_el is not None else ""
        if title and link:
            items.append({
                "title": title,
                "link": link,
                "pubDate": pub_date,
                "source": source,
            })
    return items


class handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.end_headers()

    def do_GET(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            q = (qs.get("q", [""])[0] or "").strip()[:120]
            lang = (qs.get("lang", ["ar"])[0] or "ar").strip().lower()
            if lang not in ("ar", "en"):
                lang = "ar"
            items = fetch_rss_news(q, lang=lang, limit=12)
            _send_json(self, 200, {"ok": True, "query": q, "lang": lang, "items": items})
        except Exception:
            _send_json(self, 502, {"ok": False, "items": [], "message": "rss_error"})

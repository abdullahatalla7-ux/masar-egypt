import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler

ADMIN_ID = int(os.environ.get("ASSISTANT_ADMIN_ID", "6432107635"))
OWNER = "abdullahatalla7-ux"
REPOS = {
    "bawsala-app": "رغبتك — تطبيق",
    "masar-egypt": "رغبتك — موقع",
    "batu-exams": "سَنَد (امتحانات)",
    "batu-helper-bot": "بوت LMS",
}
FOLDERS = {
    "root": "",
    "wf": ".github/workflows/",
    "api": "api/",
}


def _clean_filename(fname: str) -> str:
    stem, ext = os.path.splitext(fname.strip())
    stem = re.sub(r"\s*\(\d+\)\s*$", "", stem).strip()
    return f"{stem}{ext}".lower().replace(" ", "_")


def _resolve_filename(msg_obj: dict, default: str = "file.bin") -> str:
    doc = msg_obj.get("document") or {}
    caption = (msg_obj.get("caption") or "").strip()
    if caption and "\n" not in caption and not caption.startswith("/") and len(caption) <= 80:
        cand = os.path.basename(caption.replace("\\", "/"))
        if cand:
            return _clean_filename(cand)
    return _clean_filename(doc.get("file_name", default))


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _tg(method: str, payload: dict) -> dict:
    token = _env("ASSISTANT_BOT_TOKEN")
    if not token:
        return {"ok": False, "error": "missing ASSISTANT_BOT_TOKEN"}
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _tg_download_file(file_id: str) -> tuple[str, bytes]:
    token = _env("ASSISTANT_BOT_TOKEN")
    info = _tg("getFile", {"file_id": file_id})
    if not info.get("ok"):
        raise RuntimeError(f"getFile failed: {info}")
    file_path = info["result"]["file_path"]
    name = os.path.basename(file_path)
    dl_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
    with urllib.request.urlopen(dl_url, timeout=20) as r:
        return name, r.read()


def _gh(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    token = _env("GITHUB_TOKEN")
    url = f"https://api.github.com{path}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "3TA-Assistant-Bot",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=18) as r:
            raw = r.read().decode("utf-8")
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="ignore")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"message": raw[:300]}


def _gh_put_file(repo: str, path: str, content_bytes: bytes, message: str) -> tuple[bool, str]:
    enc_path = urllib.parse.quote(path.lstrip("/"), safe="/")
    status, existing = _gh("GET", f"/repos/{OWNER}/{repo}/contents/{enc_path}")
    sha = existing.get("sha") if status == 200 else None
    payload = {
        "message": message,
        "content": base64.b64encode(content_bytes).decode("ascii"),
        "branch": "main",
    }
    if sha:
        payload["sha"] = sha
    code, res = _gh("PUT", f"/repos/{OWNER}/{repo}/contents/{enc_path}", payload)
    if code in (200, 201):
        url = res.get("content", {}).get("html_url", f"https://github.com/{OWNER}/{repo}")
        return True, url
    return False, res.get("message", f"HTTP {code}")


def _gh_delete_file(repo: str, path: str, message: str) -> tuple[bool, str]:
    enc_path = urllib.parse.quote(path.lstrip("/"), safe="/")
    status, existing = _gh("GET", f"/repos/{OWNER}/{repo}/contents/{enc_path}")
    if status != 200 or not existing.get("sha"):
        return False, f"الملف مش موجود أو تعذر قراءته (HTTP {status})"
    payload = {"message": message, "sha": existing["sha"], "branch": "main"}
    code, res = _gh("DELETE", f"/repos/{OWNER}/{repo}/contents/{enc_path}", payload)
    if code in (200, 204):
        return True, f"تم حذف {repo}/{path.lstrip('/')} بنجاح."
    return False, res.get("message", f"HTTP {code}")


def _sync_build_workflow_zip(new_zip_name: str) -> str:
    """Auto-updates bawsala-app-v*.zip inside bawsala-app/.github/workflows/build_apk.yml."""
    wf_path = ".github/workflows/build_apk.yml"
    code, res = _gh("GET", f"/repos/{OWNER}/bawsala-app/contents/{urllib.parse.quote(wf_path, safe='/')}")
    if code != 200 or not res.get("content"):
        return "\n⚠️ تعذر قراءة build_apk.yml للتحديث التلقائي."
    try:
        wf_text = base64.b64decode(res["content"]).decode("utf-8")
        pattern = re.compile(r"bawsala-app-v[0-9]+(?:\.[0-9]+)*\.zip", re.IGNORECASE)
        if not pattern.search(wf_text):
            return ""
        updated = pattern.sub(new_zip_name, wf_text)
        if updated == wf_text:
            return f"\nℹ️ build_apk.yml بيشاور بالفعل على {new_zip_name}."
        ok, _ = _gh_put_file(
            "bawsala-app",
            wf_path,
            updated.encode("utf-8"),
            f"Auto-bump APK zip to {new_zip_name} via 3TA Assistant",
        )
        if ok:
            return f"\n🤖 اتحدّث build_apk.yml تلقائياً إلى {new_zip_name} — البيلد بدأ!"
        return "\n⚠️ اترفع الملف بس فشل تحديث build_apk.yml تلقائياً."
    except Exception as e:
        return f"\n⚠️ خطأ أثناء تحديث build_apk.yml: {str(e)[:80]}"


def _send_links(chat_id: int) -> None:
    _send(
        chat_id,
        "🔗 روابط مشاريع 3TA السريعة:",
        [
            [{"text": "🧭 موقع رغبتك", "url": "https://bawsala-egypt.vercel.app"}, {"text": "📚 موقع سَنَد", "url": "https://batu-exams.vercel.app"}],
            [{"text": "🎵 تيك توك @raghbatak.app", "url": "https://www.tiktok.com/@raghbatak.app"}, {"text": "📄 سياسة الخصوصية", "url": "https://bawsala-egypt.vercel.app/privacy.html"}],
            [{"text": "⚙️ بيلد APK (Actions)", "url": f"https://github.com/{OWNER}/bawsala-app/actions"}],
            [{"text": "📦 bawsala-app", "url": f"https://github.com/{OWNER}/bawsala-app"}, {"text": "🌐 masar-egypt", "url": f"https://github.com/{OWNER}/masar-egypt"}],
            [{"text": "🧪 batu-exams", "url": f"https://github.com/{OWNER}/batu-exams"}, {"text": "🤖 batu-helper-bot", "url": f"https://github.com/{OWNER}/batu-helper-bot"}],
        ],
    )


def _health_check_all(chat_id: int, edit_mid: int | None = None) -> None:
    targets = [
        ("موقع رغبتك", "https://bawsala-egypt.vercel.app", 8),
        ("سياسة الخصوصية", "https://bawsala-egypt.vercel.app/privacy.html", 8),
        ("موقع سَنَد", "https://batu-exams.vercel.app", 8),
        ("بوابة التنسيق", "https://tansik.digital.gov.eg", 10),
    ]
    lines = ["🩺 فحص صحة كل المواقع الآن:"]
    for label, url, tout in targets:
        t0 = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13)"})
            with urllib.request.urlopen(req, timeout=tout) as r:
                ms = int((time.time() - t0) * 1000)
                if r.status < 400:
                    lines.append(f"✅ {label} — شغال ({ms}ms)")
                else:
                    lines.append(f"⚠️ {label} — رد غير متوقع ({r.status})")
        except urllib.error.HTTPError as e:
            lines.append(f"⚠️ {label} — خطأ خادم ({e.code})")
        except Exception as e:
            msg_low = str(e).lower()
            if "timed out" in msg_low or "timeout" in msg_low:
                lines.append(f"⏳ {label} — بطيئة أو مش بترد دلوقتي")
            elif "ssl" in msg_low or "certificate" in msg_low:
                lines.append(f"⚠️ {label} — مشكلة شهادة أمان SSL")
            else:
                lines.append(f"❌ {label} — تعذّر الاتصال حالياً")
    code, data = _gh("GET", f"/repos/{OWNER}/bawsala-app/actions/runs?per_page=1")
    if code == 200 and data.get("workflow_runs"):
        run = data["workflow_runs"][0]
        raw_st = run.get("conclusion") or run.get("status") or ""
        ar_map = {
            "success": ("✅", "ناجح"),
            "failure": ("❌", "فشل"),
            "cancelled": ("⚠️", "ملغي"),
            "in_progress": ("⏳", "شغال دلوقتي"),
            "queued": ("⏳", "في الانتظار"),
        }
        icon, ar_st = ar_map.get(raw_st, ("ℹ️", raw_st))
        lines.append(f"\n{icon} آخر بيلد APK: {ar_st}")
    lines.append(f"🕒 آخر فحص: {datetime.now(timezone.utc).strftime('%H:%M')} UTC")
    text_out = "\n".join(lines)
    kb = [
        [{"text": "🔄 إعادة الفحص", "callback_data": "act:health_refresh"}],
        [{"text": "↩️ القائمة الرئيسية", "callback_data": "act:menu"}],
    ]
    if edit_mid:
        _tg(
            "editMessageText",
            {
                "chat_id": chat_id,
                "message_id": edit_mid,
                "text": text_out,
                "disable_web_page_preview": True,
                "reply_markup": {"inline_keyboard": kb},
            },
        )
    else:
        _send(chat_id, text_out, kb)


def _notice_manager(chat_id: int) -> None:
    code, res = _gh("GET", f"/repos/{OWNER}/bawsala-app/contents/notice.json")
    current_txt = "لا يوجد تنبيه نشط حالياً."
    if code == 200 and res.get("content"):
        try:
            raw = base64.b64decode(res["content"]).decode("utf-8")
            obj = json.loads(raw)
            t = (obj.get("textAr") or "").strip()
            upd = obj.get("updatedAt") or ""
            if t and obj.get("enabled", True) is not False:
                current_txt = f"التنبيه النشط حالياً:\n«{t}»\nآخر تحديث: {upd}"
        except Exception:
            pass
    _send(
        chat_id,
        f"📢 إدارة تنبيه رغبتك (notice.json)\n\n{current_txt}\n\n• لنشر تنبيه جديد ابعت:\n/notice نص التنبيه هنا\n• لإخفاء التنبيه فوراً ابعت:\n/clear_notice",
        [
            [{"text": "🧹 مسح التنبيه النشط", "callback_data": "act:notice_clear"}],
            [{"text": "↩️ القائمة الرئيسية", "callback_data": "act:menu"}],
        ],
    )


def _clear_notice(chat_id: int) -> None:
    notice = {
        "enabled": False,
        "textAr": "",
        "textEn": "",
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    ok, info = _gh_put_file(
        "bawsala-app",
        "notice.json",
        json.dumps(notice, ensure_ascii=False, indent=2).encode("utf-8"),
        "Clear notice.json via 3TA Assistant",
    )
    if ok:
        _send(chat_id, "🧹 تم إخفاء ومسح التنبيه من رغبتك بنجاح!")
    else:
        _send(chat_id, f"❌ فشل مسح التنبيه: {info}")


def _bawsala_data_stats(chat_id: int) -> None:
    code, res = _gh("GET", f"/repos/{OWNER}/bawsala-app/contents/bawsala_data.json")
    if code != 200:
        _send(chat_id, f"تعذر قراءة bawsala_data.json (HTTP {code})")
        return
    try:
        if res.get("content"):
            raw = base64.b64decode(res["content"]).decode("utf-8")
        elif res.get("download_url"):
            with urllib.request.urlopen(res["download_url"], timeout=15) as r:
                raw = r.read().decode("utf-8")
        else:
            raise RuntimeError("No content")
        d = json.loads(raw)
        unis = d.get("universities") or []
        cats = {}
        for u in unis:
            c = u.get("cat", "other")
            cats[c] = cats.get(c, 0) + 1
        _send(
            chat_id,
            f"📊 إحصائيات بيانات رغبتك:\n"
            f"• الإصدار: v{d.get('version', '?')}\n"
            f"• آخر تحديث: {d.get('updated_at', '-')}\n"
            f"• إجمالي الجامعات: {len(unis)}\n"
            f"  - حكومية: {cats.get('public', 0)}\n"
            f"  - أهلية: {cats.get('national', 0)}\n"
            f"  - خاصة: {cats.get('private', 0)}\n"
            f"  - تكنولوجية: {cats.get('tech', 0)}",
        )
    except Exception as e:
        _send(chat_id, f"❌ خطأ في تحليل البيانات: {str(e)[:140]}")


def _rerun_last_build(chat_id: int) -> None:
    code, data = _gh("GET", f"/repos/{OWNER}/bawsala-app/actions/runs?per_page=1")
    if code != 200 or not data.get("workflow_runs"):
        _send(chat_id, f"تعذر جلب آخر بيلد (HTTP {code})")
        return
    run = data["workflow_runs"][0]
    rid = run["id"]
    rc, rres = _gh("POST", f"/repos/{OWNER}/bawsala-app/actions/runs/{rid}/rerun")
    if rc in (200, 201, 204):
        _send(chat_id, f"🔄 تمت إعادة تشغيل آخر بيلد بنجاح!\n{run.get('html_url', '')}")
    else:
        _send(chat_id, f"❌ تعذر إعادة التشغيل (HTTP {rc}): {rres.get('message', '')}")


def _post_menu(chat_id: int) -> None:
    _send(
        chat_id,
        "✍️ اختار نوع البوست عشان أكتبهولك جاهز نسخ ولصق بالعامية المصرية (+ تعليق مثبّت):",
        [
            [{"text": "🧭 موقع رغبتك (بوست الخميس)", "callback_data": "act:post_bawsala"}],
            [{"text": "🚀 إعلان إطلاق APK رغبتك", "callback_data": "act:post_apk"}],
            [{"text": "📚 بوست منصة سَنَد", "callback_data": "act:post_sanad"}],
            [{"text": "↩️ القائمة الرئيسية", "callback_data": "act:menu"}],
        ],
    )


def _send(chat_id: int, text: str, buttons: list | None = None) -> None:
    payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": buttons}
    _tg("sendMessage", payload)


def _main_menu(chat_id: int) -> None:
    _send(
        chat_id,
        "مركز قيادة 3TA (v2) — جاهز لتنفيذ أوامرك.\n\n"
        "• ابعت أي ملف (من غير ضغط!) وهقترحلك المشروع والاسم الصح تلقائياً.\n"
        "• ابعت /notice نص التنبيه لنشر تنبيه في رغبتك فوراً.\n"
        "• أو كلمني عادي في أي فكرة أو كابشن:",
        [
            [{"text": "🩺 فحص صحة كل المواقع", "callback_data": "act:health"}],
            [{"text": "🔎 حالة آخر بيلد", "callback_data": "act:build"}, {"text": "🔄 إعادة تشغيل بيلد", "callback_data": "act:rerun_build"}],
            [{"text": "📦 حالة الـ 4 مشاريع", "callback_data": "act:status"}, {"text": "🔗 روابط سريعة", "callback_data": "act:links"}],
            [{"text": "📢 إدارة التنبيه", "callback_data": "act:notice_mgr"}, {"text": "📊 بيانات رغبتك", "callback_data": "act:data_stats"}],
            [{"text": "📰 المواقع الرسمية", "callback_data": "act:news"}, {"text": "✍️ بوست تسويق", "callback_data": "act:post_menu"}],
            [{"text": "🗑️ حذف ملف من ريبو", "callback_data": "act:del_help"}],
        ],
    )


def _check_build(chat_id: int) -> None:
    code, data = _gh("GET", f"/repos/{OWNER}/bawsala-app/actions/runs?per_page=1")
    if code != 200 or not data.get("workflow_runs"):
        _send(chat_id, f"تعذر قراءة Actions (HTTP {code}). تأكد من صلاحية Actions في GITHUB_TOKEN.")
        return
    run = data["workflow_runs"][0]
    status = run.get("status")
    conclusion = run.get("conclusion")
    title = run.get("display_title") or run.get("name", "build")
    url = run.get("html_url", "")
    if status != "completed":
        _send(chat_id, f"⏳ البيلد شغال دلوقتي:\n{title}\n{url}")
        return
    if conclusion == "success":
        _send(chat_id, f"✅ آخر بيلد طلع أخضر!\n{title}\n{url}")
        return
    jobs_code, jobs_data = _gh("GET", f"/repos/{OWNER}/bawsala-app/actions/runs/{run['id']}/jobs")
    failed_step = "غير محدد"
    if jobs_code == 200:
        for job in jobs_data.get("jobs", []):
            for st in job.get("steps", []):
                if st.get("conclusion") == "failure":
                    failed_step = f"{job.get('name', 'job')} → {st.get('name', 'step')}"
                    break
    _send(
        chat_id,
        f"❌ آخر بيلد فشل ({conclusion})\n"
        f"• العنوان: {title}\n"
        f"• الخطوة اللي وقعت: {failed_step}\n"
        f"• الرابط: {url}",
    )


def _check_status(chat_id: int) -> None:
    lines = ["📦 حالة مشاريع 3TA:"]
    for repo, label in REPOS.items():
        code, data = _gh("GET", f"/repos/{OWNER}/{repo}/commits?per_page=1")
        if code == 200 and isinstance(data, list) and data:
            msg = data[0]["commit"]["message"].splitlines()[0][:55]
            lines.append(f"• {label} ({repo}):\n  {msg}")
        else:
            lines.append(f"• {label} ({repo}): خطأ {code}")
    _send(chat_id, "\n".join(lines))


def _check_official_portals(chat_id: int) -> None:
    portals = [
        ("بوابة التنسيق", "https://tansik.digital.gov.eg"),
        ("وزارة التعليم العالي", "https://mohesr.gov.eg/"),
    ]
    lines = ["📰 حالة المواقع الرسمية:"]
    for label, url in portals:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                lines.append(f"✅ {label}: شغال (HTTP {r.status})")
        except Exception as e:
            lines.append(f"⚠️ {label}: {str(e)[:60]}")
    lines.append("\nلنشر تنبيه سريع للطلاب ابعت:\n/notice نص التنبيه هنا")
    _send(chat_id, "\n".join(lines))


def _publish_notice(chat_id: int, text: str) -> None:
    notice = {
        "enabled": True,
        "textAr": text.strip(),
        "textEn": "",
        "link": "https://tansik.digital.gov.eg",
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    ok, info = _gh_put_file(
        "bawsala-app",
        "notice.json",
        json.dumps(notice, ensure_ascii=False, indent=2).encode("utf-8"),
        "Update notice.json via 3TA Assistant",
    )
    if ok:
        _send(chat_id, f"✅ تم نشر التنبيه في رغبتك!\n«{text.strip()}»\n{info}")
    else:
        _send(chat_id, f"❌ فشل تحديث notice.json: {info}")


def _ask_gemini(prompt: str) -> str:
    key = _env("GEMINI_API_KEY")
    if not key:
        return "GEMINI_API_KEY مش متضاف على Vercel."
    system_prompt = (
        "أنت المساعد الشخصي 3TA Assistant. رد بالعامية المصرية المحترمة، البسيطة، والواقعية. "
        "ممنوع تماماً: الألفاظ السوقية أو المستفزة (زي 'يا صايع' أو 'اضغط على نفسك')، والمبالغات أو الوعود الكدابة (زي 'هتقفل وأنت حاطط رجل على رجل')، وذكر أرقام إصدارات داخلية (زي v6.0) في بوستات الطلاب. "
        "في أي بوست عام: استخدم التوقيع Built by 3TA فقط ولا تذكر أي اسم شخصي أو إيميل أو رقم. "
        "وبخصوص مشروع رغبتك (@raghbatak.app): استخدم دايماً كلمة «موقع رغبتك» وليس «تطبيق» طالما لسه ما اتنشرش رسمي على المتاجر."
    )
    body = {
        "contents": [{"parts": [{"text": f"{system_prompt}\n\nالطلب: {prompt}"}]}],
    }
    preferred = _env("GEMINI_MODEL")
    models = [
        m for m in [preferred, "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.5-flash-lite", "gemini-2.0-flash"] if m
    ]
    seen = set()
    last_err = ""
    for model in models:
        if model in seen:
            continue
        seen.add(model)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=18) as r:
                res = json.loads(r.read().decode("utf-8"))
                return res["candidates"][0]["content"]["parts"][0]["text"][:3500]
        except Exception as e:
            last_err = str(e)[:120]
    return f"تعذر الرد حالياً: {last_err}"


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if qs.get("setup") == ["1"]:
            host = self.headers.get("Host", "")
            hook_url = f"https://{host}/api/assistant"
            res = _tg("setWebhook", {"url": hook_url})
            self._reply(200, {"webhook": hook_url, "telegram": res})
            return
        self._reply(200, {"ok": True, "service": "3TA Assistant Bot v2"})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            update = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            self._reply(200, {"ok": True})
            return

        try:
            self._handle_update(update)
        except Exception as e:
            try:
                _send(ADMIN_ID, f"⚠️ خطأ غير متوقع في البوت:\n{str(e)[:200]}")
            except Exception:
                pass
        self._reply(200, {"ok": True})

    def _handle_update(self, update: dict) -> None:
        # Callback buttons
        if "callback_query" in update:
            cq = update["callback_query"]
            uid = cq.get("from", {}).get("id")
            if uid != ADMIN_ID:
                return
            _tg("answerCallbackQuery", {"callback_query_id": cq["id"]})
            chat_id = cq["message"]["chat"]["id"]
            data = cq.get("data", "")

            if data == "act:cancel":
                _send(chat_id, "تم الإلغاء.")
            elif data == "act:health":
                _health_check_all(chat_id)
            elif data == "act:health_refresh":
                _health_check_all(chat_id, edit_mid=cq["message"]["message_id"])
            elif data == "act:build":
                _check_build(chat_id)
            elif data == "act:status":
                _check_status(chat_id)
            elif data == "act:news":
                _check_official_portals(chat_id)
            elif data == "act:menu":
                _main_menu(chat_id)
            elif data == "act:links":
                _send_links(chat_id)
            elif data == "act:notice_mgr":
                _notice_manager(chat_id)
            elif data == "act:notice_clear":
                _clear_notice(chat_id)
            elif data == "act:data_stats":
                _bawsala_data_stats(chat_id)
            elif data == "act:rerun_build":
                _rerun_last_build(chat_id)
            elif data == "act:post_menu":
                _post_menu(chat_id)
            elif data == "act:post_bawsala":
                _send(
                    chat_id,
                    _ask_gemini(
                        "اكتب بوست الخميس بالعامية المصرية لموقع رغبتك (مش تطبيق — الموقع شغال الآن!). "
                        "وضّح بصراحة إننا منزلين الموقع بدري قبل موسم التنسيق عشان طالب 3 ثانوي يدخل يجرّبه ويعرف أوراقه ومصاريف الكليات ومحاكي الـ 75 رغبة وPDF مجاني بهدوء قبل ما التقديم يبدأ. "
                        "خلّي البوست منظّم في سطور قصيرة ومحترمة. رجّع قسمين فقط جاهزين للنسخ: (1) البوست (2) التعليق المثبّت وحط الرابط في سطر لوحده: https://bawsala-egypt.vercel.app "
                        "توقيع: Built by 3TA — @raghbatak.app. بدون مقدمات."
                    ),
                )
            elif data == "act:post_apk":
                _send(
                    chat_id,
                    _ask_gemini(
                        "اكتب بوست إطلاق قصير وحماسي بالعامية المصرية لإعلان إن تطبيق رغبتك للأندرويد (APK) نزل أخيراً رسمياً، بجانب الموقع https://bawsala-egypt.vercel.app. "
                        "وضّح المزايا الأساسية بسرعة (التوزيع الجغرافي أ/ب/ج، مصاريف الجامعات، أوراق التقديم، محاكي 75 رغبة وPDF مجاني أوفلاين). "
                        "رجّع قسمين فقط: (1) البوست (2) التعليق المثبّت. توقيع: Built by 3TA — @raghbatak.app."
                    ),
                )
            elif data == "act:post_sanad":
                _send(
                    chat_id,
                    _ask_gemini(
                        "اكتب بوست قصير، محترم، وعملي بالعامية المصرية لطلاب جامعة برج العرب التكنولوجية (BATU) عن منصة «سَنَد». "
                        "المزايا الحقيقية بالضبط (من غير مبالغة أو اختراع): جدول الفاينال، كويزات تفاعلية بـ AI، فلاش كاردز 3D للمراجعة، حاسبة GPA، تايمر بومودورو مع سجل ساعات مذاكرتك، وملاحظات سريعة تقدر تسجلها بالصوت وتضغط زرار يلخصها أو يشرحها بـ AI. "
                        "ممنوع: أرقام إصدارات زي v6.0، أو ألفاظ زي 'صايع'، أو وعود زي 'هتقفل بسهولة'. "
                        "خلّي البوست منظّم في سطور قصيرة ومريحة للعين، وفي الآخر التوقيع Built by 3TA. "
                        "رجّع قسمين فقط جاهزين للنسخ: (1) البوست (2) التعليق المثبّت وحط الرابط في سطر لوحده: https://batu-exams.vercel.app. بدون مقدمات."
                    ),
                )
            elif data == "act:del_help":
                _send(
                    chat_id,
                    "🗑️ لحذف أي ملف مكرر أو قديم من ريبو ابعت الأمر ده:\n/del اسم_الريبو مسار_الملف\n\nمثال:\n/del masar-egypt api/assistant (1).py",
                )
            elif data.startswith("repo:"):
                repo = data.split(":", 1)[1]
                reply_to = cq["message"].get("reply_to_message")
                if not reply_to or "document" not in reply_to:
                    _send(chat_id, "ابعت الملف الأول عشان أرفعه!")
                else:
                    fname = _resolve_filename(reply_to, "file")
                    _tg(
                        "editMessageText",
                        {
                            "chat_id": chat_id,
                            "message_id": cq["message"]["message_id"],
                            "text": f"📦 المشروع: {repo}\n📄 الملف: {fname}\nاختار مكان الرفع:",
                            "reply_markup": {
                                "inline_keyboard": [
                                    [{"text": "📁 الصفحة الرئيسية (root)", "callback_data": f"fd:{repo}:root"}],
                                    [{"text": "⚙️ .github/workflows/", "callback_data": f"fd:{repo}:wf"}],
                                    [{"text": "🔌 api/", "callback_data": f"fd:{repo}:api"}],
                                    [{"text": "❌ إلغاء", "callback_data": "act:cancel"}],
                                ]
                            },
                        },
                    )
            elif data.startswith("fd:"):
                _, repo, folder_key = data.split(":", 2)
                reply_to = cq["message"].get("reply_to_message")
                if not reply_to or "document" not in reply_to:
                    _send(chat_id, "لم أجد الملف الأصلي، ابعته تاني!")
                else:
                    fname = _resolve_filename(reply_to, "file.bin")
                    prefix = FOLDERS.get(folder_key, "")
                    low = fname.lower()
                    name_btns = []
                    if folder_key == "root" and low.endswith(".html") and low != "index.html":
                        name_btns.append([{"text": "🌟 رفع باسم index.html", "callback_data": f"nm:{repo}:{folder_key}:idx"}])
                    if folder_key == "api" and low.endswith(".py"):
                        if repo == "masar-egypt" and low != "assistant.py":
                            name_btns.append([{"text": "🤖 رفع باسم assistant.py", "callback_data": f"nm:{repo}:{folder_key}:asst"}])
                        if repo == "batu-exams" and low != "ai.py":
                            name_btns.append([{"text": "🧠 رفع باسم ai.py", "callback_data": f"nm:{repo}:{folder_key}:ai"}])
                        if repo == "batu-helper-bot" and low != "webhook.py":
                            name_btns.append([{"text": "🤖 رفع باسم webhook.py", "callback_data": f"nm:{repo}:{folder_key}:wh"}])
                    name_btns.append([{"text": f"📄 نفس الاسم ({fname})", "callback_data": f"nm:{repo}:{folder_key}:orig"}])
                    name_btns.append([{"text": "❌ إلغاء", "callback_data": "act:cancel"}])
                    _tg(
                        "editMessageText",
                        {
                            "chat_id": chat_id,
                            "message_id": cq["message"]["message_id"],
                            "text": (
                                f"📦 المشروع: {repo}\n"
                                f"📁 المجلد: {prefix or '(root)'}\n"
                                f"اختار اسم الملف اللي هيترفع بيه:\n\n"
                                f"(ولاسم مخصص تاني، ابعت الملف واكتب الاسم في الوصف تحتيه)"
                            ),
                            "reply_markup": {"inline_keyboard": name_btns},
                        },
                    )
            elif data.startswith("nm:"):
                _, repo, folder_key, mode = data.split(":", 3)
                reply_to = cq["message"].get("reply_to_message")
                if not reply_to or "document" not in reply_to:
                    _send(chat_id, "لم أجد الملف الأصلي، ابعته تاني!")
                else:
                    orig_fname = _resolve_filename(reply_to, "file.bin")
                    mode_map = {"idx": "index.html", "asst": "assistant.py", "ai": "ai.py", "wh": "webhook.py"}
                    final_fname = mode_map.get(mode, orig_fname)
                    prefix = FOLDERS.get(folder_key, "")
                    target_path = f"{prefix}{final_fname}"
                    _tg(
                        "editMessageText",
                        {
                            "chat_id": chat_id,
                            "message_id": cq["message"]["message_id"],
                            "text": (
                                f"⚠️ تأكيد الرفع النهائي؟\n\n"
                                f"• المشروع: {repo}\n"
                                f"• المسار الكامل: {target_path}\n\n"
                                f"اضغط تأكيد عشان يترفع فوراً فوق الملف القديم لو موجود."
                            ),
                            "reply_markup": {
                                "inline_keyboard": [
                                    [{"text": "✅ تأكيد الرفع الآن", "callback_data": f"cf:{repo}:{folder_key}:{mode}"}],
                                    [{"text": "❌ إلغاء", "callback_data": "act:cancel"}],
                                ]
                            },
                        },
                    )
            elif data.startswith("cf:") or data.startswith("do:"):
                parts = data.split(":")
                repo = parts[1]
                folder_key = parts[2]
                mode = parts[3] if len(parts) > 3 else "orig"
                reply_to = cq["message"].get("reply_to_message")
                if not reply_to or "document" not in reply_to:
                    _send(chat_id, "لم أجد الملف الأصلي، ابعته تاني!")
                else:
                    doc = reply_to["document"]
                    orig_fname = _resolve_filename(reply_to, "file.bin")
                    mode_map = {"idx": "index.html", "asst": "assistant.py", "ai": "ai.py", "wh": "webhook.py"}
                    fname = mode_map.get(mode, orig_fname)
                    prefix = FOLDERS.get(folder_key, "")
                    target_path = f"{prefix}{fname}"
                    try:
                        _, raw_bytes = _tg_download_file(doc["file_id"])
                        ok, info = _gh_put_file(repo, target_path, raw_bytes, f"Upload {target_path} via 3TA Assistant")
                        if ok:
                            auto_msg = ""
                            if repo == "bawsala-app" and folder_key == "root" and re.match(r"^bawsala-app-v[0-9]+(?:\.[0-9]+)*\.zip$", fname, re.IGNORECASE):
                                auto_msg = _sync_build_workflow_zip(fname)
                            extra = "\n\nاستنى دقيقتين واضغط «حالة آخر بيلد» لمتابعة النتيجة!" if repo == "bawsala-app" else ""
                            _send(chat_id, f"✅ اترفع بنجاح!\n• {repo}/{target_path}\n{info}{auto_msg}{extra}")
                        else:
                            _send(chat_id, f"❌ فشل الرفع: {info}")
                    except Exception as e:
                        _send(chat_id, f"❌ خطأ أثناء التحميل/الرفع: {str(e)[:180]}")
            return

        # Messages
        msg = update.get("message") or {}
        uid = msg.get("from", {}).get("id")
        if uid != ADMIN_ID:
            return
        chat_id = msg["chat"]["id"]

        # File upload -> show inline repo buttons
        if "document" in msg:
            fname = _resolve_filename(msg, "file")
            suggested = ""
            low = fname.lower()
            if "bawsala-app" in low or low in ("build_apk.yml", "bawsala_data.json", "notice.json"):
                suggested = "\n💡 مقترح: bawsala-app"
            elif low in ("index.html", "manifest.json", "sw.js", "ask.py") or "assistant" in low or "raghbatak" in low:
                suggested = "\n💡 مقترح: masar-egypt"
            elif "sanad" in low or low == "ai.py":
                suggested = "\n💡 مقترح: batu-exams"
            elif "webhook" in low:
                suggested = "\n💡 مقترح: batu-helper-bot"
            zip_note = ""
            if low.endswith(".zip") and not re.match(r"^bawsala-app-v[0-9]+(?:\.[0-9]+)*\.zip$", low):
                zip_note = "\n\n⚠️ ده ملف مضغوط (.zip) — لو جواه index.html أو ملف .py، ابعته مش مضغوط عشان تظهرلك أزرار إعادة التسمية التلقائية!"
            buttons = [[{"text": f"{label} ({repo})", "callback_data": f"repo:{repo}"}] for repo, label in REPOS.items()]
            buttons.append([{"text": "❌ إلغاء", "callback_data": "act:cancel"}])
            _tg(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": f"استلمت الملف: `{fname}`{suggested}{zip_note}\nاختار المشروع اللي عاوز ترفعه فيه:",
                    "reply_to_message_id": msg["message_id"],
                    "reply_markup": {"inline_keyboard": buttons},
                },
            )
            return

        text = (msg.get("text") or "").strip()
        if not text:
            return
        if text in ("/start", "/menu", "قائمة"):
            _main_menu(chat_id)
        elif text.startswith("/notice "):
            _publish_notice(chat_id, text[len("/notice "):])
        elif text == "/clear_notice":
            _clear_notice(chat_id)
        elif text.startswith("/del "):
            parts = text[len("/del "):].strip().split(" ", 1)
            if len(parts) != 2 or parts[0] not in REPOS:
                _send(chat_id, "الصيغة الصح:\n/del masar-egypt api/assistant (1).py")
            else:
                ok, info = _gh_delete_file(parts[0], parts[1].strip(), f"Delete {parts[1].strip()} via 3TA Assistant")
                _send(chat_id, f"✅ {info}" if ok else f"❌ {info}")
        elif text in ("/status", "الحالة"):
            _check_status(chat_id)
        elif text in ("/health", "صحة"):
            _health_check_all(chat_id)
        elif text in ("/build", "البيلد"):
            _check_build(chat_id)
        elif text in ("/news", "الأخبار"):
            _check_official_portals(chat_id)
        else:
            _send(chat_id, _ask_gemini(text))

    def _reply(self, code: int, body: dict):
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
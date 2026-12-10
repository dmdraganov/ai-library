#!/usr/bin/env python3
"""Разбор сохранённого HTML для аудита сайта на 152-ФЗ.

Находит то, что при чтении разметки глазами теряется чаще всего:
преднажатые чекбоксы, скрытые поля форм, сторонние счётчики и пиксели,
подставленные через инлайновый скрипт, ссылки на политику и согласия,
формулировки «продолжая пользоваться сайтом».

Только стандартная библиотека — работает везде, где есть python3.

    python3 analyze_page.py page.html [ещё.html ...] [--json out.json]

Вывод — Markdown в stdout; --json дополнительно сохраняет структуру
для дальнейшей обработки.
"""

import argparse
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

# Сервисы, юрисдикция которых определяет наличие трансграничной передачи.
FOREIGN_SERVICES = {
    "google-analytics.com": "Google Analytics",
    "googletagmanager.com": "Google Tag Manager",
    "analytics.google.com": "Google Analytics 4",
    "doubleclick.net": "Google DoubleClick",
    "googlesyndication.com": "Google AdSense",
    "googleadservices.com": "Google Ads",
    "google.com/recaptcha": "Google reCAPTCHA",
    "gstatic.com/recaptcha": "Google reCAPTCHA",
    "fonts.googleapis.com": "Google Fonts (передаёт IP)",
    "fonts.gstatic.com": "Google Fonts (передаёт IP)",
    "firebaseio.com": "Firebase",
    "firebase.google.com": "Firebase",
    "facebook.net": "Meta Pixel",
    "facebook.com/tr": "Meta Pixel",
    "connect.facebook.net": "Meta Pixel",
    "hotjar.com": "Hotjar",
    "intercom.io": "Intercom",
    "intercomcdn.com": "Intercom",
    "mailchimp.com": "Mailchimp",
    "list-manage.com": "Mailchimp",
    "amplitude.com": "Amplitude",
    "mixpanel.com": "Mixpanel",
    "segment.com": "Segment",
    "ads-twitter.com": "Twitter Pixel",
    "analytics.tiktok.com": "TikTok Pixel",
    "licdn.com": "LinkedIn Insight",
    "hubspot.com": "HubSpot",
    "hs-scripts.com": "HubSpot",
    "typeform.com": "Typeform",
    "airtable.com": "Airtable",
    "notion.so": "Notion",
    "docs.google.com/forms": "Google Forms",
    "zapier.com": "Zapier",
    "salesforce.com": "Salesforce",
    "youtube.com/embed": "YouTube (cookie, если не nocookie)",
    "cloudflareinsights.com": "Cloudflare Analytics",
    "jsdelivr.net": "jsDelivr CDN",
    "unpkg.com": "unpkg CDN",
    "cdnjs.cloudflare.com": "cdnjs",
    "bootstrapcdn.com": "BootstrapCDN",
    "jquery.com": "jQuery CDN",
}

RU_SERVICES = {
    "mc.yandex.ru": "Яндекс.Метрика",
    "yandex.ru/metrika": "Яндекс.Метрика",
    "an.yandex.ru": "Яндекс.Директ",
    "yandex.ru": "Яндекс",
    "vk.com": "VK",
    "top-fwz1.mail.ru": "Top.Mail.Ru",
    "top.mail.ru": "Top.Mail.Ru",
    "jivosite.com": "Jivo",
    "jivo.ru": "Jivo",
    "bitrix24.ru": "Bitrix24",
    "amocrm.ru": "amoCRM",
    "roistat.com": "Roistat",
    "calltouch.ru": "Calltouch",
    "tildacdn.com": "Tilda",
    "tilda.cc": "Tilda",
    "smartcaptcha.yandexcloud.net": "Яндекс SmartCaptcha",
    "envybox.io": "Envybox",
    "sendpulse.com": "SendPulse",
    "unisender.com": "UniSender",
}

# Инлайновые вставки счётчиков — в src их не видно.
INLINE_TRACKERS = [
    (r"\bym\s*\(", "Яндекс.Метрика (инлайн)", "ru"),
    (r"yaCounter\d+", "Яндекс.Метрика (инлайн)", "ru"),
    (r"\bgtag\s*\(", "Google gtag", "foreign"),
    (r"dataLayer\s*(=|\.push)", "Google Tag Manager (dataLayer)", "foreign"),
    (r"\bfbq\s*\(", "Meta Pixel (инлайн)", "foreign"),
    (r"_tmr\s*(\.|\[)", "Top.Mail.Ru (инлайн)", "ru"),
    (r"VK\.Retargeting", "VK Retargeting", "ru"),
    (r"\bhj\s*\(", "Hotjar (инлайн)", "foreign"),
    (r"Intercom\s*\(", "Intercom (инлайн)", "foreign"),
]

POLICY_HINTS = ["политик", "конфиденциал", "персональн", "privacy", "policy", "обработк"]
CONSENT_HINTS = ["соглас", "consent"]
COOKIE_HINTS = ["cookie", "куки", "кук"]
OFFER_HINTS = ["оферт", "пользовательск", "соглашени", "terms", "услови"]

# Формулировки, которые пытаются заменить собой согласие.
IMPLIED_CONSENT_PATTERNS = [
    r"продолжа[яйе][^.<]{0,60}(пользоват|использова|наход|остава)",
    r"использу[яйе][^.<]{0,60}(сайт|ресурс|сервис)[^.<]{0,60}соглаша",
    r"нажима[яйе][^.<]{0,80}(соглаша|принима|даёте соглас|даете соглас)",
    r"отправля[яйе][^.<]{0,80}(соглаша|принима|даёте соглас|даете соглас)",
    r"остава[яйе]сь[^.<]{0,60}сайт",
]


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms = []
        self.links = []
        self.externals = []
        self.inline_scripts = []
        self.cookie_nodes = []
        self.text_chunks = []
        self._form_stack = []
        self._in_script = False
        self._script_buf = []
        self._in_label = False
        self._label_buf = []
        self._pending_inputs = []
        self._in_a = False
        self._a_href = ""
        self._a_buf = []
        self._skip_text = 0

    # --- helpers ---
    @staticmethod
    def _attr(attrs, name):
        for k, v in attrs:
            if k.lower() == name:
                return v if v is not None else ""
        return None

    @staticmethod
    def _has(attrs, name):
        return any(k.lower() == name for k, v in attrs)

    def _record_external(self, url, kind):
        if not url:
            return
        low = url.lower()
        if low.startswith(("data:", "javascript:", "#", "mailto:", "tel:")):
            return
        host = urlparse(url if "//" in url else "//" + url).netloc.lower()
        if not host:
            return  # относительный путь — свой домен
        host = host.split("@")[-1].split(":")[0]
        self.externals.append({"url": url, "host": host, "kind": kind})

    def _looks_like_cookie_node(self, attrs):
        blob = " ".join(
            (v or "") for k, v in attrs if k.lower() in ("class", "id", "data-name", "role")
        ).lower()
        return any(h in blob for h in ("cookie", "cookies", "cook"))

    # --- tags ---
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()

        if tag == "form":
            self._form_stack.append(
                {
                    "action": self._attr(attrs, "action") or "",
                    "method": (self._attr(attrs, "method") or "get").lower(),
                    "id": self._attr(attrs, "id") or "",
                    "class": self._attr(attrs, "class") or "",
                    "fields": [],
                    "checkboxes": [],
                }
            )

        elif tag in ("input", "select", "textarea"):
            ftype = (self._attr(attrs, "type") or ("text" if tag == "input" else tag)).lower()
            field = {
                "tag": tag,
                "type": ftype,
                "name": self._attr(attrs, "name") or "",
                "id": self._attr(attrs, "id") or "",
                "placeholder": self._attr(attrs, "placeholder") or "",
                "required": self._has(attrs, "required"),
                "value": self._attr(attrs, "value") or "",
            }
            if ftype == "checkbox":
                field["checked"] = self._has(attrs, "checked")
                field["label"] = ""
                target = self._form_stack[-1]["checkboxes"] if self._form_stack else None
                if target is None:
                    self.forms.append(
                        {
                            "action": "(вне <form>)",
                            "method": "",
                            "id": "",
                            "class": "",
                            "fields": [],
                            "checkboxes": [field],
                        }
                    )
                else:
                    target.append(field)
                self._pending_inputs.append(field)
            elif self._form_stack:
                self._form_stack[-1]["fields"].append(field)
            else:
                self.forms.append(
                    {
                        "action": "(вне <form>)",
                        "method": "",
                        "id": "",
                        "class": "",
                        "fields": [field],
                        "checkboxes": [],
                    }
                )

        elif tag == "label":
            self._in_label = True
            self._label_buf = []

        elif tag == "a":
            self._in_a = True
            self._a_href = self._attr(attrs, "href") or ""
            self._a_buf = []

        elif tag == "script":
            self._in_script = True
            self._script_buf = []
            self._record_external(self._attr(attrs, "src"), "script")

        elif tag in ("iframe", "img", "link", "embed", "source"):
            src = self._attr(attrs, "src") or self._attr(attrs, "href")
            self._record_external(src, tag)

        elif tag in ("style", "noscript"):
            self._skip_text += 1

        if tag in ("div", "section", "aside", "dialog") and self._looks_like_cookie_node(attrs):
            self.cookie_nodes.append(
                {"tag": tag, "class": self._attr(attrs, "class") or "", "id": self._attr(attrs, "id") or ""}
            )

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "form" and self._form_stack:
            self.forms.append(self._form_stack.pop())
        elif tag == "label":
            text = " ".join("".join(self._label_buf).split())
            for f in self._pending_inputs:
                if not f.get("label"):
                    f["label"] = text
            self._pending_inputs = []
            self._in_label = False
        elif tag == "a" and self._in_a:
            self.links.append({"href": self._a_href, "text": " ".join("".join(self._a_buf).split())})
            self._in_a = False
        elif tag == "script" and self._in_script:
            self.inline_scripts.append("".join(self._script_buf))
            self._in_script = False
        elif tag in ("style", "noscript") and self._skip_text:
            self._skip_text -= 1

    def handle_data(self, data):
        if self._in_script:
            self._script_buf.append(data)
            return
        if self._skip_text:
            return
        if self._in_label:
            self._label_buf.append(data)
        if self._in_a:
            self._a_buf.append(data)
        self.text_chunks.append(data)


def classify_host(host, url=""):
    probe = (url or host).lower()
    for key, name in RU_SERVICES.items():
        if key in probe:
            return "ru", name
    for key, name in FOREIGN_SERVICES.items():
        if key in probe:
            return "foreign", name
    if host.endswith((".ru", ".su", ".рф")):
        return "ru", ""
    return "unknown", ""


def classify_link(href, text):
    blob = (href + " " + text).lower()
    kinds = []
    if any(h in blob for h in COOKIE_HINTS):
        kinds.append("cookie")
    if any(h in blob for h in CONSENT_HINTS):
        kinds.append("согласие")
    if any(h in blob for h in POLICY_HINTS):
        kinds.append("политика")
    if any(h in blob for h in OFFER_HINTS):
        kinds.append("оферта/соглашение")
    return kinds


def analyze(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8", "cp1251", "latin-1"):
        try:
            html = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        html = raw.decode("utf-8", errors="replace")

    p = PageParser()
    p.feed(html)

    text = " ".join(" ".join(p.text_chunks).split())
    low_text = text.lower()

    # Внешние ресурсы, свёрнутые по хосту.
    ext = {}
    for e in p.externals:
        verdict, name = classify_host(e["host"], e["url"])
        rec = ext.setdefault(e["host"], {"host": e["host"], "jurisdiction": verdict, "service": name, "kinds": set()})
        rec["kinds"].add(e["kind"])
    externals = [
        {**v, "kinds": sorted(v["kinds"])}
        for v in sorted(ext.values(), key=lambda r: (r["jurisdiction"] != "foreign", r["host"]))
    ]

    joined_scripts = "\n".join(p.inline_scripts)
    inline_found = []
    for pattern, name, verdict in INLINE_TRACKERS:
        if re.search(pattern, joined_scripts):
            inline_found.append({"service": name, "jurisdiction": verdict})

    implied = []
    for pattern in IMPLIED_CONSENT_PATTERNS:
        for m in re.finditer(pattern, low_text):
            start = max(0, m.start() - 15)
            implied.append(text[start : m.end() + 90].strip())
    implied = list(dict.fromkeys(implied))[:5]

    doc_links = []
    seen = set()
    for l in p.links:
        kinds = classify_link(l["href"], l["text"])
        if kinds and (l["href"], l["text"]) not in seen:
            seen.add((l["href"], l["text"]))
            doc_links.append({**l, "kinds": kinds})

    cookie_mentioned = any(h in low_text for h in COOKIE_HINTS)

    forms = [f for f in p.forms if f["fields"] or f["checkboxes"]]
    for f in forms:
        action = f.get("action") or ""
        host = urlparse(action if "//" in action else "//" + action).netloc.lower().split("@")[-1].split(":")[0]
        if host:
            verdict, name = classify_host(host, action)
            f["action_host"] = host
            f["action_jurisdiction"] = verdict
            f["action_service"] = name
        else:
            f["action_host"] = ""
            f["action_jurisdiction"] = "self"
            f["action_service"] = ""

    return {
        "file": str(path),
        "forms": forms,
        "external_resources": externals,
        "inline_trackers": inline_found,
        "document_links": doc_links,
        "implied_consent_phrases": implied,
        "cookie_banner_nodes": p.cookie_nodes,
        "cookie_mentioned_in_text": cookie_mentioned,
    }


def render(result):
    out = []
    a = out.append
    a(f"## {result['file']}\n")

    forms = result["forms"]
    a(f"### Формы сбора данных: {len(forms)}\n")
    if not forms:
        a("_Форм не найдено. Проверь, не подгружаются ли они скриптом — тогда нужен снимок DOM из браузера, а не исходник._\n")
    for i, f in enumerate(forms, 1):
        a(f"**Форма {i}** — action=`{f['action'] or '(пусто)'}` method=`{f['method']}` id=`{f['id']}`\n")
        if f.get("action_jurisdiction") == "foreign":
            svc = f.get("action_service") or f.get("action_host")
            a(f"> ❌ Данные из формы уходят на зарубежный хост **{svc}** (`{f['action_host']}`) — первичный сбор вне РФ, ч. 5 ст. 18; санкция по ч. 8 ст. 13.11 — 1–6 млн руб.\n")
        elif f.get("action_jurisdiction") == "unknown" and f.get("action_host"):
            a(f"> ❓ Данные уходят на внешний хост `{f['action_host']}` — определи юрисдикцию и место хранения (ч. 5 ст. 18).\n")
        if f["fields"]:
            a("| Поле | Тип | Обязательное | Placeholder |")
            a("|---|---|---|---|")
            for fl in f["fields"]:
                if fl["type"] in ("submit", "button", "image", "reset"):
                    continue
                mark = " ⚠️ скрытое" if fl["type"] == "hidden" else ""
                a(f"| `{fl['name'] or fl['id'] or '—'}`{mark} | {fl['type']} | {'да' if fl['required'] else 'нет'} | {fl['placeholder'][:40]} |")
            a("")
        if f["checkboxes"]:
            a("Чекбоксы:\n")
            for cb in f["checkboxes"]:
                flag = " **❌ ПРЕДНАЖАТ (`checked`) — нарушение ст. 9 ч. 1**" if cb.get("checked") else ""
                label = cb.get("label") or "(подпись не найдена в <label>)"
                a(f"- `{cb['name'] or cb['id'] or '—'}` — {label[:150]}{flag}")
            a("")
        else:
            a("_Чекбоксов в форме нет — проверь, как вообще получается согласие._\n")

    ext = result["external_resources"]
    foreign = [e for e in ext if e["jurisdiction"] == "foreign"]
    a(f"### Сторонние ресурсы: {len(ext)} хостов, из них зарубежных — {len(foreign)}\n")
    if ext:
        a("| Хост | Юрисдикция | Сервис | Тип |")
        a("|---|---|---|---|")
        for e in ext:
            mark = {"foreign": "🌍 зарубежный", "ru": "🇷🇺 РФ", "unknown": "❓ уточнить"}[e["jurisdiction"]]
            a(f"| `{e['host']}` | {mark} | {e['service'] or '—'} | {', '.join(e['kinds'])} |")
        a("")
    if foreign:
        a("> Каждый зарубежный получатель — основание проверить ст. 12 (уведомление о трансграничной передаче) и ч. 5 ст. 18 (локализация при сборе).\n")

    if result["inline_trackers"]:
        a("### Счётчики, вставленные инлайновым скриптом\n")
        for t in result["inline_trackers"]:
            mark = {"foreign": "🌍", "ru": "🇷🇺"}.get(t["jurisdiction"], "❓")
            a(f"- {mark} {t['service']}")
        a("")

    if result["document_links"]:
        a("### Ссылки на документы\n")
        for l in result["document_links"]:
            a(f"- [{', '.join(l['kinds'])}] «{l['text'][:80] or '(без текста)'}» → `{l['href']}`")
        a("")
    else:
        a("### Ссылки на документы\n\n_Ссылок на политику или согласие не найдено — проверь ст. 18.1 ч. 2._\n")

    if result["implied_consent_phrases"]:
        a("### ❌ Формулировки «подразумеваемого согласия»\n")
        a("Молчание и бездействие согласием не являются (ст. 9 ч. 1). Найдено:\n")
        for s in result["implied_consent_phrases"]:
            a(f"- «…{s}…»")
        a("")

    a("### Cookie\n")
    if result["cookie_banner_nodes"]:
        a(f"Найдены узлы, похожие на cookie-баннер: {len(result['cookie_banner_nodes'])}.")
        for n in result["cookie_banner_nodes"][:5]:
            a(f"- `<{n['tag']} class=\"{n['class'][:60]}\" id=\"{n['id'][:40]}\">`")
    elif result["cookie_mentioned_in_text"]:
        a("Cookie упоминаются в тексте, но баннер в разметке не найден.")
    else:
        a("Ни баннера, ни упоминаний cookie в разметке нет.")
    a("\n_Запускаются ли трекеры до согласия — из статичного HTML не видно. Нужен просмотр сетевых запросов в браузере._\n")

    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description="Разбор HTML для аудита на 152-ФЗ")
    ap.add_argument("files", nargs="+", help="сохранённые HTML-файлы")
    ap.add_argument("--json", dest="json_out", help="сохранить результат в JSON")
    args = ap.parse_args()

    results = []
    for f in args.files:
        if not Path(f).exists():
            print(f"Файл не найден: {f}", file=sys.stderr)
            continue
        r = analyze(f)
        results.append(r)
        print(render(r))
        print("\n---\n")

    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"JSON сохранён: {args.json_out}", file=sys.stderr)


if __name__ == "__main__":
    main()

import html
import json
import os
import re
import smtplib
import time
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from urllib.parse import quote

import feedparser
import requests
from bs4 import BeautifulSoup

# ---------------- настройки ----------------
MAX_AGE_DAYS = 30          # сколько дней вообще собираем в news.json
FRESH_DAYS = 7             # свежие новости для еженедельного дайджеста
ARCHIVE_DAYS = 30          # архив новостей по конкурентам (ровно 30 дней)
REQUEST_DELAY = 0.5
MAX_ITEMS_PER_FEED = 25
MAX_PAGE_FETCH = 45
LLM_MAX_ITEMS = 28

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

# Российские отраслевые источники через Google News site:
INDUSTRY_SOURCES = [
    ("Unipack.ru", "site:unipack.ru гибкая упаковка OR пленка OR полиэтилен"),
    ("Полимеры & Пак", "site:polymerbranch.com гибкая упаковка OR полиэтилен"),
    ("Plastinfo", "site:plastinfo.ru гибкая упаковка OR пленка OR полиэтилен"),
    ("Маркет Репорт", "site:mrc.ru полиэтилен OR пленка OR упаковка"),
    ("RosUpack", "site:rosupack.com упаковка OR пленка"),
    ("Коммерсантъ", "site:kommersant.ru гибкая упаковка OR полиэтилен OR упаковка"),
    ("РБК", "site:rbc.ru гибкая упаковка OR полиэтилен OR упаковка"),
]

INDUSTRY_KEYWORDS = [
    "гибкая упаковка полиэтилен",
    "полиэтиленовая пленка производство",
    "многослойная пленка упаковка",
    "экструзионная ламинация упаковка",
    "производство пластиковой упаковки",
    "переработка полиэтилена упаковка",
    "flexible packaging polyethylene",
    "barrier film packaging recycling",
]

GENERIC_COMPANY_RULES = {
    "Мир упаковки": {
        "require": r'(?i)(ООО\s*[«"]?Мир упаковки|mirupak\.ru|ИНН\s*2538079234|Мир упаковки[^.]{0,50}(компания|производств|завод|выручк|директор|фабрика))',
        "exclude": r'(?i)(выставк|форум|конкурс|премия|мир упаковки[^.]{0,20}202[0-9])',
    },
    "Контрольный пакет": {
        "require": r'(?i)(ООО\s*[«"]?Контрольный пакет|cpok\.ru|ИНН\s*273054051|Контрольный пакет[^.]{0,50}(упаков|производств|компания|завод))',
        "exclude": r'(?i)(акци[йя]|акций|контрольный пакет акций)',
    },
    "Бора": {
        "require": r'(?i)(ООО\s*[«"]?Бора|bora-kirov\.ru|ИНН\s*4346055628|Бора[^.]{0,50}(Киров|упаков|типограф|полиграф|производств))',
        "exclude": r'(?i)(ветер|бора ветер|борная кислота)',
    },
    "Орфей": {
        "require": r'(?i)(ООО\s*[«"]?Орфей|orfey\.ru|ИНН\s*2636031417|Орфей[^.]{0,50}(упаков|полиграф|типограф|Ставропол|производств))',
        "exclude": r'(?i)(театр|опера|миф|концерт|музык)',
    },
    "НТЛ": {
        "require": r'(?i)(ООО\s*[«"]?НТЛ|ntlpacking\.ru|ИНН\s*7804470190|НТЛ[^.]{0,50}(упаков|пленк|Санкт-Петербург|производств))',
        "exclude": r'(?i)(тендер|лаборатор|анализ)',
    },
    "ТИКО": {
        "require": r'(?i)(ООО\s*[«"]?ТИКО|tikoplastic\.com|ИНН\s*5214007595|ТИКО[^.]{0,50}(пластик|упаков|производств))',
        "exclude": r'(?i)(детск|игрушк|конструктор|грамматик)',
    },
    "ФСК": {
        "require": r'(?i)(Флексо-Сервис|flexo-service\.ru|ИНН\s*7704822088|ООО\s*[«"]?ФСК[«"]?[^.]{0,50}(упаков|флекс|пленк))',
        "exclude": r'(?i)(строительств|ЖК|банк|дом)',
    },
    "Полипак": {
        "require": r'(?i)(ООО\s*[«"]?Полипак|poliupak\.ru|ИНН\s*5036155751|Полипак[^.]{0,50}(упаков|пленк|производств))',
        "exclude": r'(?i)(медиц|труб)',
    },
}

INDUSTRY_RE = re.compile(
    r"(упаков|плёнк|пленк|полимер|полиэтилен|флекс|ламинац|экструз|барьер|"
    r"рециклинг|переработк|пластик|компаунд|BOPP|CPP|PE\b|LDPE|HDPE|"
    r"flexible|polyethylene|film|laminate|barrier|recycl|packaging|poly)",
    re.IGNORECASE,
)

COMPETITOR_CONTEXT_RE = re.compile(
    r"(упаков|плёнк|пленк|полимер|полиэтилен|флекс|ламинац|экструз|пластик|"
    r"производств|завод|фабрик|выручк|прибыл|инвест|модерниз|запуск|лини[яи]|"
    r"эколог|рециклинг|директор|компания|холдинг|сделк)",
    re.IGNORECASE,
)

NOISE_RE = re.compile(
    r"(футбол|хоккей|баскетбол|олимпиад|матч|турнир|концерт|премьер|кино|сериал|"
    r"гороскоп|погода|ДТП|пожар|криминал|убий|политик.*выбор|"
    r"sports?|football|movie|celebrity|weather)",
    re.IGNORECASE,
)

THEME_RULES = [
    ("Сырьё и материалы", re.compile(r"(полиэтилен|сырь|гранул|смол|BOPP|CPP|LDPE|HDPE|PE\b|полимер|компаунд|цен[аы] на|маржинальн)", re.I)),
    ("Экология и регулирование", re.compile(r"(рециклинг|переработк|эколог|запрет|регулир|РЭО|утилизац|сбор|пошлин|сертификац|стандарт|ISO|EPR|recycl|sustainab|regulation)", re.I)),
    ("Технологии и оборудование", re.compile(r"(экструз|ламинац|печат|флексограф|машин|лини[яи]|оборудован|технолог|завод|производств|модерниз|запуск)", re.I)),
    ("Рынок и финансы", re.compile(r"(выручк|прибыл|инвест|сделк|покупк|продаж|акци[яи]|кредит|банк|экспорт|импорт|рынок|дол[яи]|рост|снижен)", re.I)),
]

TITLE_SUFFIX_RE = re.compile(r"\s+[-–—]\s+[^-–—]{2,45}$")


def clean_text(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def clean_title(title: str) -> str:
    t = clean_text(title)
    return TITLE_SUFFIX_RE.sub("", t).strip()


def norm_text(s: str) -> str:
    return re.sub(r"[^\w\s]", "", (s or "").lower()).strip()


def is_same_as_title(text: str, title: str) -> bool:
    if not text:
        return True
    nt, tt = norm_text(text), norm_text(title)
    if not nt or not tt:
        return True
    if nt == tt or nt in tt or tt in nt:
        return True
    tw = set(tt.split())
    nw = set(nt.split())
    if tw and nw and len(tw & nw) / len(tw) >= 0.8:
        return True
    return False


def classify_theme(text: str) -> str:
    for name, rx in THEME_RULES:
        if rx.search(text):
            return name
    return "Общие новости отрасли"


def google_news_url(query: str) -> str:
    return f"https://news.google.com/rss/search?q={quote(query)}&hl=ru&gl=RU&ceid=RU:ru"


def resolve_url(url: str) -> str:
    if not url or "news.google.com" not in url:
        return url
    try:
        r = requests.get(url, headers=HEADERS, timeout=10, allow_redirects=True)
        if "news.google.com" not in r.url:
            return r.url
        soup = BeautifulSoup(r.text, "html.parser")
        el = soup.find(attrs={"data-n-au": True})
        if el:
            val = html.unescape(el["data-n-au"])
            if val.startswith("http") and "news.google.com" not in val:
                return val
        meta = soup.find("meta", attrs={"property": "og:url"})
        if meta and meta.get("content") and "news.google.com" not in meta["content"]:
            return meta["content"]
        for a in soup.find_all("a", href=True):
            href = html.unescape(a["href"])
            if href.startswith("http") and "google.com" not in href:
                return href
    except Exception:
        pass
    return url


def fetch_page_lead(url: str, title: str) -> str:
    if not url:
        return ""
    try:
        r = requests.get(url, headers=HEADERS, timeout=8, allow_redirects=True)
        if r.status_code >= 400:
            return ""
        soup = BeautifulSoup(r.text, "html.parser")
        candidates = []
        for key, val in [("property", "og:description"), ("name", "description"), ("name", "twitter:description")]:
            tag = soup.find("meta", attrs={key: val})
            if tag and tag.get("content"):
                candidates.append(tag["content"])
        for p in soup.find_all("p")[:10]:
            txt = clean_text(p.get_text(" "))
            if len(txt) >= 55:
                candidates.append(txt)
        for c in candidates:
            c = clean_text(c)
            if len(c) >= 45 and not is_same_as_title(c, title):
                return c[:360].rsplit(" ", 1)[0] + ("…" if len(c) > 360 else "")
    except Exception:
        pass
    return ""


def extract_summary(entry, title: str) -> str:
    raw_parts = []
    if entry.get("summary"):
        raw_parts.append(entry.get("summary"))
    if entry.get("description"):
        raw_parts.append(entry.get("description"))
    if entry.get("content"):
        for c in entry.get("content"):
            if isinstance(c, dict) and c.get("value"):
                raw_parts.append(c["value"])
    raw = " ".join(raw_parts)
    s = clean_text(raw)
    if title:
        s = re.sub(re.escape(title), "", s, flags=re.I).strip(" -–—|:")
    s = re.sub(r"https?://\S+", "", s).strip()
    s = re.sub(r"^(Источник|Source)\s*[:\-]?\s*", "", s, flags=re.I).strip()
    if len(s) < 40 or is_same_as_title(s, title):
        return ""
    return s[:340].rsplit(" ", 1)[0] + ("…" if len(s) > 340 else "")


def company_allowed(text: str, company: str, holding: str = "") -> bool:
    if not company:
        return True
    rule = GENERIC_COMPANY_RULES.get(company)
    if rule:
        if rule.get("exclude") and re.search(rule["exclude"], text):
            return False
        if rule.get("require"):
            return bool(re.search(rule["require"], text))
    name_low = company.lower()
    text_low = text.lower()
    if name_low in text_low:
        return True
    if holding and holding.lower() in text_low and len(company) >= 5:
        return True
    return False


def fetch_feed(url, source_label, category, query="", company_name=None, holding=None):
    items = []
    try:
        feed = feedparser.parse(url)
        for entry in feed.entries[:MAX_ITEMS_PER_FEED]:
            title = clean_title(entry.get("title", ""))
            if not title:
                continue
            summary = extract_summary(entry, title)
            combined = f"{title} {summary}"

            if NOISE_RE.search(combined):
                continue

            if category == "competitor":
                if not company_allowed(combined, company_name, holding):
                    continue
                if not COMPETITOR_CONTEXT_RE.search(combined):
                    continue
            else:
                if not INDUSTRY_RE.search(combined):
                    continue

            published = entry.get("published_parsed") or entry.get("updated_parsed")
            if published:
                dt = datetime(*published[:6], tzinfo=timezone.utc)
            else:
                dt = datetime.now(timezone.utc)

            age_days = (datetime.now(timezone.utc) - dt).days
            if age_days > MAX_AGE_DAYS:
                continue

            link = entry.get("link", "")
            if "news.google.com" in link:
                link = resolve_url(link)

            items.append({
                "title": title,
                "summary": summary,
                "link": link,
                "source": source_label,
                "published": dt.isoformat(),
                "published_human": dt.strftime("%d.%m.%Y"),
                "is_fresh": age_days <= FRESH_DAYS,
                "category": category,
                "theme": classify_theme(combined),
                "company": company_name or "",
                "holding": holding or "",
                "query": query,
                "ai_written": False,
            })
    except Exception as e:
        print(f"[!] Ошибка загрузки {url}: {e}")
    return items


def dedupe(items):
    seen_links, seen_titles, out = set(), set(), []
    for it in sorted(items, key=lambda x: x["published"], reverse=True):
        link = it["link"]
        nt = norm_text(it["title"])[:90]
        if link and link in seen_links:
            continue
        if nt and nt in seen_titles:
            continue
        seen_links.add(link)
        seen_titles.add(nt)
        out.append(it)
    return out


def enrich_leads(items):
    fetched = 0
    for it in items:
        if "news.google.com" in it.get("link", ""):
            it["link"] = resolve_url(it["link"])
        if it.get("summary"):
            continue
        if fetched >= MAX_PAGE_FETCH:
            break
        lead = fetch_page_lead(it["link"], it["title"])
        if lead:
            it["summary"] = lead
        fetched += 1
    return items


def update_competitor_archive(all_items):
    """Ведёт archive.json по конкурентам ровно за 30 дней."""
    archive_path = "archive.json"
    archive_items = []
    if os.path.exists(archive_path):
        try:
            with open(archive_path, "r", encoding="utf-8") as f:
                old_arch = json.load(f)
                archive_items = old_arch.get("items", [])
        except Exception:
            archive_items = []

    new_comp_items = [x for x in all_items if x["category"] == "competitor"]
    merged_arch = new_comp_items + archive_items

    seen_links, seen_titles, final_arch = set(), set(), []
    now = datetime.now(timezone.utc)
    for it in sorted(merged_arch, key=lambda x: x.get("published", ""), reverse=True):
        link = it.get("link", "")
        nt = norm_text(it.get("title", ""))[:90]
        if link and link in seen_links:
            continue
        if nt and nt in seen_titles:
            continue
        try:
            dt = datetime.fromisoformat(it["published"])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if (now - dt).days > ARCHIVE_DAYS:
                continue
        except Exception:
            pass
        seen_links.add(link)
        seen_titles.add(nt)
        final_arch.append(it)

    with open(archive_path, "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": now.isoformat(),
            "updated_human": now.strftime("%d.%m.%Y %H:%M UTC"),
            "archive_days": ARCHIVE_DAYS,
            "total": len(final_arch),
            "items": final_arch,
        }, f, ensure_ascii=False, indent=2)

    print(f"[i] Архив по конкурентам (30 дней): {len(final_arch)} новостей")
    return final_arch


# ---------------- LLM (Groq) ----------------

def clean_json_response(content: str):
    if not content:
        return None
    content = content.strip()
    content = re.sub(r"^```(?:json)?\s*", "", content, flags=re.I | re.S)
    content = re.sub(r"\s*```$", "", content, flags=re.S)
    m = re.search(r"\{.*\}", content, re.S)
    if not m:
        return None
    raw = m.group(0)
    try:
        return json.loads(raw)
    except Exception:
        raw_fixed = re.sub(r",\s*([}\]])", r"\1", raw)
        try:
            return json.loads(raw_fixed)
        except Exception:
            return None


def build_prompt(market_items, comp_items):
    payload = {
        "market": [
            {
                "id": i,
                "title": it["title"],
                "lead": it.get("summary", ""),
                "source": it["source"],
                "date": it["published_human"],
                "theme": it.get("theme", ""),
            }
            for i, it in enumerate(market_items[:16])
        ],
        "competitors": [
            {
                "id": i,
                "title": it["title"],
                "lead": it.get("summary", ""),
                "source": it["source"],
                "date": it["published_human"],
                "company": it.get("company", ""),
                "holding": it.get("holding", ""),
            }
            for i, it in enumerate(comp_items[:16])
        ],
    }

    return f"""Ты главный редактор делового журнала о рынке гибкой упаковки из полиэтилена (PE) в России.
Сформируй структурированный дайджест на русском языке строго в формате JSON.

На входе два блока новостей: market (рынок и технологии) и competitors (конкуренты).
Верни JSON строго такой структуры:
{{
  "lead": "1-2 предложения — главный вывод недели.",
  "market_summary": "Связный обзор рынка на 3-5 предложений: сырьё, цены, технологии, регулирование.",
  "competitor_summary": "Связный обзор активности конкурентов на 3-5 предложений: кто что запустил, инвестировал, как меняется расстановка сил.",
  "market_bullets": ["3-4 коротких тезиса по рынку"],
  "competitor_bullets": ["3-4 коротких тезиса по конкурентам"],
  "items": [{{"id": 0, "summary": "1-2 предложения: суть новости. НЕ повторяй заголовок дословно."}}]
}}

Правила:
- НЕ придумывай цифры, даты, названия и факты, которых нет в заголовке или лиде.
- Если данных мало — напиши 1 аккуратное предложение на основе заголовка, без домыслов.
- Пиши деловым, ясным языком, без воды.
- В items верни summary для каждого переданного id (и market, и competitors).

Новости:
{json.dumps(payload, ensure_ascii=False)}
"""


def call_groq(prompt: str):
    api_key = (os.getenv("GROQ_API_KEY") or "").strip()
    if not api_key:
        print("[i] GROQ_API_KEY не задан")
        return None, None

    url = "https://api.groq.com/openai/v1/chat/completions"
    models = ["openai/gpt-oss-120b", "llama-3.3-70b-versatile"]

    for model in models:
        try:
            print(f"[i] Запрос к Groq: {model}")
            r = requests.post(
                url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "Ты главный редактор делового журнала. Отвечай только валидным JSON."},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.2,
                    "response_format": {"type": "json_object"},
                },
                timeout=60,
            )
            if r.status_code == 200:
                content = r.json()["choices"][0]["message"]["content"]
                parsed = clean_json_response(content)
                if parsed and isinstance(parsed.get("items"), list):
                    print(f"[+] Groq ответил успешно: {model}")
                    return parsed, f"groq:{model}"
                print(f"[!] Groq {model} вернул невалидный JSON")
            else:
                print(f"[!] Groq {model} HTTP {r.status_code}: {r.text[:200]}")
        except Exception as e:
            print(f"[!] Ошибка Groq {model}: {e}")
    return None, None


# ---------------- Email ----------------

def build_email_html(result, digest, top_competitors):
    market_items = [x for x in result["items"] if x["category"] == "market" and x["is_fresh"]][:7]
    comp_items = [x for x in result["items"] if x["category"] == "competitor" and x["is_fresh"]][:8]

    def card_html(it):
        badge = "Рынок" if it["category"] == "market" else "Конкурент"
        color = "#6044C4" if it["category"] == "market" else "#FC6732"
        summary = f'<div style="font-size:13px;color:#333;margin:5px 0 9px;">{html.escape(it.get("summary", ""))}</div>' if it.get("summary") else ""
        ai_mark = '<span style="display:inline-block;margin-left:6px;font-size:10px;font-weight:700;text-transform:uppercase;padding:2px 6px;background:#7C9AFC;color:#17162b;">AI</span>' if it.get("ai_written") else ""
        return f"""
        <div style="background:#fff;border:1px solid #dde3f5;border-left:3px solid #7C9AFC;padding:14px 16px;margin-bottom:10px;">
          <h3 style="margin:0 0 6px;font-size:15px;line-height:1.4;font-weight:700;">
            <a href="{html.escape(it['link'])}" style="color:#17162b;text-decoration:none;">{html.escape(it['title'])}</a>
          </h3>
          {summary}
          <div style="font-size:11px;color:#63677e;display:flex;gap:7px;flex-wrap:wrap;">
            <span style="display:inline-block;padding:1px 7px;font-size:10px;font-weight:700;text-transform:uppercase;color:#fff;background:{color};">{badge}</span>
            <span>{html.escape(it['source'])}</span>
            <span>{html.escape(it['published_human'])}</span>
            {ai_mark}
          </div>
        </div>
        """

    market_cards = "".join(card_html(it) for it in market_items)
    comp_cards = "".join(card_html(it) for it in comp_items)

    top_rows = ""
    for c in top_competitors[:5]:
        rev = c.get("revenue_latest")
        if rev is None:
            continue
        top_rows += f"""
        <tr>
          <td style="padding:7px 0;border-bottom:1px solid #eef1fa;font-size:13px;">{html.escape(c['name'])}</td>
          <td style="padding:7px 0;border-bottom:1px solid #eef1fa;font-size:13px;text-align:right;">{rev:,.0f} млн ₽</td>
        </tr>
        """

    market_bullets = "".join(f"<li>{html.escape(b)}</li>" for b in digest.get("market_bullets", []))
    comp_bullets = "".join(f"<li>{html.escape(b)}</li>" for b in digest.get("competitor_bullets", []))

    lead = html.escape(digest.get("lead", ""))
    market_summary = html.escape(digest.get("market_summary", ""))
    comp_summary = html.escape(digest.get("competitor_summary", ""))

    ai_stamp = (
        f'<span style="display:inline-block;margin-left:8px;font-size:10px;font-weight:700;text-transform:uppercase;padding:2px 7px;background:#6044C4;color:#ffffff;">AI · {html.escape(digest.get("model", "groq"))}</span>'
        if digest.get("ai_generated")
        else '<span style="display:inline-block;margin-left:8px;font-size:10px;font-weight:700;text-transform:uppercase;padding:2px 7px;background:#7C9AFC;color:#17162b;">без AI</span>'
    )

    return f"""<!DOCTYPE html>
<html lang="ru">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f4f6fb;font-family:'Wix Madefor Display',Arial,Helvetica,sans-serif;color:#17162b;">
<div style="max-width:680px;margin:0 auto;padding:20px 16px;">
  <div style="text-align:center;border-bottom:3px double #6044C4;padding-bottom:10px;margin-bottom:16px;">
    <div style="font-size:26px;font-weight:800;letter-spacing:-0.5px;color:#6044C4;">PE PACKAGING <span style="color:#FC6732;">DIGEST</span></div>
    <div style="font-size:11px;text-transform:uppercase;letter-spacing:1.5px;color:#63677e;margin-top:4px;">Мониторинг рынка гибкой упаковки и конкурентов</div>
    <div style="font-size:11px;color:#63677e;margin-top:6px;">Выпуск: {html.escape(result['period_from'])} — {html.escape(result['period_to'])}</div>
  </div>

  <div style="background:linear-gradient(90deg,rgba(124,154,252,0.16),#ffffff 65%);border-left:6px solid #FC6732;border-top:1px solid #dde3f5;border-right:1px solid #dde3f5;border-bottom:1px solid #dde3f5;padding:18px 20px;margin-bottom:18px;">
    <div style="font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:1.2px;color:#FC6732;margin-bottom:6px;">Главное за неделю {ai_stamp}</div>
    <p style="margin:0;font-size:20px;font-weight:700;line-height:1.38;">{lead}</p>
  </div>

  <div style="background:#fff;border:1px solid #dde3f5;border-left:4px solid #6044C4;padding:16px 18px;margin-bottom:16px;">
    <div style="font-size:18px;font-weight:800;margin:0 0 8px;padding-bottom:5px;border-bottom:2px solid #7C9AFC;color:#6044C4;">Рынок и технологии</div>
    <p style="font-size:14px;margin:0 0 8px;">{market_summary}</p>
    <ul style="margin:0;padding-left:18px;font-size:13px;">{market_bullets}</ul>
  </div>
  {market_cards}

  <div style="background:#fff;border:1px solid #dde3f5;border-left:4px solid #6044C4;padding:16px 18px;margin-bottom:16px;">
    <div style="font-size:18px;font-weight:800;margin:0 0 8px;padding-bottom:5px;border-bottom:2px solid #7C9AFC;color:#6044C4;">Конкуренты</div>
    <p style="font-size:14px;margin:0 0 8px;">{comp_summary}</p>
    <ul style="margin:0;padding-left:18px;font-size:13px;">{comp_bullets}</ul>
  </div>
  {comp_cards}

  <div style="background:#fff;border:1px solid #dde3f5;padding:16px 18px;margin-bottom:16px;">
    <div style="font-size:16px;font-weight:800;margin:0 0 8px;padding-bottom:5px;border-bottom:2px solid #7C9AFC;color:#6044C4;">ТОП-5 по выручке</div>
    <table style="width:100%;border-collapse:collapse;">{top_rows}</table>
  </div>

  <div style="text-align:center;font-size:11px;color:#63677e;margin-top:20px;">
    Сформировано автоматически · {html.escape(result['updated_human'])}<br>
    <a href="https://vbulk-svg.github.io/flex-news/" style="color:#6044C4;">Открыть полный дашборд</a>
  </div>
</div>
</body>
</html>"""


def send_email(subject: str, html_body: str):
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "587") or "587")
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    to_addr = os.getenv("EMAIL_TO", "").strip()

    if not (host and user and password and to_addr):
        print("[i] SMTP не настроен — письмо не отправлено")
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to_addr
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        with smtplib.SMTP(host, port) as server:
            server.starttls()
            server.login(user, password)
            server.sendmail(user, [addr.strip() for addr in to_addr.split(",")], msg.as_string())
        print(f"[+] Письмо отправлено на {to_addr}")
    except Exception as e:
        print(f"[!] Ошибка отправки письма: {e}")


# ---------------- main ----------------

def main():
    all_items = []

    for name, query in INDUSTRY_SOURCES:
        print(f"Отрасль (site): {name}")
        all_items += fetch_feed(google_news_url(query), name, "market", query=query)
        time.sleep(REQUEST_DELAY)

    for kw in INDUSTRY_KEYWORDS:
        print(f"Рынок: {kw}")
        all_items += fetch_feed(google_news_url(kw), "Отраслевые СМИ", "market", query=kw)
        time.sleep(REQUEST_DELAY)

    with open("companies.json", "r", encoding="utf-8") as f:
        data = json.load(f)

    flat = []
    for h in data.get("holdings", []):
        for c in h["companies"]:
            c["_holding"] = h["holding"]
            flat.append(c)

    for comp in flat:
        name = comp["name"]
        if name in GENERIC_COMPANY_RULES:
            query = f'"{name}" упаковка OR производство OR компания'
        else:
            query = f'"{name}" упаковка OR пленка OR производство'
        print(f"Конкурент: {name}")
        all_items += fetch_feed(
            google_news_url(query), name, "competitor", query=query,
            company_name=name, holding=comp["_holding"],
        )
        time.sleep(REQUEST_DELAY)

    all_items = dedupe(all_items)
    all_items = enrich_leads(all_items)

    # Архив новостей по конкурентам — ровно 30 дней
    archive_items = update_competitor_archive(all_items)

    fresh = [x for x in all_items if x["is_fresh"]]
    fresh_market = [x for x in fresh if x["category"] == "market"][:16]
    fresh_comp = [x for x in fresh if x["category"] == "competitor"][:16]

    if not fresh_market:
        fresh_market = [x for x in all_items if x["category"] == "market"][:16]
    if not fresh_comp:
        fresh_comp = [x for x in all_items if x["category"] == "competitor"][:16]

    prompt = build_prompt(fresh_market, fresh_comp)
    llm_data, used_source = call_groq(prompt)

    if llm_data:
        summary_map = {}
        for res in llm_data.get("items", []):
            if isinstance(res, dict) and "id" in res and res.get("summary"):
                summary_map[int(res["id"])] = str(res["summary"]).strip()

        for i, it in enumerate(fresh_market):
            if i in summary_map and not is_same_as_title(summary_map[i], it["title"]):
                it["summary"] = summary_map[i]
                it["ai_written"] = True

        for i, it in enumerate(fresh_comp):
            if i in summary_map and not is_same_as_title(summary_map[i], it["title"]):
                it["summary"] = summary_map[i]
                it["ai_written"] = True

        digest_block = {
            "lead": str(llm_data.get("lead", "")).strip(),
            "market_summary": str(llm_data.get("market_summary", "")).strip(),
            "competitor_summary": str(llm_data.get("competitor_summary", "")).strip(),
            "market_bullets": [str(b).strip() for b in llm_data.get("market_bullets", []) if str(b).strip()],
            "competitor_bullets": [str(b).strip() for b in llm_data.get("competitor_bullets", []) if str(b).strip()],
            "ai_generated": True,
            "model": used_source or "",
        }
    else:
        digest_block = {
            "lead": "Обзор ключевых публикаций недели.",
            "market_summary": " ".join(x["title"] for x in fresh_market[:4]),
            "competitor_summary": " ".join(x["title"] for x in fresh_comp[:4]),
            "market_bullets": [x["title"] for x in fresh_market[:4]],
            "competitor_bullets": [x["title"] for x in fresh_comp[:4]],
            "ai_generated": False,
            "model": "local-fallback",
        }

    ranked = []
    for c in flat:
        rev = c.get("revenue_2025") or c.get("revenue_2024")
        if rev is not None:
            prev = c.get("revenue_2024") if c.get("revenue_2025") else c.get("revenue_2023")
            growth = round((rev - prev) / prev * 100, 1) if prev and prev != 0 else None
            ranked.append({
                "name": c["name"], "holding": c["_holding"], "inn": c.get("inn", ""),
                "revenue_latest": rev, "revenue_year": 2025 if c.get("revenue_2025") else 2024,
                "growth_pct": growth, "profit_latest": c.get("profit_2025") or c.get("profit_2024"),
                "okved": c.get("okved", ""), "site": c.get("site", ""),
            })
    ranked.sort(key=lambda x: x["revenue_latest"], reverse=True)

    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=FRESH_DAYS)

    result = {
        "updated_at": now.isoformat(),
        "updated_human": now.strftime("%d.%m.%Y %H:%M UTC"),
        "period_from": week_ago.strftime("%d.%m.%Y"),
        "period_to": now.strftime("%d.%m.%Y"),
        "total": len(all_items), "fresh_total": len(fresh),
        "archive_total": len(archive_items),
        "stats": {
            "market_fresh": len([x for x in fresh if x["category"] == "market"]),
            "competitor_fresh": len([x for x in fresh if x["category"] == "competitor"]),
            "companies_with_news": len({x["company"] for x in fresh if x["company"]}),
        },
        "digest": digest_block,
        "items": all_items,
        "top_competitors": ranked,
    }

    with open("news.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    subject = f"PE Packaging Digest · {result['period_from']} — {result['period_to']}"
    html_body = build_email_html(result, digest_block, ranked)
    send_email(subject, html_body)

    print(f"Готово. Всего: {len(all_items)}, свежих: {len(fresh)}, архив: {len(archive_items)}, AI: {digest_block['ai_generated']}")


if __name__ == "__main__":
    main()

import json
import os
import re
import time
import html
from datetime import datetime, timezone, timedelta
from urllib.parse import quote

import feedparser
import requests
from bs4 import BeautifulSoup

# ---------------- настройки ----------------
MAX_AGE_DAYS = 30
FRESH_DAYS = 7
REQUEST_DELAY = 1.0
MAX_ITEMS_PER_FEED = 25
MAX_PAGE_FETCH = 45
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
}

# прямые RSS, где есть реальные описания новостей
DIRECT_FEEDS = [
    ("Packaging Strategies", "https://www.packagingstrategies.com/rss/3776", "market"),
    ("Packaging Digest", "https://www.packagingdigest.com/rss.xml", "market"),
    ("Packaging Europe", "https://packagingeurope.com/rss", "market"),
    ("PlasticsToday", "https://www.plasticstoday.com/rss.xml", "market"),
    ("Unipack.ru", "https://unipack.ru/rss/", "market"),
    ("Полимеры & Пак", "https://polymerbranch.com/rss/", "market"),
    ("Plastinfo", "https://plastinfo.ru/rss/", "market"),
    ("Маркет Репорт", "https://www.mrc.ru/rss/", "market"),
    ("РБК Бизнес", "https://rssexport.rbc.ru/rbcnews/news/30/full.rss", "market"),
    ("Коммерсантъ Бизнес", "https://www.kommersant.ru/RSS/section-business.xml", "market"),
]

INDUSTRY_QUERIES = [
    "гибкая упаковка полиэтилен",
    "многослойная пленка упаковка",
    "полиэтиленовая пленка производство",
    "flexible packaging polyethylene",
    "barrier film packaging recycling",
]

# правила для «шумных» названий конкурентов
GENERIC_COMPANY_RULES = {
    "Мир упаковки": {
        "require": r'(?i)(ООО\s*[«"]?Мир упаковки|mirupak\.ru|ИНН\s*2538079234|Мир упаковки[^.]{0,45}(компания|производств|завод|выручк|директор|фабрика))',
        "exclude": r'(?i)(выставк|форум|конкурс|премия|мир упаковки[^.]{0,20}202[0-9])'
    },
    "Контрольный пакет": {
        "require": r'(?i)(ООО\s*[«"]?Контрольный пакет|cpok\.ru|ИНН\s*273054051|Контрольный пакет[^.]{0,45}(упаков|производств|компания|завод))',
        "exclude": r'(?i)(акци[йя]|акций|контрольный пакет акций)'
    },
    "Бора": {
        "require": r'(?i)(ООО\s*[«"]?Бора|bora-kirov\.ru|ИНН\s*4346055628|Бора[^.]{0,45}(Киров|упаков|типограф|полиграф|производств))',
        "exclude": r'(?i)(ветер|бора ветер|борная кислота)'
    },
    "Орфей": {
        "require": r'(?i)(ООО\s*[«"]?Орфей|orfey\.ru|ИНН\s*2636031417|Орфей[^.]{0,45}(упаков|полиграф|типограф|Ставропол|производств))',
        "exclude": r'(?i)(театр|опера|миф|концерт|музык)'
    },
    "НТЛ": {
        "require": r'(?i)(ООО\s*[«"]?НТЛ|ntlpacking\.ru|ИНН\s*7804470190|НТЛ[^.]{0,45}(упаков|пленк|Санкт-Петербург|производств))',
        "exclude": r'(?i)(тендер|лаборатор|анализ)'
    },
    "ТИКО": {
        "require": r'(?i)(ООО\s*[«"]?ТИКО|tikoplastic\.com|ИНН\s*5214007595|ТИКО[^.]{0,45}(пластик|упаков|производств))',
        "exclude": r'(?i)(детск|игрушк|конструктор|грамматик)'
    },
    "ФСК": {
        "require": r'(?i)(Флексо-Сервис|flexo-service\.ru|ИНН\s*7704822088|ООО\s*[«"]?ФСК[«"]?[^.]{0,45}(упаков|флекс|пленк))',
        "exclude": r'(?i)(строительств|ЖК|банк|дом)'
    },
    "Полипак": {
        "require": r'(?i)(ООО\s*[«"]?Полипак|poliupak\.ru|ИНН\s*5036155751|Полипак[^.]{0,45}(упаков|пленк|производств))',
        "exclude": r'(?i)(медиц|труб)'
    },
}

INDUSTRY_RE = re.compile(
    r"(упаков|плёнк|пленк|полимер|полиэтилен|флекс|ламинац|экструз|барьер|"
    r"рециклинг|переработк|пластик|компаунд|BOPP|CPP|PE\b|LDPE|HDPE|"
    r"flexible|polyethylene|film|laminate|barrier|recycl|packaging|poly)",
    re.IGNORECASE
)

NOISE_RE = re.compile(
    r"(футбол|хоккей|баскетбол|олимпиад|матч|турнир|концерт|премьер|кино|сериал|"
    r"гороскоп|погода|ДТП|пожар|криминал|убий|политик.*выбор|"
    r"sports?|football|movie|celebrity|weather)",
    re.IGNORECASE
)

THEME_RULES = [
    ("Сырьё и материалы", re.compile(r"(полиэтилен|сырь|гранул|смол|BOPP|CPP|LDPE|HDPE|PE\b|полимер|компаунд|цен[аы] на|маржинальн)", re.I)),
    ("Экология и регулирование", re.compile(r"(рециклинг|переработк|эколог|запрет|регулир|РЭО|утилизац|сбор|пошлин|сертификац|стандарт|ISO|EPR|recycl|sustainab|regulation)", re.I)),
    ("Технологии и оборудование", re.compile(r"(экструз|ламинац|печат|флексограф|машин|лини[яи]|оборудован|технолог|завод|производств|модерниз|запуск)", re.I)),
    ("Рынок и финансы", re.compile(r"(выручк|прибыл|инвест|сделк|покупк|продаж|акци[яи]|кредит|банк|экспорт|импорт|рынок|дол[яи]|рост|снижен)", re.I)),
]

TITLE_SUFFIX_RE = re.compile(r"\s+[-–—]\s+[^-–—]{2,40}$")


def clean_text(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def clean_title(title: str) -> str:
    t = clean_text(title)
    t = TITLE_SUFFIX_RE.sub("", t).strip()
    return t


def norm_text(s: str) -> str:
    return re.sub(r"[^\w\s]", "", (s or "").lower()).strip()


def is_same_as_title(text: str, title: str) -> bool:
    if not text:
        return True
    nt, tt = norm_text(text), norm_text(title)
    if not nt or not tt:
        return True
    return nt == tt or nt in tt or tt in nt


def classify_theme(text: str) -> str:
    for name, rx in THEME_RULES:
        if rx.search(text):
            return name
    return "Общие новости отрасли"


def resolve_url(url: str) -> str:
    if not url or "news.google.com/rss/articles" not in url:
        return url
    try:
        r = requests.get(url, headers=HEADERS, timeout=8, allow_redirects=True)
        if "news.google.com" not in r.url:
            return r.url
        m = re.search(r'data-n-au="([^"]+)"', r.text)
        if m:
            return html.unescape(m.group(1))
        m = re.search(r'https?://(?!news\.google\.com)[^"\'<>\\]+', r.text)
        if m:
            return html.unescape(m.group(0))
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
        for attr in [
            ("property", "og:description"),
            ("name", "description"),
            ("name", "twitter:description"),
        ]:
            tag = soup.find("meta", attrs={attr[0]: attr[1]})
            if tag and tag.get("content"):
                candidates.append(tag["content"])
        for p in soup.find_all("p")[:8]:
            txt = clean_text(p.get_text(" "))
            if len(txt) >= 60:
                candidates.append(txt)
        for c in candidates:
            c = clean_text(c)
            if len(c) >= 45 and not is_same_as_title(c, title):
                return c[:350].rsplit(" ", 1)[0] + ("…" if len(c) > 350 else "")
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
            if c.get("value"):
                raw_parts.append(c["value"])
    raw = " ".join(raw_parts)
    s = clean_text(raw)
    # убираем дублирующийся заголовок и хвосты Google News
    if title:
        s = re.sub(re.escape(title), "", s, flags=re.I).strip(" -–—|:")
    s = re.sub(r'https?://\S+', '', s).strip()
    s = re.sub(r'^(Источник|Source)\s*[:\-]?\s*', '', s, flags=re.I).strip()
    if len(s) < 45 or is_same_as_title(s, title):
        return ""
    return s[:320].rsplit(" ", 1)[0] + ("…" if len(s) > 320 else "")


def google_news_url(query: str) -> str:
    return f"https://news.google.com/rss/search?q={quote(query)}&hl=ru&gl=RU&ceid=RU:ru"


def company_allowed(text: str, company: str) -> bool:
    if not company:
        return True
    rule = GENERIC_COMPANY_RULES.get(company)
    if rule:
        if rule.get("exclude") and re.search(rule["exclude"], text):
            return False
        if rule.get("require") and re.search(rule["require"], text):
            return True
        return False
    # обычные компании: название должно быть в тексте
    return company.lower() in text.lower()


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
                if not company_allowed(combined, company_name):
                    continue
                if not INDUSTRY_RE.search(combined):
                    # разрешаем точное название + холдинг/упаковка в запросе
                    if not (company_name and company_name.lower() in title.lower() and INDUSTRY_RE.search(query)):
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
            })
    except Exception as e:
        print(f"[!] Ошибка {url}: {e}")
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
    """Добираем реальные лиды со страниц статей, если RSS не дал описание."""
    fetched = 0
    for it in items:
        if it.get("summary"):
            continue
        if fetched >= MAX_PAGE_FETCH:
            break
        url = resolve_url(it["link"])
        it["link"] = url
        if not it.get("summary"):
            lead = fetch_page_lead(url, it["title"])
            if lead:
                it["summary"] = lead
        fetched += 1
    return items


def call_llm_digest(items):
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if not api_key:
        return None
    api_url = os.getenv("LLM_API_URL", "https://openrouter.ai/api/v1/chat/completions").strip()
    model = os.getenv("LLM_MODEL", "meta-llama/llama-3.3-70b-instruct:free").strip()

    payload_items = []
    for i, it in enumerate(items[:25]):
        payload_items.append({
            "id": i,
            "title": it["title"],
            "lead": it.get("summary", ""),
            "source": it["source"],
            "date": it["published_human"],
            "category": "рынок" if it["category"] == "market" else "конкурент",
            "company": it.get("company", ""),
            "holding": it.get("holding", ""),
        })

    prompt = f"""Ты редактор отраслевого дайджеста по рынку многослойной гибкой упаковки из полиэтилена (PE) в России.
На входе — список новостей за неделю (заголовок, возможный лид, источник, дата, категория, компания).
Сформируй на русском языке строго JSON без Markdown:
{{
  "executive_summary": "Связный текст дайджеста на 4-6 предложений: что главное произошло на рынке PE-упаковки и у конкурентов за неделю.",
  "bullets": ["3-5 коротких тезисов по главным событиям"],
  "items": [{{"id": 0, "summary": "2-3 предложения: что произошло, факты, значение для рынка/конкурентов"}}]
}}
Правила:
- НЕ придумывай цифры, даты, названия и факты, которых нет в заголовке или лиде.
- Если данных мало — напиши 1-2 аккуратных предложения на основе заголовка, без домыслов.
- Пиши деловым, ясным языком, без воды.
- В items верни summary для каждого переданного id.

Новости:
{json.dumps(payload_items, ensure_ascii=False)}
"""

    try:
        r = requests.post(
            api_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com",
                "X-Title": "Flex Packaging Digest",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": "Ты аккуратный отраслевой редактор. Отвечай только валидным JSON."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.2,
            },
            timeout=60,
        )
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            return None
        data = json.loads(m.group(0))
        return data
    except Exception as e:
        print(f"[!] LLM ошибка: {e}")
        return None


def main():
    all_items = []

    # 1) прямые RSS с реальными описаниями
    for name, url, category in DIRECT_FEEDS:
        print(f"RSS: {name}")
        all_items += fetch_feed(url, name, category, query=name)
        time.sleep(REQUEST_DELAY)

    # 2) Google News по отрасли
    for q in INDUSTRY_QUERIES:
        print(f"Google News отрасль: {q}")
        all_items += fetch_feed(google_news_url(q), "Отраслевые СМИ", "market", query=q)
        time.sleep(REQUEST_DELAY)

    # 3) конкуренты из companies.json
    with open("companies.json", "r", encoding="utf-8") as f:
        data = json.load(f)

    flat = []
    for h in data.get("holdings", []):
        for c in h["companies"]:
            c["_holding"] = h["holding"]
            flat.append(c)

    for comp in flat:
        name = comp["name"]
        query = f'"{name}" упаковка' if len(name) <= 7 else f'"{name}"'
        print(f"Конкурент: {name}")
        all_items += fetch_feed(
            google_news_url(query),
            name,
            "competitor",
            query=query,
            company_name=name,
            holding=comp["_holding"],
        )
        time.sleep(REQUEST_DELAY)

    all_items = dedupe(all_items)
    all_items = enrich_leads(all_items)

    fresh = [x for x in all_items if x["is_fresh"]]

    # Если свежих мало — берём самые свежие из 30 дней для дайджеста, но помечаем
    digest_source = fresh[:25] if fresh else all_items[:25]

    llm = call_llm_digest(digest_source)
    ai_generated = False

    if llm and isinstance(llm.get("items"), list):
        ai_generated = True
        for i, it in enumerate(digest_source):
            for res in llm["items"]:
                if res.get("id") == i and res.get("summary"):
                    it["summary"] = res["summary"].strip()
        digest_block = {
            "executive_summary": llm.get("executive_summary", ""),
            "bullets": llm.get("bullets", []),
            "ai_generated": True,
        }
    else:
        # fallback: собираем осмысленный текстовый блок из реальных лидов
        leads = [x["summary"] for x in digest_source if x.get("summary")][:5]
        if leads:
            summary_text = " ".join(leads)
        else:
            summary_text = (
                "Свежих новостей с полными описаниями за период не найдено. "
                "Добавьте LLM_API_KEY в настройках репозитория, чтобы формировать развёрнутый текстовый дайджест."
            )
        bullets = [
            f"{x['title']} ({x['source']}, {x['published_human']})"
            for x in digest_source[:5]
        ]
        digest_block = {
            "executive_summary": summary_text,
            "bullets": bullets,
            "ai_generated": False,
        }

    # ТОП конкурентов по выручке 2024
    ranked = []
    for c in flat:
        rev = c.get("revenue_2024")
        if rev is not None:
            prev = c.get("revenue_2023")
            growth = round((rev - prev) / prev * 100, 1) if prev else None
            ranked.append({
                "name": c["name"],
                "holding": c["_holding"],
                "inn": c.get("inn", ""),
                "revenue_2024": rev,
                "revenue_2023": prev,
                "growth_pct": growth,
                "profit_2024": c.get("profit_2024"),
                "okved": c.get("okved", ""),
                "site": c.get("site", ""),
            })
    ranked.sort(key=lambda x: x["revenue_2024"], reverse=True)

    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=FRESH_DAYS)

    result = {
        "updated_at": now.isoformat(),
        "updated_human": now.strftime("%d.%m.%Y %H:%M UTC"),
        "period_from": week_ago.strftime("%d.%m.%Y"),
        "period_to": now.strftime("%d.%m.%Y"),
        "total": len(all_items),
        "fresh_total": len(fresh),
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

    print(f"Готово. Всего: {len(all_items)}, свежих: {len(fresh)}, AI: {ai_generated}")


if __name__ == "__main__":
    main()

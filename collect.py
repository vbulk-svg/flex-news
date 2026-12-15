import html
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import feedparser
import requests
from bs4 import BeautifulSoup

# ---------------- настройки ----------------
MAX_AGE_DAYS = 30
FRESH_DAYS = 7
REQUEST_DELAY = 0.7
MAX_ITEMS_PER_FEED = 25
MAX_PAGE_FETCH = 40
LLM_MAX_ITEMS = 25

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

INDUSTRY_SOURCES = [
    ("Packaging Strategies", "site:packagingstrategies.com flexible packaging"),
    ("Packaging Digest", "site:packagingdigest.com flexible packaging"),
    ("Packaging World", "site:packworld.com flexible packaging"),
    ("Packaging Europe", "site:packagingeurope.com flexible packaging"),
    ("Unipack.ru", "site:unipack.ru гибкая упаковка OR пленка OR полиэтилен"),
    ("Полимеры & Пак", "site:polymerbranch.com гибкая упаковка OR полиэтилен OR пленка"),
    ("Plastinfo", "site:plastinfo.ru гибкая упаковка OR пленка OR полиэтилен"),
    ("Маркет Репорт", "site:mrc.ru полиэтилен OR пленка OR упаковка"),
    ("RosUpack", "site:rosupack.com упаковка"),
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
    """Пытается извлечь прямой URL из редиректа Google News."""
    if not url or "news.google.com" not in url:
        return url
    try:
        # Прямой запрос с редиректами
        r = requests.get(url, headers=HEADERS, timeout=10, allow_redirects=True)
        if "news.google.com" not in r.url:
            return r.url

        # Если редирект не сработал, парсим HTML
        soup = BeautifulSoup(r.text, "html.parser")

        # Вариант 1: data-n-au
        el = soup.find(attrs={"data-n-au": True})
        if el:
            return el["data-n-au"]

        # Вариант 2: ссылка внутри тега article или c-wiz
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if href.startswith("http") and "google.com" not in href:
                return href

        # Вариант 3: мета-тег og:url
        meta = soup.find("meta", attrs={"property": "og:url"})
        if meta and meta.get("content"):
            return meta["content"]

        # Вариант 4: регулярка по тексту
        m = re.search(r'https?://(?!news\.google\.com)[^"\'<>\\\s]+', r.text)
        if m:
            return html.unescape(m.group(0))

    except Exception as e:
        print(f"[!] Ошибка resolve_url: {e}")
    return url


def fetch_page_lead(url: str, title: str) -> str:
    if not url:
        return ""
    try:
        r = requests.get(url, headers=HEADERS, timeout=7, allow_redirects=True)
        if r.status_code >= 400:
            return ""
        soup = BeautifulSoup(r.text, "html.parser")
        candidates = []
        for key, val in [
            ("property", "og:description"),
            ("name", "description"),
            ("name", "twitter:description"),
        ]:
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
                return c[:340].rsplit(" ", 1)[0] + ("…" if len(c) > 340 else "")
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
    return s[:320].rsplit(" ", 1)[0] + ("…" if len(s) > 320 else "")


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

            raw_link = entry.get("link", "")
            items.append(
                {
                    "title": title,
                    "summary": summary,
                    "link": raw_link,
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
                }
            )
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
        # Сначала чиним ссылку
        if "news.google.com" in it["link"]:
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


def build_prompt(items):
    market_items = [it for it in items if it["category"] == "market"]
    comp_items = [it for it in items if it["category"] == "competitor"]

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
            for i, it in enumerate(market_items[:15])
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
            for i, it in enumerate(comp_items[:15])
        ],
    }

    return f"""Ты главный редактор делового журнала об упаковке. Сформируй структурированный дайджест на русском языке строго в формате JSON.

На входе два блока новостей: рынок (market) и конкуренты (competitors).
Верни JSON следующей структуры:
{{
  "market_summary": "Связный обзор рынка на 3-5 предложений. Только суть, факты, тренды. Без воды.",
  "competitor_summary": "Связный обзор активности конкурентов на 3-5 предложений. Кто что сделал, кто как растет.",
  "market_bullets": ["3-4 тезиса по рынку"],
  "competitor_bullets": ["3-4 тезиса по конкурентам"],
  "items": [{{"id": 0, "summary": "1-2 предложения: суть новости без повторения заголовка"}}]
}}

Правила:
- НЕ придумывай цифры, даты, названия и факты, которых нет в заголовке или лиде.
- Если данных мало — напиши 1-2 аккуратных предложения на основе заголовка, без домыслов.
- НЕ дублируй заголовок дословно. Переформулируй суть.
- Пиши деловым, ясным языком.
- В items верни summary для каждого переданного id (и для market, и для competitors).

Новости:
{json.dumps(payload, ensure_ascii=False)}
"""


def call_groq(prompt: str):
    api_key = (os.getenv("GROQ_API_KEY") or "").strip()
    if not api_key:
        print("[i] GROQ_API_KEY не задан")
        return None, None

    url = "https://api.groq.com/openai/v1/chat/completions"
    model = "openai/gpt-oss-120b"

    try:
        print(f"[i] Запрос к Groq: {model}")
        r = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {
                        "role": "system",
                        "content": "Ты главный редактор делового журнала. Отвечай только валидным JSON.",
                    },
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
            else:
                print("[!] Groq вернул невалидный JSON")
        else:
            print(f"[!] Groq HTTP {r.status_code}: {r.text[:200]}")
    except Exception as e:
        print(f"[!] Ошибка Groq: {e}")
    return None, None


def local_fallback_digest(items):
    market = [x for x in items if x["category"] == "market"][:3]
    comp = [x for x in items if x["category"] == "competitor"][:3]

    market_text = " ".join(x["title"] for x in market) if market else "Новостей по рынку нет."
    comp_text = " ".join(x["title"] for x in comp) if comp else "Новостей по конкурентам нет."

    return {
        "market_summary": market_text,
        "competitor_summary": comp_text,
        "market_bullets": [x["title"] for x in market],
        "competitor_bullets": [x["title"] for x in comp],
        "ai_generated": False,
        "model": "local-fallback",
    }


def main():
    all_items = []

    for name, query in INDUSTRY_SOURCES:
        print(f"Отрасль: {name}")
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
            query = f'"{name}" упаковка'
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
    digest_source = fresh[:LLM_MAX_ITEMS] if fresh else all_items[:LLM_MAX_ITEMS]

    prompt = build_prompt(digest_source)
    llm_data, used_source = call_groq(prompt)

    if llm_data:
        summary_map = {}
        for res in llm_data.get("items", []):
            if isinstance(res, dict) and "id" in res and res.get("summary"):
                summary_map[int(res["id"])] = str(res["summary"]).strip()

        for i, it in enumerate(digest_source):
            if i in summary_map:
                s = summary_map[i]
                if not is_same_as_title(s, it["title"]):
                    it["summary"] = s
                    it["ai_written"] = True

        digest_block = {
            "market_summary": str(llm_data.get("market_summary", "")).strip(),
            "competitor_summary": str(llm_data.get("competitor_summary", "")).strip(),
            "market_bullets": [str(b).strip() for b in llm_data.get("market_bullets", []) if str(b).strip()],
            "competitor_bullets": [str(b).strip() for b in llm_data.get("competitor_bullets", []) if str(b).strip()],
            "ai_generated": True,
            "model": used_source or "",
        }
    else:
        digest_block = local_fallback_digest(digest_source)

    ranked = []
    for c in flat:
        rev = c.get("revenue_2025")
        if rev is not None:
            prev = c.get("revenue_2024")
            growth = round((rev - prev) / prev * 100, 1) if prev and prev != 0 else None
            ranked.append(
                {
                    "name": c["name"],
                    "holding": c["_holding"],
                    "inn": c.get("inn", ""),
                    "revenue_2025": rev,
                    "revenue_2024": prev,
                    "growth_pct": growth,
                    "profit_2025": c.get("profit_2025"),
                    "okved": c.get("okved", ""),
                    "site": c.get("site", ""),
                }
            )
    ranked.sort(key=lambda x: x["revenue_2025"], reverse=True)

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

    print(
        f"Готово. Всего: {len(all_items)}, свежих: {len(fresh)}, "
        f"AI: {digest_block['ai_generated']}, модель: {digest_block['model'] or '—'}"
    )


if __name__ == "__main__":
    main()

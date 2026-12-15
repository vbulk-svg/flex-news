import json
import re
import time
import html
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
import feedparser

MAX_AGE_DAYS = 30
FRESH_DAYS = 7
REQUEST_DELAY = 1.0
MAX_ITEMS_PER_FEED = 25

INDUSTRY_SOURCES = [
    ("Packaging Strategies", "site:packagingstrategies.com flexible packaging"),
    ("Packaging Digest",     "site:packagingdigest.com flexible packaging"),
    ("Packaging World",      "site:packworld.com flexible packaging"),
    ("Packaging Europe",     "site:packagingeurope.com flexible packaging"),
    ("Unipack.ru",           "site:unipack.ru гибкая упаковка OR пленка"),
    ("Полимеры & Пак",       "site:polymerbranch.com гибкая упаковка OR полиэтилен"),
    ("Plastinfo",            "site:plastinfo.ru гибкая упаковка OR пленка"),
    ("Маркет Репорт",        "site:mrc.ru полиэтилен OR пленка OR упаковка"),
    ("RosUpack",             "site:rosupack.com упаковка"),
    ("Коммерсантъ",          "site:kommersant.ru гибкая упаковка OR полиэтилен OR упаковка"),
    ("РБК",                  "site:rbc.ru гибкая упаковка OR полиэтилен OR упаковка"),
]

INDUSTRY_KEYWORDS = [
    "flexible packaging polyethylene",
    "гибкая упаковка полиэтилен",
    "многослойная пленка упаковка",
    "производство полиэтиленовой пленки",
    "экструзионная ламинация упаковка",
    "barrier film packaging recycling",
]

INDUSTRY_RE = re.compile(
    r"(упаков|плёнк|пленк|полимер|полиэтилен|флекс|ламинац|экструз|барьер|"
    r"рециклинг|переработк|пластик|компаунд|BOPP|CPP|PE\b|LDPE|HDPE|"
    r"flexible|polyethylene|film|laminate|barrier|recycl|packaging|poly)",
    re.IGNORECASE
)

THEME_RULES = [
    ("Сырьё и материалы", re.compile(r"(полиэтилен|сырь|гранул|смол|BOPP|CPP|LDPE|HDPE|PE\b|полимер|компаунд|цен[аы] на|маржинальн)", re.I)),
    ("Экология и регулирование", re.compile(r"(рециклинг|переработк|эколог|запрет|регулир|РЭО|утилизац|сбор|пошлин|сертификац|стандарт|ISO|EPR|recycl|sustainab|regulation)", re.I)),
    ("Технологии и оборудование", re.compile(r"(экструз|ламинац|печат|флексограф|машин|лини[яи]|оборудован|технолог|завод|производств|модерниз|запуск)", re.I)),
    ("Рынок и финансы", re.compile(r"(выручк|прибыл|инвест|сделк|покупк|продаж|акци[яи]|кредит|банк|экспорт|импорт|рынок|дол[яи]|рост|снижен)", re.I)),
]

NOISE_RE = re.compile(
    r"(футбол|хоккей|баскетбол|олимпиад|матч|турнир|концерт|премьер|кино|сериал|"
    r"гороскоп|погода|ДТП|пожар|криминал|суд\b.*убий|политик.*выбор|"
    r"sports?|football|movie|celebrity|weather)",
    re.IGNORECASE
)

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
    # убираем хвост " - Название источника", который добавляет Google News
    t = TITLE_SUFFIX_RE.sub("", t).strip()
    return t


def make_excerpt(summary: str, title: str) -> str:
    s = clean_text(summary)
    if not s or len(s) < 25 or s.lower() == title.lower():
        return ""
    # Google News часто кладёт в summary просто ссылку или название источника
    if s.startswith("http") or len(s) < 40:
        return ""
    return s[:260].rsplit(" ", 1)[0] + ("…" if len(s) > 260 else "")


def google_news_url(query: str) -> str:
    return f"https://news.google.com/rss/search?q={quote(query)}&hl=ru&gl=RU&ceid=RU:ru"


def classify_theme(text: str) -> str:
    for name, rx in THEME_RULES:
        if rx.search(text):
            return name
    return "Общие новости отрасли"


def fetch_feed(url, source_label, category, query="", company_name=None, holding=None):
    items = []
    try:
        feed = feedparser.parse(url)
        for entry in feed.entries[:MAX_ITEMS_PER_FEED]:
            title = clean_title(entry.get("title", ""))
            if not title:
                continue
            summary = entry.get("summary", "") or entry.get("description", "")
            excerpt = make_excerpt(summary, title)
            combined = f"{title} {excerpt}"

            if NOISE_RE.search(combined):
                continue

            # для конкурентов: короткие имена (Бора, НТЛ, Орфей, ТИКО) требуют отраслевого контекста
            if category == "competitor":
                if not INDUSTRY_RE.search(combined):
                    # разрешаем без отраслевого слова только если название длинное и точное
                    if not (company_name and len(company_name) >= 8 and company_name.lower() in combined.lower()):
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

            items.append({
                "title": title,
                "excerpt": excerpt,
                "link": entry.get("link", ""),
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


def norm_title(t: str) -> str:
    t = re.sub(r"[^\w\s]", "", t.lower())
    t = re.sub(r"\s+", " ", t).strip()
    return t[:80]


def dedupe(items):
    seen_links = set()
    seen_titles = set()
    out = []
    # сначала свежие
    items.sort(key=lambda x: (not x["is_fresh"], x["published"]), reverse=False)
    for it in sorted(items, key=lambda x: x["published"], reverse=True):
        link = it["link"]
        nt = norm_title(it["title"])
        if link and link in seen_links:
            continue
        if nt and nt in seen_titles:
            continue
        seen_links.add(link)
        seen_titles.add(nt)
        out.append(it)
    return out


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

    holdings = data.get("holdings", [])
    flat_companies = []
    for h in holdings:
        for c in h["companies"]:
            c["_holding"] = h["holding"]
            flat_companies.append(c)

    for comp in flat_companies:
        print(f"Конкурент: {comp['name']}")
        all_items += fetch_feed(
            google_news_url(comp["query"]),
            comp["name"],
            "competitor",
            query=comp["query"],
            company_name=comp["name"],
            holding=comp["_holding"],
        )
        time.sleep(REQUEST_DELAY)

    all_items = dedupe(all_items)

    fresh_items = [x for x in all_items if x["is_fresh"]]
    market_fresh = [x for x in fresh_items if x["category"] == "market"]
    comp_fresh = [x for x in fresh_items if x["category"] == "competitor"]

    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=FRESH_DAYS)

    # ТОП конкурентов по выручке 2024 для дайджеста
    ranked = []
    for c in flat_companies:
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

    result = {
        "updated_at": now.isoformat(),
        "updated_human": now.strftime("%d.%m.%Y %H:%M UTC"),
        "period_from": week_ago.strftime("%d.%m.%Y"),
        "period_to": now.strftime("%d.%m.%Y"),
        "total": len(all_items),
        "fresh_total": len(fresh_items),
        "stats": {
            "market_fresh": len(market_fresh),
            "competitor_fresh": len(comp_fresh),
            "companies_with_news": len({x["company"] for x in comp_fresh if x["company"]}),
        },
        "items": all_items,
        "top_competitors": ranked,
    }

    with open("news.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"Готово. Всего: {len(all_items)}, свежих за неделю: {len(fresh_items)}")


if __name__ == "__main__":
    main()

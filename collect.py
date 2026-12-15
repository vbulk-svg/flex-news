import json
import time
from datetime import datetime, timezone
from urllib.parse import quote
import feedparser

MAX_AGE_DAYS = 30
REQUEST_DELAY = 1.0
MAX_ITEMS_PER_FEED = 30

INDUSTRY_SOURCES = [
    ("Packaging Strategies", "site:packagingstrategies.com flexible packaging"),
    ("Packaging Digest",     "site:packagingdigest.com flexible packaging"),
    ("Packaging World",      "site:packworld.com flexible packaging"),
    ("Packaging Europe",     "site:packagingeurope.com flexible packaging"),
    ("Unipack.ru",           "site:unipack.ru гибкая упаковка"),
    ("Полимеры & Пак",       "site:polymerbranch.com гибкая упаковка"),
    ("Plastinfo",            "site:plastinfo.ru гибкая упаковка"),
    ("Маркет Репорт",        "site:mrc.ru гибкая упаковка"),
    ("RosUpack",             "site:rosupack.com упаковка"),
]

INDUSTRY_KEYWORDS = [
    "flexible packaging polyethylene",
    "гибкая упаковка полиэтилен",
    "многослойная пленка упаковка",
]


def google_news_url(query: str) -> str:
    q = quote(query)
    return f"https://news.google.com/rss/search?q={q}&hl=ru&gl=RU&ceid=RU:ru"


def fetch_feed(url, source_label, category, query=""):
    items = []
    try:
        feed = feedparser.parse(url)
        for entry in feed.entries[:MAX_ITEMS_PER_FEED]:
            published = entry.get("published_parsed") or entry.get("updated_parsed")
            if published:
                dt = datetime(*published[:6], tzinfo=timezone.utc)
            else:
                dt = datetime.now(timezone.utc)
            age_days = (datetime.now(timezone.utc) - dt).days
            if age_days > MAX_AGE_DAYS:
                continue
            items.append({
                "title": (entry.get("title") or "").strip(),
                "link": entry.get("link", ""),
                "source": source_label,
                "published": dt.isoformat(),
                "published_human": dt.strftime("%d.%m.%Y %H:%M"),
                "category": category,
                "query": query,
            })
    except Exception as e:
        print(f"[!] Ошибка загрузки {url}: {e}")
    return items


def dedupe(items):
    seen = set()
    out = []
    for it in items:
        key = it["link"] or it["title"]
        if key in seen:
            continue
        seen.add(key)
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
        all_items += fetch_feed(google_news_url(kw), "Google News", "market", query=kw)
        time.sleep(REQUEST_DELAY)

    with open("companies.json", "r", encoding="utf-8") as f:
        companies = json.load(f)

    for comp in companies:
        print(f"Конкурент: {comp['name']}")
        all_items += fetch_feed(
            google_news_url(comp["query"]),
            comp["name"],
            "competitor",
            query=comp["query"],
        )
        time.sleep(REQUEST_DELAY)

    all_items = dedupe(all_items)
    all_items.sort(key=lambda x: x["published"], reverse=True)

    result = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_human": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        "total": len(all_items),
        "items": all_items,
    }
    with open("news.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"\nГотово. Собрано новостей: {len(all_items)}")


if __name__ == "__main__":
    main()

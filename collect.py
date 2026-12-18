import html
import json
import os
import re
import smtplib
import time
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from urllib.parse import quote, urljoin

import feedparser
import requests
from bs4 import BeautifulSoup

from competitor import collect_competitors, verified_archive, age_status, parse_date, canonical, identity

# ---------------- настройки ----------------
ISSUE_DAYS = 7
ARCHIVE_DAYS = 30
REQUEST_DELAY = 0.5
MAX_ITEMS_PER_FEED = 25
MAX_PAGE_FETCH = 45
MAX_DIRECT_PER_SOURCE = 15
MAX_PAGE_DATE_FETCH = 20

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

INDUSTRY_SOURCES = [
    ("Unipack.ru", "site:unipack.ru гибкая упаковка OR пленка OR полиэтилен"),
    ("Полимеры & Пак", "site:polymerbranch.com гибкая упаковка OR полиэтилен"),
    ("Plastinfo", "site:plastinfo.ru гибкая упаковка OR пленка OR полиэтилен"),
    ("Маркет Репорт", "site:mrc.ru полиэтилен OR пленка OR упаковка"),
    ("RosUpack", "site:rosupack.com упаковка OR пленка"),
    ("Коммерсантъ", "site:kommersant.ru гибкая упаковка OR полиэтилен OR упаковка"),
    ("РБК", "site:rbc.ru гибкая упаковка OR полиэтилен OR упаковка"),
]

DIRECT_MARKET_SOURCES = [
    ("Unipack.ru", "https://unipack.ru/news/"),
    ("Полимеры & Пак", "https://polymerbranch.com/news/"),
    ("Plastinfo", "https://plastinfo.ru/news/"),
    ("Маркет Репорт", "https://www.mrc.ru/news/"),
    ("RosUpack", "https://rosupack.com/ru/media/news/"),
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

CLIENT_SOURCES = [
    ("СпецАгроРесурс", "site:specagro.ru упаковка OR пленка OR фасовка OR маркировка OR пакет OR мешок"),
    ("Агроинвестор", "site:agroinvestor.ru упаковка OR пленка OR фасовка OR маркировка OR пакет OR мешок"),
    ("Retail.ru", "site:retail.ru упаковка OR пленка OR фасовка OR маркировка OR пакет OR дой-пак OR pouch"),
    ("Zooinform", "site:zooinform.ru упаковка OR пленка OR фасовка OR маркировка OR пакет OR дой-пак OR pouch"),
]

DIRECT_CLIENT_SOURCES = [
    ("СпецАгроРесурс", "https://specagro.ru/news"),
    ("Агроинвестор", "https://www.agroinvestor.ru/news/"),
    ("Retail.ru", "https://www.retail.ru/news/"),
    ("Zooinform", "https://zooinform.ru/allnews/"),
]

DIRECT_COMPETITOR_SOURCES = [
    ("НТЛ", "https://ntlpacking.ru/news/", "Данафлекс"),
    ("Таурас-Пласт", "https://tauras-pack.ru/news/", "Независимые игроки"),
    ("Нова Ролл", "https://novaroll.ru/news/", "Нова Ролл"),
    ("ТИКО", "https://www.tikoplastic.com/news/", "Нова Ролл"),
    ("Конфлекс", "https://conflex.ru/about/news/", "Данафлекс"),
    ("Артфлекс", "https://artflex.ru/novosti-2/", "Данафлекс"),
    ("Планета-Центр", "https://www.planetacentr.ru/news/", "Данафлекс"),
    ("Импресс", "https://pouches.im-press.ru/news/", "Импресс"),
    ("Neopolis", "https://neopolis.company/media-center", "Независимые игроки"),
    ("Витон (tvoypaket)", "https://tvoypaket.ru/blog", "Независимые игроки"),
    ("Паксофтпластик", "https://packsoftplastic.ru/category/blog/", "Независимые игроки"),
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
    r"(упаков[а-я]*|плёнк[а-я]*|пленк[а-я]*|полимер[а-я]*|полиэтилен[а-я]*|"
    r"флекс[а-я]*|ламинац[а-я]*|экструз[а-я]*|барьер[а-я]*|рециклинг[а-я]*|"
    r"переработк[а-я]*|пластик[а-я]*|компаунд[а-я]*|BOPP|CPP|PE\b|LDPE|HDPE|"
    r"flexible|polyethylene|film|laminate|barrier|recycl|packaging|poly)",
    re.IGNORECASE,
)

CLIENT_RE = re.compile(
    r"(упаков[а-я]*|плёнк[а-я]*|пленк[а-я]*|фасов[а-я]*|дой[-\s]?пак[а-я]*|doypack|"
    r"пауч[а-я]*|pouch|саше|стик[-\s]?пак[а-я]*|flow[-\s]?pack|флоупак[а-я]*|"
    r"термоусад[а-я]*|вакуумн[а-я]*\s+упаков[а-я]*|полиэтилен[а-я]*|"
    r"LDPE|HDPE|BOPP|CPP|мешк[а-я]*|ламинац[а-я]*|барьерн[а-я]*\s+упаков[а-я]*|"
    r"гибк[а-я]*\s+упаков[а-я]*|маркировк[а-я]*|честный знак|"
    r"упаковочн[а-я]*|фасовочн[а-я]*|"
    r"пакет[а-я]*\s+(?:для|с|из|под)\s+(?:продукт[а-я]*|корм[а-я]*|молок[а-я]*|"
    r"круп[а-я]*|сахар[а-я]*|мук[а-я]*|макарон[а-я]*|специ[а-я]*|удобрен[а-я]*|"
    r"семен[а-я]*|ветеринар[а-я]*|мяс[а-я]*|птиц[а-я]*|рыб[а-я]*|сыр[а-я]*|"
    r"творог[а-я]*|сметан[а-я]*|напит[а-я]*|сок[а-я]*|вод[а-я]*|кофе|чай|"
    r"кондитер[а-я]*|хлеб[а-я]*|снек[а-я]*|чипс[а-я]*|заморозк[а-я]*|полуфабрикат[а-я]*))",
    re.IGNORECASE,
)

CLIENT_NOISE_RE = re.compile(
    r"(пакет[а-я]*\s+(?:акци|мер|документ|предложен|помощ|санкц|закон|поправ|"
    r"антикриз|стимул|льгот|услуг|программ|инвест|социальн|транспортн|мобильн)|"
    r"пакет\s+акций|пакет\s+ТВ|пакет\s+интернет|транспортн[а-я]*\s+пакет)",
    re.IGNORECASE,
)

NOISE_RE = re.compile(
    r"(футбол|хоккей|баскетбол|олимпиад|матч|турнир|концерт|премьер|кино|сериал|"
    r"гороскоп|погода|ДТП|пожар|криминал|убий|политик.*выбор|"
    r"sports?|football|movie|celebrity|weather)",
    re.IGNORECASE,
)

JUNK_TITLE_RE = re.compile(
    r"(пользовательское\s+соглашение|политика\s+конфиденциальности|"
    r"оферта|публичная\s+оферта|cookie|куки|"
    r"согласие\s+на\s+обработку|обработка\s+персональных\s+данных|"
    r"реквизиты|карта\s+сайта|обратная\s+связь|"
    r"как\s+нас\s+найти|схема\s+проезда|контакты|о\s+компании|"
    r"вакансии|партнеры|дилерам|поставщикам|тендеры|закупки)",
    re.IGNORECASE,
)

THEME_RULES = [
    ("Сырьё и материалы", re.compile(r"(полиэтилен|сырь|гранул|смол|BOPP|CPP|LDPE|HDPE|PE\b|полимер|компаунд|цен[аы] на|маржинальн)", re.I)),
    ("Экология и регулирование", re.compile(r"(рециклинг|переработк|эколог|запрет|регулир|РЭО|утилизац|сбор|пошлин|сертификац|стандарт|ISO|EPR|recycl|sustainab|regulation)", re.I)),
    ("Технологии и оборудование", re.compile(r"(экструз|ламинац|печат|флексограф|машин|лини[яи]|оборудован|технолог|завод|производств|модерниз|запуск)", re.I)),
    ("Рынок и финансы", re.compile(r"(выручк|прибыл|инвест|сделк|покупк|продаж|акци[яи]|кредит|банк|экспорт|импорт|рынок|дол[яи]|рост|снижен)", re.I)),
]

TITLE_SUFFIX_RE = re.compile(r"\s+[-–—]\s+[^-–—]{2,45}$")

MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}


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


def parse_date_from_text(txt: str):
    """Распознаёт ISO, RFC и русские даты."""
    return parse_date(txt)


def parse_date_from_url(url: str):
    """Ищет дату в URL: /2026/05/26/ или /2026-05-26/."""
    if not url:
        return None
    m = re.search(r"/(20\d{2})/(\d{1,2})/(\d{1,2})/", url)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
        except Exception:
            pass
    m = re.search(r"/(20\d{2})-(\d{2})-(\d{2})/", url)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
        except Exception:
            pass
    return None


def extract_date_from_soup(soup):
    """Ищет дату в мета-тегах, time[datetime], JSON-LD."""
    for key, val in [
        ("property", "article:published_time"),
        ("name", "article:published_time"),
        ("property", "og:published_time"),
    ]:
        tag = soup.find("meta", attrs={key: val})
        if tag and tag.get("content"):
            dt = parse_date_from_text(tag["content"]) or parse_date_from_text(tag["content"].replace("T", " "))
            if dt:
                return dt
    for t in soup.find_all("time"):
        if t.get("datetime"):
            dt = parse_date_from_text(t["datetime"]) or parse_date_from_text(t.get_text(" "))
            if dt:
                return dt
    for script in soup.find_all("script", type="application/ld+json"):
        txt = script.string or ""
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', txt)
        if m:
            dt = parse_date_from_text(m.group(1).replace("T", " "))
            if dt:
                return dt
    body_txt = soup.get_text(" ")
    m = re.search(r"(?:Дата\s+публикации|Опубликовано|Дата)\s*:?\s*(\d{1,2}[./]\d{1,2}[./]\d{4})", body_txt, re.IGNORECASE)
    if m:
        return parse_date_from_text(m.group(1))
    return None


def fetch_page_date(url: str):
    try:
        r = requests.get(url, headers=HEADERS, timeout=8, allow_redirects=True)
        if r.status_code >= 400:
            return None
        soup = BeautifulSoup(r.text, "html.parser")
        return extract_date_from_soup(soup)
    except Exception:
        return None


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
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code != 200:
            print(f"[!] HTTP {r.status_code} для {source_label}")
            return items
        feed = feedparser.parse(r.content)
        for entry in feed.entries[:MAX_ITEMS_PER_FEED]:
            title = clean_title(entry.get("title", ""))
            if not title or JUNK_TITLE_RE.search(title):
                continue
            summary = extract_summary(entry, title)
            combined = f"{title} {summary}"

            if NOISE_RE.search(combined):
                continue

            if category == "competitor":
                if not company_allowed(combined, company_name, holding):
                    continue
            elif category == "client":
                if CLIENT_NOISE_RE.search(combined) or not CLIENT_RE.search(combined):
                    continue
            else:
                if not INDUSTRY_RE.search(combined):
                    continue

            published = entry.get("published_parsed")
            if published:
                dt = datetime(*published[:6], tzinfo=timezone.utc)
            else:
                dt = parse_date(entry.get("published", ""))
            status = age_status(dt, datetime.now(timezone.utc), ISSUE_DAYS, ARCHIVE_DAYS)
            if status not in ("fresh", "archive") or (category != "competitor" and status != "fresh"):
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
                "is_fresh": status == "fresh",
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


def fetch_direct_page(url, source_label, category, company_name=None, holding=None):
    items = []
    try:
        r = requests.get(url, headers=HEADERS, timeout=15, allow_redirects=True)
        if r.status_code != 200:
            print(f"[!] Direct {source_label}: HTTP {r.status_code}")
            return items
        soup = BeautifulSoup(r.text, "html.parser")
        seen_href = set()
        seen_title = set()
        count = 0
        page_date_fetches = 0

        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            full_url = urljoin(url, href)
            if not full_url.startswith("http"):
                continue
            title = clean_text(a.get_text(" ")) or clean_text(a.get("title", ""))
            if len(title) < 25 or len(title) > 180:
                continue
            if JUNK_TITLE_RE.search(title):
                continue

            combined = title
            if NOISE_RE.search(combined):
                continue

            if category == "client":
                if CLIENT_NOISE_RE.search(combined) or not CLIENT_RE.search(combined):
                    continue
            elif category == "market":
                if not INDUSTRY_RE.search(combined):
                    continue

            nt = norm_text(title)[:90]
            if full_url in seen_href or nt in seen_title:
                continue
            seen_href.add(full_url)
            seen_title.add(nt)

            # пытаемся найти дату в контексте ссылки
            dt = None
            for el in [a, a.parent, a.parent.parent if a.parent else None]:
                if not el:
                    continue
                dt = parse_date_from_text(el.get_text(" "))
                if dt:
                    break
            if not dt:
                dt = parse_date_from_url(full_url)
            if not dt and page_date_fetches < MAX_PAGE_DATE_FETCH:
                dt = fetch_page_date(full_url)
                page_date_fetches += 1

            if not dt:
                # без даты не берём, чтобы не тащить старый контент
                continue

            status = age_status(dt, datetime.now(timezone.utc), ISSUE_DAYS, ARCHIVE_DAYS)
            if status not in ("fresh", "archive") or (category != "competitor" and status != "fresh"):
                continue

            items.append({
                "title": title,
                "summary": "",
                "link": full_url,
                "source": source_label,
                "published": dt.isoformat(),
                "published_human": dt.strftime("%d.%m.%Y"),
                "is_fresh": status == "fresh",
                "category": category,
                "theme": classify_theme(combined),
                "company": company_name or "",
                "holding": holding or "",
                "query": f"direct:{url}",
                "ai_written": False,
            })
            count += 1
            if count >= MAX_DIRECT_PER_SOURCE:
                break
    except Exception as e:
        print(f"[!] Ошибка прямого парсинга {url}: {e}")
    return items


def dedupe(items):
    seen_links, seen_titles, out = set(), set(), []
    # Prefer competitor classification and direct publication over a syndicated copy.
    def priority(x):
        return (x.get("category") == "competitor", x.get("date_source", "").startswith(("article:", "listing:")), x.get("published", ""))
    for it in sorted(items, key=priority, reverse=True):
        link = canonical(it.get("link", ""))
        nt = identity(it.get("title", ""))
        if (link and link in seen_links) or (nt and nt in seen_titles):
            continue
        if link: seen_links.add(link)
        if nt: seen_titles.add(nt)
        out.append(it)
    return sorted(out, key=lambda x: x.get("published", ""), reverse=True)


def enrich_leads(items):
    fetched = 0
    for it in items:
        if it.get("category") == "competitor":
            continue  # Competitor titles/dates came from their actual source or dated RSS.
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


def build_prompt(market_items, comp_items, client_items):
    payload = {
        "market": [
            {"id": i, "title": it["title"], "lead": it.get("summary", ""), "source": it["source"], "date": it["published_human"], "theme": it.get("theme", "")}
            for i, it in enumerate(market_items[:16])
        ],
        "competitors": [
            {"id": 1000 + i, "title": it["title"], "lead": it.get("summary", ""), "source": it["source"], "date": it["published_human"], "company": it.get("company", ""), "holding": it.get("holding", "")}
            for i, it in enumerate(comp_items[:16])
        ],
        "clients": [
            {"id": 2000 + i, "title": it["title"], "lead": it.get("summary", ""), "source": it["source"], "date": it["published_human"]}
            for i, it in enumerate(client_items[:16])
        ],
    }

    return f"""Ты главный редактор делового журнала о рынке гибкой упаковки из полиэтилена (PE) в России.
Сформируй структурированный еженедельный дайджест на русском языке строго в формате JSON.

Верни JSON строго такой структуры:
{{
  "lead": "1-2 предложения — главный вывод недели.",
  "market_summary": "Связный обзор рынка на 3-5 предложений.",
  "competitor_summary": "Связный обзор активности конкурентов на 3-5 предложений.",
  "client_summary": "Связный обзор спроса и требований клиентов на 2-4 предложения.",
  "market_bullets": ["3-4 коротких тезиса по рынку"],
  "competitor_bullets": ["3-4 коротких тезиса по конкурентам"],
  "client_bullets": ["2-4 коротких тезиса по клиентам и спросу"],
  "items": [{{"id": 0, "summary": "1-2 предложения: суть новости без повторения заголовка."}}]
}}

Правила:
- НЕ придумывай цифры, даты, названия и факты, которых нет в заголовке или лиде.
- В clients оставляй только то, что реально важно для гибкой упаковки.
- В items верни summary для каждого переданного id (market с 0, competitors с 1000, clients с 2000).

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
            else:
                print(f"[!] Groq {model} HTTP {r.status_code}: {r.text[:200]}")
        except Exception as e:
            print(f"[!] Ошибка Groq {model}: {e}")
    return None, None


def build_email_html(result, digest, top_competitors):
    market_items = [x for x in result["items"] if x["category"] == "market"][:7]
    comp_items = [x for x in result["items"] if x["category"] == "competitor"][:8]
    client_items = [x for x in result["items"] if x["category"] == "client"][:6]

    def card_html(it):
        badge_map = {"market": ("Рынок", "#6044C4"), "competitor": ("Конкурент", "#FC6732"), "client": ("Клиент", "#7C9AFC")}
        badge, color = badge_map.get(it["category"], ("Новость", "#6b7280"))
        summary = f'<div style="font-size:13px;color:#333;margin:5px 0 9px;">{html.escape(it.get("summary", ""))}</div>' if it.get("summary") else ""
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
          </div>
        </div>
        """

    market_cards = "".join(card_html(it) for it in market_items)
    comp_cards = "".join(card_html(it) for it in comp_items)
    client_cards = "".join(card_html(it) for it in client_items)

    def bullets(key):
        return "".join(f"<li>{html.escape(b)}</li>" for b in digest.get(key, []))

    lead = html.escape(digest.get("lead", ""))
    market_summary = html.escape(digest.get("market_summary", ""))
    comp_summary = html.escape(digest.get("competitor_summary", ""))
    client_summary = html.escape(digest.get("client_summary", ""))

    return f"""<!DOCTYPE html>
<html lang="ru">
<head><meta charset="utf-8"></head>
<body style="margin:0;padding:0;background:#f4f6fb;font-family:'Wix Madefor Display',Arial,sans-serif;color:#17162b;">
<div style="max-width:680px;margin:0 auto;padding:20px 16px;">
  <div style="text-align:center;border-bottom:3px double #6044C4;padding-bottom:10px;margin-bottom:16px;">
    <div style="font-size:26px;font-weight:800;color:#6044C4;">PE PACKAGING <span style="color:#FC6732;">DIGEST</span></div>
    <div style="font-size:11px;text-transform:uppercase;letter-spacing:1.5px;color:#63677e;margin-top:4px;">Еженедельный дайджест · {html.escape(result['period_from'])} — {html.escape(result['period_to'])}</div>
  </div>

  <div style="background:#fff;border-left:6px solid #FC6732;border:1px solid #dde3f5;padding:18px 20px;margin-bottom:18px;">
    <div style="font-size:10px;font-weight:700;text-transform:uppercase;color:#FC6732;margin-bottom:6px;">Главное за неделю</div>
    <p style="margin:0;font-size:20px;font-weight:700;line-height:1.38;">{lead}</p>
  </div>

  <div style="background:#fff;border:1px solid #dde3f5;border-left:4px solid #6044C4;padding:16px 18px;margin-bottom:16px;">
    <div style="font-size:18px;font-weight:800;margin:0 0 8px;border-bottom:2px solid #7C9AFC;color:#6044C4;">Рынок и технологии</div>
    <p style="font-size:14px;margin:0 0 8px;">{market_summary}</p>
    <ul style="margin:0;padding-left:18px;font-size:13px;">{bullets("market_bullets")}</ul>
  </div>
  {market_cards}

  <div style="background:#fff;border:1px solid #dde3f5;border-left:4px solid #6044C4;padding:16px 18px;margin-bottom:16px;">
    <div style="font-size:18px;font-weight:800;margin:0 0 8px;border-bottom:2px solid #7C9AFC;color:#6044C4;">Конкуренты</div>
    <p style="font-size:14px;margin:0 0 8px;">{comp_summary}</p>
    <ul style="margin:0;padding-left:18px;font-size:13px;">{bullets("competitor_bullets")}</ul>
  </div>
  {comp_cards}

  <div style="background:#fff;border:1px solid #dde3f5;border-left:4px solid #7C9AFC;padding:16px 18px;margin-bottom:16px;">
    <div style="font-size:18px;font-weight:800;margin:0 0 8px;border-bottom:2px solid #7C9AFC;color:#6044C4;">Клиенты и спрос</div>
    <p style="font-size:14px;margin:0 0 8px;">{client_summary}</p>
    <ul style="margin:0;padding-left:18px;font-size:13px;">{bullets("client_bullets")}</ul>
  </div>
  {client_cards}

  <div style="text-align:center;font-size:11px;color:#63677e;margin-top:20px;">
    <a href="https://vbulk-svg.github.io/flex-news/" style="color:#6044C4;">Открыть дашборд</a>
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


def load_existing_archive():
    if os.path.exists("archive.json"):
        try:
            with open("archive.json", "r", encoding="utf-8") as f:
                return json.load(f).get("items", [])
        except Exception:
            pass
    return []


def main():
    all_items = []

    print("--- Прямые отраслевые страницы ---")
    for name, url in DIRECT_MARKET_SOURCES:
        got = fetch_direct_page(url, name, "market")
        print(f"  {name}: {len(got)}")
        all_items += got

    print("--- Google News отрасль ---")
    for name, query in INDUSTRY_SOURCES:
        got = fetch_feed(google_news_url(query), name, "market", query=query)
        print(f"  {name}: {len(got)}")
        all_items += got
        time.sleep(REQUEST_DELAY)

    for kw in INDUSTRY_KEYWORDS:
        got = fetch_feed(google_news_url(kw), "Отраслевые СМИ", "market", query=kw)
        print(f"  {kw}: {len(got)}")
        all_items += got
        time.sleep(REQUEST_DELAY)

    print("--- Прямые страницы клиентов ---")
    for name, url in DIRECT_CLIENT_SOURCES:
        got = fetch_direct_page(url, name, "client")
        print(f"  {name}: {len(got)}")
        all_items += got

    for name, query in CLIENT_SOURCES:
        got = fetch_feed(google_news_url(query), name, "client", query=query)
        print(f"  Google клиенты {name}: {len(got)}")
        all_items += got
        time.sleep(REQUEST_DELAY)

    with open("companies.json", "r", encoding="utf-8") as f:
        data = json.load(f)

    flat = []
    for h in data.get("holdings", []):
        for c in h["companies"]:
            c["_holding"] = h["holding"]
            flat.append(c)

    print("--- Мониторинг конкурентов: сайты, RSS и Google News ---")
    now = datetime.now(timezone.utc)
    competitor_items, diagnostics = collect_competitors(
        flat, DIRECT_COMPETITOR_SOURCES, HEADERS, classify_theme, now, ISSUE_DAYS, ARCHIVE_DAYS
    )
    # Recover only genuinely dated records produced by the new collector. Legacy archive
    # entries without provenance were previously assigned the collection time; Git retains them.
    old_archive, rejected = verified_archive(load_existing_archive(), now, ISSUE_DAYS, ARCHIVE_DAYS)
    print(f"[monitor] Архив: сохранено проверенных={len(old_archive)}, исключено непроверенных/устаревших={rejected}")
    all_items += competitor_items + old_archive
    all_items = dedupe(all_items)
    all_items = enrich_leads(all_items)
    now = datetime.now(timezone.utc)
    for x in all_items:
        x["is_fresh"] = age_status(parse_date(x.get("published")), now, ISSUE_DAYS, ARCHIVE_DAYS) == "fresh"
    weekly_items = [x for x in all_items if x["is_fresh"]]
    print(f"[i] Собрано за 7 дней: {len(weekly_items)}")

    if not competitor_items and not any(d.get("status") == "ok" for d in diagnostics):
        raise RuntimeError("Все источники конкурентов недоступны/не распознаны — предыдущие JSON сохранены")
    if len(weekly_items) == 0:
        print("[!] Нет подтверждённых публикаций за неделю; будет опубликован пустой выпуск без вымышленных новостей")

    fresh_market = [x for x in weekly_items if x["category"] == "market"][:16]
    fresh_comp = [x for x in weekly_items if x["category"] == "competitor"][:16]
    fresh_client = [x for x in weekly_items if x["category"] == "client"][:16]

    prompt = build_prompt(fresh_market, fresh_comp, fresh_client)
    llm_data, used_source = call_groq(prompt) if weekly_items else (None, None)

    if llm_data:
        summary_map = {}
        for res in llm_data.get("items", []):
            if isinstance(res, dict) and "id" in res and res.get("summary"):
                try:
                    summary_map[int(res["id"])] = str(res["summary"]).strip()
                except Exception:
                    pass

        for i, it in enumerate(fresh_market):
            if i in summary_map and not is_same_as_title(summary_map[i], it["title"]):
                it["summary"] = summary_map[i]
                it["ai_written"] = True

        for i, it in enumerate(fresh_comp):
            key = 1000 + i
            if key in summary_map and not is_same_as_title(summary_map[key], it["title"]):
                it["summary"] = summary_map[key]
                it["ai_written"] = True

        for i, it in enumerate(fresh_client):
            key = 2000 + i
            if key in summary_map and not is_same_as_title(summary_map[key], it["title"]):
                it["summary"] = summary_map[key]
                it["ai_written"] = True

        digest_block = {
            "lead": str(llm_data.get("lead", "")).strip(),
            "market_summary": str(llm_data.get("market_summary", "")).strip(),
            "competitor_summary": str(llm_data.get("competitor_summary", "")).strip(),
            "client_summary": str(llm_data.get("client_summary", "")).strip(),
            "market_bullets": [str(b).strip() for b in llm_data.get("market_bullets", []) if str(b).strip()],
            "competitor_bullets": [str(b).strip() for b in llm_data.get("competitor_bullets", []) if str(b).strip()],
            "client_bullets": [str(b).strip() for b in llm_data.get("client_bullets", []) if str(b).strip()],
            "ai_generated": True,
            "model": used_source or "",
        }
    else:
        digest_block = {
            "lead": "Обзор ключевых публикаций недели.",
            "market_summary": " ".join(x["title"] for x in fresh_market[:4]),
            "competitor_summary": " ".join(x["title"] for x in fresh_comp[:4]),
            "client_summary": " ".join(x["title"] for x in fresh_client[:4]),
            "market_bullets": [x["title"] for x in fresh_market[:4]],
            "competitor_bullets": [x["title"] for x in fresh_comp[:4]],
            "client_bullets": [x["title"] for x in fresh_client[:4]],
            "ai_generated": False,
            "model": "local-fallback",
        }

    if not fresh_comp:
        digest_block["competitor_summary"] = "Подтверждённых публикаций конкурентов за период не найдено."
        digest_block["competitor_bullets"] = []

    archive_kept, _ = verified_archive([x for x in all_items if x["category"] == "competitor"], now, ISSUE_DAYS, ARCHIVE_DAYS)
    archive_kept = dedupe(archive_kept)
    with open("archive.json", "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": now.isoformat(),
            "updated_human": now.strftime("%d.%m.%Y %H:%M UTC"),
            "archive_days": ARCHIVE_DAYS,
            "total": len(archive_kept),
            "items": archive_kept,
        }, f, ensure_ascii=False, indent=2)
    print(f"[i] Архив по конкурентам (30 дней): {len(archive_kept)} новостей")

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

    week_ago = now - timedelta(days=ISSUE_DAYS)

    result = {
        "updated_at": now.isoformat(),
        "updated_human": now.strftime("%d.%m.%Y %H:%M UTC"),
        "period_from": week_ago.strftime("%d.%m.%Y"),
        "period_to": now.strftime("%d.%m.%Y"),
        "total": len(weekly_items),
        "fresh_total": len(weekly_items),
        "archive_total": len(archive_kept),
        "stats": {
            "market_fresh": len([x for x in weekly_items if x["category"] == "market"]),
            "competitor_fresh": len([x for x in weekly_items if x["category"] == "competitor"]),
            "client_fresh": len([x for x in weekly_items if x["category"] == "client"]),
            "companies_with_news": len({x["company"] for x in weekly_items if x["company"]}),
        },
        "digest": digest_block,
        "competitor_diagnostics": diagnostics,
        "items": weekly_items,
        "top_competitors": ranked,
    }

    with open("news.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    subject = f"PE Packaging Digest · {result['period_from']} — {result['period_to']}"
    html_body = build_email_html(result, digest_block, ranked)
    if os.getenv("SKIP_EMAIL", "").lower() not in ("1", "true", "yes"):
        send_email(subject, html_body)
    else:
        print("[i] Проверочный запуск: отправка письма отключена")

    print(
        f"Готово. За неделю: {len(weekly_items)} "
        f"(рынок {result['stats']['market_fresh']}, "
        f"конкуренты {result['stats']['competitor_fresh']}, "
        f"клиенты {result['stats']['client_fresh']}), "
        f"архив: {len(archive_kept)}, AI: {digest_block['ai_generated']}"
    )


if __name__ == "__main__":
    main()

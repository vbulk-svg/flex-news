"""Competitor monitoring: source dates, constrained URLs, RSS and diagnostics."""
import html
import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree as ET

import requests
from lxml import html as lh

UTC = timezone.utc
MONTHS = dict(zip('января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split(), range(1,13)))
DATE_PATTERN = re.compile(r'(?<!\d)(?:20\d{2}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?|\d{1,2}[./]\d{1,2}[./]20\d{2}|\d{1,2}\s+[а-яё]+,?\s+20\d{2})(?!\d)', re.I)
JUNK = re.compile(r'политик[аи].{0,30}(?:конфиденц|персональн)|пользовательское соглашение|cookie|согласие.{0,30}обработк|реквизиты|^контакты$|^вакансии$|^новости$|^читать(?: далее)?$|^подробнее$|^главная$|сайт сделан|сводные ведомости', re.I)
INDUSTRY = re.compile(r'упаков|пл[её]нк|полимер|полиэтилен|пластик|флекс|типограф|полиграф|packag|polymer|film|print|производств', re.I)
STRONG_ALIASES = {
    'ЗАО Данафлекс': ['Данафлекс', 'Danaflex'],
    'Данафлекс-нано': ['Данафлекс Нано', 'Danaflex Nano'],
    'Данафлекс-Алабуга': ['Данафлекс Алабуга', 'Danaflex Alabuga'],
    'Нова Ролл Пак': ['Нова Ролл Пак', 'Nova Roll Pack'],
    'Нова Ролл': ['Нова Ролл', 'NOVAROLL', 'Nova Roll'],
    'НТЛ': ['НТЛ Упаковка', 'NTL Packing', 'NTL Packaging'],
    'ТИКО': ['ТИКО-Пластик', 'Tiko Plastic', 'Tikoplastic'],
    'Таурас-пласт': ['Таурас-Пласт', 'Tauras Plast', 'Tauras-Plast'],
    'Конфлекс': ['Conflex'], 'Артфлекс': ['Artflex'],
    'Планета-Центр': ['Планета Центр', 'Planeta Centr'],
    'Импресс': ['Импресс Арт', 'Impress Art', 'IMPRESSGROUP'],
    'ИМПРЕСС ФЛЕКСИБЛЗ': ['Impress Flexibles'], 'ИМПРЕСС АРТ': ['Impress Art'],
    'Neopolis': ['NEOPOLIS', 'Неополис'],
    'Витон (tvoypaket)': ['Витон', 'tvoypaket'], 'Паксофтпластик': ['Packsoftplastic'],
    'ФСК (Флексо-Сервис)': ['Флексо-Сервис', 'Flexo Service'],
    'Переславль (Готэк-Полипак)': ['Готэк-Полипак', 'Монди Переславль'],
    'Арамиль (Монди)': ['Монди Арамиль'], 'Готэк Полипак': ['Готэк-Полипак'],
    'СоюзПолимер': ['Союз Полимер'], 'Унифлекс': ['Uniflex'],
}
AMBIGUOUS = {'НТЛ','ТИКО','Бора','Орфей','ФСК','Полипак','Мир упаковки','Контрольный пакет','Трансмаркет','НПК Технолог','Витон (tvoypaket)','Импресс','ДЗГУ','Дельта пак','Унифлекс','Неопак','Аст-групп','Лидер-Пак'}
# Known detail URL shapes; WordPress sources use article metadata or a dated card.
PATH_RULES = {
    'ntlpacking.ru': r'/news/[^/]+/?', 'tauras-pack.ru': r'/news/[^/]+/?',
    'novaroll.ru': r'/news/[^/]+/?', 'tikoplastic.com': r'/news/[^/]+/?',
    'conflex.ru': r'/about/news/[^/]+/?', 'planetacentr.ru': r'/news/news/[^/]+/?',
    'pouches.im-press.ru': r'/news/detail\.php', 'neopolis.company': r'/media-center/[^/]+/?',
    'tvoypaket.ru': r'/blog/post/[^/]+/?',
}
WP_HOSTS = {'artflex.ru','packsoftplastic.ru'}
TRACKING = {'utm_source','utm_medium','utm_campaign','utm_content','utm_term','gclid','fbclid','oc'}


def clean(value):
    return ' '.join(html.unescape(value or '').split())


def parse_date(value):
    if not value:
        return None
    value = clean(value)
    try:
        d = parsedate_to_datetime(value)
        if d:
            return (d if d.tzinfo else d.replace(tzinfo=UTC)).astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        pass
    match = DATE_PATTERN.search(value)
    if not match:
        return None
    t = match.group()
    try:
        if re.match(r'^20\d{2}-', t):
            d = datetime.fromisoformat(t.replace('Z','+00:00'))
        elif re.fullmatch(r'\d{1,2}[./]\d{1,2}[./]20\d{2}', t):
            day, month, year = map(int, re.split(r'[./]', t))
            d = datetime(year,month,day)
        else:
            day, month, year = t.replace(',','').lower().split()
            d = datetime(int(year), MONTHS[month], int(day))
        return (d if d.tzinfo else d.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, KeyError, OverflowError):
        return None


def age_status(dt, now, issue_days=7, archive_days=30):
    if dt is None or dt > now:
        return 'invalid_date'
    # Date-only publications cannot be placed more precisely than the day.
    if dt.date() < (now - timedelta(days=archive_days)).date():
        return 'old'
    return 'fresh' if dt.date() >= (now - timedelta(days=issue_days)).date() else 'archive'


def host(url):
    try: return (urlsplit(url).hostname or '').lower().removeprefix('www.')
    except (TypeError, ValueError): return ''


def canonical(url):
    try: p = urlsplit(url)
    except (TypeError, ValueError): return ''
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password:
        return ''
    query = [(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if k.lower() not in TRACKING]
    return urlunsplit((p.scheme,p.netloc,p.path or '/',urlencode(query),''))


def safe_detail(url, listing):
    if host(url) != host(listing) or not canonical(url):
        return False
    p = urlsplit(url)
    if p.path.rstrip('/') == urlsplit(listing).path.rstrip('/'):
        return False
    if re.search(r'\.(?:pdf|docx?|xlsx?|jpe?g|png|zip|svg|webp)$|/(?:wp-content|category|tag|catalog|product|produkci|kontakty|contacts|privacy|policy|page)/',p.path,re.I):
        return False
    if host(url) in PATH_RULES:
        if not re.fullmatch(PATH_RULES[host(url)],p.path,re.I): return False
        if host(url)=='pouches.im-press.ru':
            return any(k.lower()=='element_id' and v.isdigit() for k,v in parse_qsl(p.query))
        return not p.path.rstrip('/').split('/')[-1] in ('page','all','archive','index.php')
    return host(url) in WP_HOSTS and bool(p.path.strip('/'))


def text(node):
    return clean(node.text_content()) if node is not None else ''


def date_in_card(node):
    """Explicit date elements first; otherwise exactly one date in this small card."""
    for value in node.xpath('.//time[not(contains(@class,"updated")) and not(@itemprop="dateModified")]/@datetime | .//*[@itemprop="datePublished"]/@content | .//*[@itemprop="datePublished"]/@datetime'):
        dt = parse_date(value)
        if dt: return dt
    for el in node.xpath('.//time[not(contains(@class,"updated")) and not(@itemprop="dateModified")] | .//*[(contains(translate(@class,"DATE","date"),"date") or contains(@class,"published")) and not(contains(@class,"updated")) and not(@itemprop="dateModified")]'):
        dt = parse_date(text(el))
        if dt: return dt
    # Require a stand-alone date or a publication label. A date merely mentioned
    # in a headline (e.g. the date of a future trade show) is not publication evidence.
    candidates=[]
    for child in node.iter():
        if child.get("itemprop")=="dateModified" or "updated" in (child.get("class") or ""):
            continue
        value=text(child)
        if len(value)<=65 and re.fullmatch(DATE_PATTERN.pattern+r'\s*(?:г\.?|года)?',value,re.I):
            dt=parse_date(value)
            if dt: candidates.append(dt)
    raw=text(node)
    if len(raw)<=1500:
        match=re.search(r'(?:Новость|Опубликовано|Дата публикации)\s*:?\s*('+DATE_PATTERN.pattern+r')',raw,re.I)
        if match: candidates.append(parse_date(match.group(1)))
        leading=DATE_PATTERN.match(raw)
        if leading and len(raw)>len(leading.group()) and raw[len(leading.group()):].startswith(' '):
            candidates.append(parse_date(leading.group()))
    dates=set(candidates)-{None}
    return next(iter(dates)) if len(dates)==1 else None


def page_date(tree):
    for val in tree.xpath('//meta[@property="article:published_time" or @name="article:published_time" or @itemprop="datePublished"]/@content | //*[@itemprop="datePublished"]/@datetime'):
        dt = parse_date(val)
        if dt: return dt
    # JSON-LD publication only, never dateModified.
    for script in tree.xpath('//script[@type="application/ld+json"]/text()'):
        try: data=json.loads(script)
        except (ValueError,TypeError): continue
        def walk(o):
            if isinstance(o,list):
                for x in o: yield from walk(x)
            elif isinstance(o,dict):
                typ=o.get('@type',[]); typ=[typ] if isinstance(typ,str) else typ
                if any(t in ('Article','NewsArticle','BlogPosting','Report','TechArticle') for t in typ):
                    if o.get('datePublished'): yield o['datePublished']
                if '@graph' in o: yield from walk(o['@graph'])
                if 'mainEntity' in o: yield from walk(o['mainEntity'])
        for val in walk(data):
            dt=parse_date(val)
            if dt: return dt
    # A time element scoped to the article/heading area, not footer, news sidebar or updated date.
    for el in tree.xpath('//article//time[not(contains(@class,"updated")) and not(@itemprop="dateModified")] | //main//time[@itemprop="datePublished"] | //time[contains(@class,"published")]'):
        dt=parse_date(el.get('datetime') or text(el))
        if dt: return dt
    for h in tree.xpath('//h1')[:1]:
        parent=h.getparent()
        for el in list(h.itersiblings(preceding=True))[:2]+list(h.itersiblings())[:2]:
            value=text(el)
            if len(value)<100 and DATE_PATTERN.search(value) and not re.search(r'обнов|modified|updated',value,re.I):
                if re.fullmatch(r'(?:Москва,\s*|Опубликовано\s*:?\s*|Дата публикации\s*:?\s*)?'+DATE_PATTERN.pattern+r'\s*(?:г\.?|года)?',value,re.I):
                    return parse_date(value)
    return None


def title_from(anchor, card):
    headings=anchor.xpath('.//h2|.//h3|.//h4|.//h5') or card.xpath('.//h2|.//h3|.//h4|.//h5')
    candidates=[text(h) for h in headings]+[text(anchor),anchor.get('title','')]+anchor.xpath('.//img/@alt')
    for candidate in candidates:
        candidate=clean(DATE_PATTERN.sub(' ',candidate or ''))
        candidate=re.sub(r'^Новость\s+', '',candidate,flags=re.I)
        candidate=re.sub(r'\s+(?:текст превью|Читать(?: далее)?|Подробнее)$','',candidate,flags=re.I).strip(' —-')
        if 5<=len(candidate)<=260 and not JUNK.search(candidate): return candidate
    return ''


def identity(value):
    return re.sub(r'[^\w]+',' ',(value or '').casefold().replace('ё','е')).strip()


def aliases(company):
    base=re.sub(r'^(?:ЗАО|ООО|АО|ГК)\s+','',company,flags=re.I)
    return list(dict.fromkeys([base]+next((a for k,a in STRONG_ALIASES.items() if k.casefold()==company.casefold()),[])))


def matches_company(value, company, domain='', publisher=''):
    normalized=' '+identity(value)+' '
    exclusions={
        'Контрольный пакет': r'контрольн\w* пакет\w* акци',
        'Бора': r'борная кислота|ветер бора|бора.{0,15}ветер',
        'Орфей': r'театр|опера|миф|концерт|музык',
        'ТИКО': r'детск.{0,20}игруш|конструктор|грамматик',
        'ФСК (Флексо-Сервис)': r'девелопер|строительн.{0,20}компания|жилой комплекс',
    }
    if company in exclusions and re.search(exclusions[company],value,re.I): return False
    # Never infer a subsidiary from the holding name alone.
    for alias in aliases(company):
        a=identity(alias)
        if not a: continue
        # Match normal Russian case endings, but not inside unrelated words.
        pat=r'(?<!\w)'+re.escape(a)+r'(?:а|у|ом|е|ы|и|ов|ам|ами|ах)?(?!\w)'
        if re.search(pat,normalized):
            if company not in AMBIGUOUS or alias!=aliases(company)[0] or INDUSTRY.search(value):
                return True
    # Domain confirms publisher, not the presence of a company name in a third-party article.
    return bool(domain and host(publisher)==domain and (domain not in {'mondigroup.com','novaroll.ru'} or company=='Нова Ролл'))


def make_query(company, configured='', days=30):
    names=' OR '.join('"'+a.replace('"','')+'"' for a in aliases(company))
    query=f'({names})'
    if company in AMBIGUOUS:
        context='(упаковка OR плёнка OR полиграфия OR пластик OR packaging)'
        # Preserve configured qualifiers (e.g. Киров) for ambiguous names via a second OR branch.
        if configured:
            query=f'({query} {context} OR ({configured}))'
        else: query=f'{query} {context}'
    return query+f' when:{days}d'


def strip_source(title, source):
    title=clean(title)
    for sep in (' - ',' – ',' — '):
        if source and title.endswith(sep+source): return title[:-len(sep+source)].strip()
    return title


def xml_entries(content):
    root=ET.fromstring(content)
    def local(tag): return tag.rsplit('}',1)[-1]
    if local(root.tag).lower() not in ('rss','feed','rdf'): raise ValueError('Ответ не является RSS/Atom')
    for entry in root.iter():
        if local(entry.tag) not in ('item','entry'): continue
        fields={local(c.tag):c for c in entry}
        def val(*names):
            for k in names:
                if k in fields and fields[k].text: return fields[k].text
            return ''
        src=fields.get('source')
        link=val('link')
        if not link:
            link=next((c.get('href','') for c in entry if local(c.tag)=='link' and c.get('rel','alternate')=='alternate'),'')
        yield {'title':val('title'),'link':link,'published':val('pubDate','published','date'), 'summary':val('description','summary'), 'source':src.text or '' if src is not None else '', 'source_url':src.get('url','') if src is not None else ''}


def item(title, link, label, holding, dt, now, origin, query, classify, summary='', company=None, issue_days=7, archive_days=30):
    return {'title':title,'summary':summary,'link':link,'source':label,'published':dt.isoformat(),'published_human':dt.strftime('%d.%m.%Y'),'is_fresh':age_status(dt,now,issue_days,archive_days)=='fresh','category':'competitor','theme':classify(title+' '+summary),'company':company or label,'holding':holding,'query':query,'ai_written':False,'date_verified':True,'date_source':origin}


def parse_feed(content, label, holding, now, query, classify, domain='', official=False, issue_days=7, archive_days=30):
    counts=Counter(); out=[]
    for entry in list(xml_entries(content))[:70]:
        counts['entries']+=1
        title=strip_source(entry['title'],entry['source'])
        raw=entry['summary']; summary=clean(re.sub(r'<[^>]+>',' ',raw))
        if identity(title) in identity(summary) or len(summary)<40: summary=''
        link=canonical(entry['link']); dt=parse_date(entry['published'])
        if not title or JUNK.search(title) or not link or (official and host(link)!=domain): counts['junk']+=1; continue
        if not official and not matches_company(title+' '+summary,label,domain,entry['source_url']): counts['unmatched']+=1; continue
        status=age_status(dt,now,issue_days,archive_days); counts[status]+=1
        if status not in ('fresh','archive'): continue
        out.append(item(title,link,entry['source'] or label,holding,dt,now,'rss:published',query,classify,summary[:340],company=label,issue_days=issue_days,archive_days=archive_days))
    return out,counts


def html_tree(response):
    # Many Russian pages omit a transport charset. UTF-8 is common, but honour
    # explicit Windows-1251 pages if UTF-8 decoding is not valid.
    raw=response.content
    try:
        raw.decode('utf-8-sig')
        encoding='utf-8'
    except UnicodeDecodeError:
        enc=getattr(response,'encoding',None)
        encoding=enc if enc and enc.lower() not in ('iso-8859-1','ascii','utf-8') else None
    parser=lh.HTMLParser(encoding=encoding) if encoding else lh.HTMLParser()
    return lh.fromstring(raw,base_url=response.url,parser=parser)


def request(url, headers):
    resp=requests.get(url,headers=headers,timeout=(6,10),allow_redirects=True)
    resp.raise_for_status()
    return resp


def search_feed(label, holding, configured, domain, headers, now, classify, issue_days, archive_days, site_only=False):
    query=(f'site:{domain} when:{archive_days}d' if site_only else make_query(label,configured,archive_days))
    url='https://news.google.com/rss/search?'+urlencode({'q':query,'hl':'ru','gl':'RU','ceid':'RU:ru'})
    try:
        r=request(url,headers)
        items,counts=parse_feed(r.content,label,holding,now,query,classify,domain,False,issue_days,archive_days)
        return items, {'source':label,'type':'site-rss' if site_only else 'google-rss','status':'ok','query':query,**counts}
    except Exception as e:
        return [],{'source':label,'type':'google-rss','status':'error','query':query,'error':str(e)[:250]}


def direct_page(label, listing, holding, headers, now, classify, issue_days, archive_days):
    counts=Counter(); out=[]; seen=set(); page_fetches=0; deadline=time.monotonic()+50
    try:
        response=request(listing,headers)
        listing=response.url
        tree=html_tree(response)
        domain=host(listing)
        # Prefer site-advertised native feeds, when present.
        for href in tree.xpath('//link[contains(@rel,"alternate") and (contains(@type,"rss") or contains(@type,"atom"))]/@href')[:2]:
            feed_url=urljoin(listing,href)
            if host(feed_url)!=domain: continue
            try:
                feed=request(feed_url,headers)
                if host(feed.url)!=domain: continue
                got,ct=parse_feed(feed.content,label,holding,now,'direct-rss:'+feed_url,classify,domain,True,issue_days,archive_days)
                out.extend(got); counts.update({'native_'+k:v for k,v in ct.items()})
            except Exception: counts['native_errors']+=1
        for anchor in tree.xpath('//a[@href] | //*[@data-href or @data-url]'):
            href=anchor.get('href') or anchor.get('data-href') or anchor.get('data-url') or ''
            if not href or href.startswith('#'): continue
            full=canonical(urljoin(listing,href))
            if not full or full in seen or not safe_detail(full,listing): continue
            if anchor.xpath('ancestor::nav|ancestor::footer|ancestor::header'): continue
            # WordPress links without a known detail path must be in an article/card or a dated listing item.
            card=anchor; listing_dt=date_in_card(anchor)
            for parent in list(anchor.iterancestors())[:3]:
                if parent.tag in ('body','html','main','section','nav','footer','header'): break
                links={canonical(urljoin(listing,v)) for v in parent.xpath('.//a/@href') if safe_detail(urljoin(listing,v),listing)}
                if links-{full}: break
                card=parent
                if not listing_dt: listing_dt=date_in_card(card)
                if listing_dt: break
            if host(listing) in WP_HOSTS and not listing_dt and not card.xpath('ancestor-or-self::article') and not anchor.xpath('ancestor::main|ancestor::*[contains(@class,"post") or contains(@class,"news")]'): continue
            title=title_from(anchor,card)
            # Some sites use an image-only link or button; article title can supply it.
            if title and JUNK.search(title): continue
            seen.add(full); counts['candidates']+=1
            # Old dated listing cards need not cost a new request.
            if age_status(listing_dt,now,issue_days,archive_days)=='old': counts['old']+=1; continue
            dt=None; page_title=''; summary=''; verified_article=False
            if page_fetches<24 and time.monotonic()<deadline:
                page_fetches+=1
                try:
                    detail=request(full,headers)
                    if host(detail.url)!=domain or not safe_detail(detail.url,listing): counts['redirect_rejected']+=1; continue
                    doc=html_tree(detail)
                    dt=page_date(doc)
                    h=doc.xpath('//h1'); page_title=text(h[0]) if h else ''
                    desc=doc.xpath('//meta[@property="og:description"]/@content')
                    summary=clean(desc[0])[:340] if desc else ''
                    verified_article=bool(dt and page_title)
                except Exception: counts['article_errors']+=1
            elif not listing_dt:
                counts['budget_exhausted']+=1
            # Date in an unambiguous linked listing card is also evidence.
            if dt is None: dt=listing_dt
            title=page_title or title
            if not title or JUNK.search(title) or len(title)>260: counts['junk']+=1; continue
            if domain in WP_HOSTS and not (verified_article or listing_dt): counts['undated']+=1; continue
            status=age_status(dt,now,issue_days,archive_days); counts[status]+=1
            if status not in ('fresh','archive'): continue
            out.append(item(title,full,label,holding,dt,now,'article:published' if verified_article else 'listing:published','direct:'+listing,classify,summary,issue_days=issue_days,archive_days=archive_days))
        status=('partial' if counts['article_errors'] or counts['budget_exhausted'] or counts['native_errors'] else 'ok') if counts['candidates'] or out else 'no_candidates'
        return out, {'source':label,'type':'official','url':listing,'status':status,**counts}
    except Exception as e:
        return out,{'source':label,'type':'official','url':listing,'status':'error','error':str(e)[:250],**counts}


def collect_competitors(flat, direct_sources, headers, classify, now, issue_days=7, archive_days=30):
    # Same official group names get one feed; all configured company names are covered.
    jobs=[]; seen=set()
    for label,url,holding in direct_sources:
        jobs.append((direct_page,(label,url,holding,headers,now,classify,issue_days,archive_days)))
    for c in flat:
        label=c['name']; d=host(c.get('site',''))
        if label=='ЗАО Данафлекс': d='danaflex-group.com'
        seen.add(identity(label))
        jobs.append((search_feed,(label,c['_holding'],c.get('query',''),d,headers,now,classify,issue_days,archive_days)))
        if label=='ЗАО Данафлекс':
            jobs.append((search_feed,(label,c['_holding'],'',d,headers,now,classify,issue_days,archive_days,True)))
    for label,url,holding in direct_sources:
        if identity(label) not in seen:
            jobs.append((search_feed,(label,holding,'',host(url),headers,now,classify,issue_days,archive_days)))
        if label in ('Neopolis','Нова Ролл'):
            jobs.append((search_feed,(label,holding,'',host(url),headers,now,classify,issue_days,archive_days,True)))
    # Limited parallelism keeps collection within the existing Actions time budget.
    items=[]; diag=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=[pool.submit(fn,*args) for fn,args in jobs]
        for future in results:
            got,state=future.result(); items.extend(got); diag.append(state)
            print('[monitor] '+json.dumps(state,ensure_ascii=False),flush=True)
    return items,diag


def verified_archive(items, now, issue_days=7, archive_days=30):
    out=[]; rejected=0
    for row in items:
        dt=parse_date(row.get('published'))
        if (row.get('category')!='competitor' or row.get('date_verified') is not True or JUNK.search(row.get('title','')) or not canonical(row.get('link','')) or age_status(dt,now,issue_days,archive_days) not in ('fresh','archive')):
            rejected+=1; continue
        out.append({**row,'is_fresh':age_status(dt,now,issue_days,archive_days)=='fresh'})
    return out,rejected

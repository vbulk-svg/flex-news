import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from lxml import html
import competitor as c

NOW=datetime(2026,12,18,12,tzinfo=timezone.utc)
CLASSIFY=lambda text:'Общие новости отрасли'

class CollectorTests(unittest.TestCase):
    def test_date_formats(self):
        expected=datetime(2026,12,15,tzinfo=timezone.utc)
        for value in ('15.12.2026','15/12/2026','15 декабря 2026','15 декабря, 2026','2026-12-15','Tue, 15 Dec 2026 00:00:00 GMT'):
            with self.subTest(value=value): self.assertEqual(c.parse_date(value),expected)
        self.assertEqual(c.parse_date('2026-12-15T03:00:00+03:00'),expected)
        self.assertIsNone(c.parse_date('31.02.2026'))
        self.assertIsNone(c.parse_date('2026'))

    def test_week_and_archive(self):
        for value,status in [('11.12.2026','fresh'),('10.12.2026','archive'),('18.11.2026','archive'),('17.11.2026','old'),('19.12.2026','invalid_date'),('','invalid_date')]:
            with self.subTest(value=value): self.assertEqual(c.age_status(c.parse_date(value),NOW),status)

    def test_structured_publication_not_update(self):
        tree=html.fromstring('''<html><head><meta property="article:published_time" content="2026-12-14T09:30:00+03:00"><meta property="article:modified_time" content="2026-12-18T00:00:00Z"></head><body></body></html>''')
        self.assertEqual(c.page_date(tree),datetime(2026,12,14,6,30,tzinfo=timezone.utc))
        tree=html.fromstring('<script type="application/ld+json">{"@graph":[{"@type":"NewsArticle","datePublished":"2026-11-25","dateModified":"2026-12-18"}]}</script>')
        self.assertEqual(c.page_date(tree),c.parse_date('25.11.2026'))
        tree=html.fromstring('<script type="application/ld+json">{"@type":"NewsArticle","dateModified":"2026-12-18"}</script>')
        self.assertIsNone(c.page_date(tree))

    def test_company_aliases(self):
        self.assertTrue(c.matches_company('DANAFLEX расширяет выпуск пленки','ЗАО Данафлекс'))
        self.assertTrue(c.matches_company('Новая машина на заводе «Конфлекса»','Конфлекс'))
        self.assertTrue(c.matches_company('NOVAROLL запускает производство','Нова Ролл'))
        self.assertFalse(c.matches_company('Данафлекс расширяет производство','Конфлекс'))
        self.assertFalse(c.matches_company('Бора — сильный ветер','Бора'))
        self.assertFalse(c.matches_company('контрольный пакет акций','Контрольный пакет'))
        self.assertTrue(c.matches_company('НТЛ Упаковка сообщает','НТЛ'))
        self.assertIn('Киров',c.make_query('Бора','Бора Киров упаковка'))

    def test_url_filter(self):
        listing='https://ntlpacking.ru/news/'
        self.assertTrue(c.safe_detail('https://ntlpacking.ru/news/slug/',listing))
        for link in ['https://ntlpacking.ru/news/','https://ntlpacking.ru/catalog/item/','https://other.ru/news/slug/','https://ntlpacking.ru/news/rules.pdf','https://ntlpacking.ru/news/?PAGEN_1=2']:
            self.assertFalse(c.safe_detail(link,listing),link)
        self.assertTrue(c.safe_detail('https://pouches.im-press.ru/news/detail.php?ELEMENT_ID=171','https://pouches.im-press.ru/news/'))
        self.assertEqual(c.canonical('https://conflex.ru/about/news/x/?utm_source=abc#top'),'https://conflex.ru/about/news/x/')

    def test_rss_requires_publication_date(self):
        xml='''<rss><channel>
        <item><title>Конфлекс запустил линию - СМИ</title><link>https://news.google.com/rss/articles/one?oc=5</link><pubDate>Tue, 15 Dec 2026 08:00:00 GMT</pubDate><source url="https://example.com">СМИ</source></item>
        <item><title>Конфлекс выпустил пленку</title><link>https://example.com/old</link><pubDate>Wed, 25 Nov 2026 00:00:00 GMT</pubDate></item>
        <item><title>Конфлекс модернизировал завод</title><link>https://example.com/undated</link></item>
        <item><title>Данафлекс расширяет производство</title><link>https://example.com/other</link><pubDate>Tue, 15 Dec 2026 00:00:00 GMT</pubDate></item>
        <item><title>Конфлекс предстоящий запуск</title><link>https://example.com/future</link><pubDate>Sat, 19 Dec 2026 00:00:00 GMT</pubDate></item>
        </channel></rss>'''
        rows,counts=c.parse_feed(xml,'Конфлекс','Данафлекс',NOW,'test',CLASSIFY)
        self.assertEqual(len(rows),2); self.assertEqual(counts['invalid_date'],2); self.assertEqual(counts['unmatched'],1)
        self.assertEqual(rows[0]['title'],'Конфлекс запустил линию'); self.assertTrue(rows[0]['is_fresh']); self.assertFalse(rows[1]['is_fresh'])
        self.assertTrue(all(x['date_verified'] for x in rows))

    def test_native_atom_uses_published_not_updated(self):
        xml='''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Новая линия</title><link href="https://conflex.ru/about/news/line/"/><published>2026-12-15T00:00:00Z</published></entry><entry><title>Модернизация</title><link href="https://conflex.ru/about/news/old/"/><updated>2026-12-18T00:00:00Z</updated></entry></feed>'''
        rows,counts=c.parse_feed(xml,'Конфлекс','Данафлекс',NOW,'native',CLASSIFY,'conflex.ru',True)
        self.assertEqual([x['title'] for x in rows],['Новая линия']); self.assertEqual(counts['invalid_date'],1)

    @patch('competitor.request')
    def test_direct_page_image_short_title_and_old_news(self,req):
        listing='https://novaroll.ru/news/'
        pages={listing:'''<html><body><nav><a href="/news/">Новости</a><a href="https://external.org/news/abc">Другая компания</a></nav><main>
        <div><a href="/news/3971/"><img alt="Команда NOVAROLL на выставке"/></a><time datetime="2026-11-25">25.11.2026</time></div>
        <div><a href="/news/short/">Новая линия</a><time datetime="2026-12-15">15.12.2026</time></div>
        <div><a href="/news/ancient/">Старая статья</a><time datetime="2025-11-15">15.11.2025</time></div>
        <div><a href="/news/nodate/">Без даты</a></div>
        <div><a href="/product/a/">Карточка товара</a></div>
        <a href="/news/?PAGEN_1=2">2</a></main></body></html>''',
        listing+'3971/':'<html><head><meta property="article:published_time" content="2026-11-25"/></head><body><h1>Команда NOVAROLL на выставке</h1></body></html>',
        listing+'short/':'<html><head><meta property="article:published_time" content="2026-12-15"/></head><body><h1>Новая линия</h1></body></html>',
        listing+'nodate/':'<html><body><h1>Без даты</h1></body></html>'}
        req.side_effect=lambda url,headers:SimpleNamespace(url=url,content=pages[url].encode())
        rows,diag=c.direct_page('Нова Ролл',listing,'Нова Ролл',{},NOW,CLASSIFY,7,30)
        self.assertEqual(diag['status'],'ok'); self.assertEqual(diag['old'],1); self.assertEqual(diag['invalid_date'],1)
        self.assertEqual(len(rows),2); self.assertEqual(sum(r['is_fresh'] for r in rows),1)
        self.assertEqual(rows[1]['title'],'Новая линия'); self.assertEqual(rows[0]['published_human'],'25.11.2026')

    def test_archive_quarantines_legacy_and_refreshes(self):
        common={'title':'Новая линия','category':'competitor','link':'https://example.com/news/1','published':'2026-12-15T00:00:00+00:00','is_fresh':False}
        rows,rejected=c.verified_archive([common,{**common,'date_verified':True},{**common,'date_verified':True,'title':'Пользовательское соглашение'}],NOW)
        self.assertEqual(rejected,2); self.assertEqual(len(rows),1); self.assertTrue(rows[0]['is_fresh'])

    def test_headline_event_date_not_publication(self):
        a=html.fromstring('<a href="/news/launch/">Открытие выставки 15.12.2026</a>')
        self.assertIsNone(c.date_in_card(a))

    def test_rss_invalid_response_not_success(self):
        with self.assertRaises(ValueError):
            c.parse_feed('<html><body>Denied</body></html>','Нова Ролл','Нова Ролл',NOW,'test',CLASSIFY)

    @patch('competitor.request',side_effect=RuntimeError('HTTP 503'))
    def test_source_error_distinct_from_empty(self, req):
        rows,diag=c.search_feed('Нова Ролл','Нова Ролл','','novaroll.ru',{},NOW,CLASSIFY,7,30)
        self.assertEqual(rows,[]); self.assertEqual(diag['status'],'error')

if __name__=='__main__': unittest.main()

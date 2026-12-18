"""Offline integration: mock all external IO, exercise the real digest writer."""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import competitor as c

# Local offline environment may lack the old market/client parser dependencies.
# GitHub Actions installs the real packages. Integration tests stub network-facing
# functions in either case, never the new competitor HTML/RSS code.
if importlib.util.find_spec('feedparser') is None:
    sys.modules['feedparser']=types.ModuleType('feedparser')
if importlib.util.find_spec('bs4') is None:
    mod=types.ModuleType('bs4'); mod.BeautifulSoup=None; sys.modules['bs4']=mod
import collect

class DigestIntegration(unittest.TestCase):
    def test_main_json_contract_and_archive(self):
        now=datetime.now(timezone.utc)
        fresh=c.item('Тест: новая линия','https://example.com/news/new','Конфлекс','Данафлекс',now-timedelta(days=2),now,'article:published','fixture',collect.classify_theme)
        old=c.item('Тест: старая публикация','https://example.com/news/old','Конфлекс','Данафлекс',now-timedelta(days=12),now,'rss:published','fixture',collect.classify_theme)
        market={**fresh,'category':'market','company':'','holding':'','source':'СМИ'}
        legacy={**fresh,'title':'Политика конфиденциальности','link':'https://example.com/privacy','date_verified':False}
        with tempfile.TemporaryDirectory() as tmp:
            previous=os.getcwd(); os.chdir(tmp)
            try:
                Path('companies.json').write_text(json.dumps({'holdings':[{'holding':'Данафлекс','companies':[{'name':'Конфлекс','revenue_2025':100,'site':'https://conflex.ru/'}]}]}))
                Path('archive.json').write_text(json.dumps({'items':[legacy]}))
                with patch.object(collect,'fetch_direct_page',return_value=[]), patch.object(collect,'fetch_feed',return_value=[market]), patch.object(collect,'collect_competitors',return_value=([fresh,old],[{'source':'Конфлекс','status':'ok','fresh':1,'archive':1}])), patch.object(collect,'call_groq',return_value=(None,None)), patch.object(collect,'enrich_leads',side_effect=lambda x:x), patch.object(collect,'send_email') as email, patch.object(collect.time,'sleep'), patch.dict(os.environ,{'SKIP_EMAIL':'true'}), contextlib.redirect_stdout(io.StringIO()):
                    collect.main()
                news=json.loads(Path('news.json').read_text()); archive=json.loads(Path('archive.json').read_text())
                self.assertEqual(news['stats']['competitor_fresh'],1)
                self.assertEqual(news['stats']['market_fresh'],0) # duplicate retained as competitor
                self.assertEqual(news['fresh_total'],len(news['items']))
                self.assertEqual(news['archive_total'],2); self.assertEqual(archive['total'],len(archive['items']))
                self.assertEqual(archive['archive_days'],30)
                self.assertEqual({x['title'] for x in archive['items']},{fresh['title'],old['title']})
                self.assertTrue(news['items'][0]['is_fresh']); self.assertFalse(archive['items'][1]['is_fresh'])
                self.assertEqual(news['top_competitors'][0]['name'],'Конфлекс')
                self.assertIn('competitor_diagnostics',news); email.assert_not_called()
            finally: os.chdir(previous)

    def test_all_sources_failed_keeps_previous_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous=os.getcwd(); os.chdir(tmp)
            try:
                Path('companies.json').write_text('{"holdings":[]}')
                Path('archive.json').write_text('{"items":[]}')
                Path('news.json').write_text('{"old":true}')
                with patch.object(collect,'fetch_direct_page',return_value=[]), patch.object(collect,'fetch_feed',return_value=[]), patch.object(collect,'collect_competitors',return_value=([],[{'source':'X','status':'error'}])), patch.object(collect.time,'sleep'), contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaises(RuntimeError): collect.main()
                self.assertEqual(Path('news.json').read_text(),'{"old":true}')
                self.assertEqual(Path('archive.json').read_text(),'{"items":[]}')
            finally: os.chdir(previous)

if __name__=='__main__': unittest.main()

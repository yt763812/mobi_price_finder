"""Rate source contracts, date handling, failover and atomic cache semantics."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import bsb_rate as db
import myfin_rate as src

DAY = date(2026, 12, 26)
NOW = datetime(2026, 12, 25, 22, 38, tzinfo=timezone.utc)
MYFIN = '''<h1>Курсы валют банков <span>Минска</span> на 26 декабря 2026</h1>
<table><tr><td>Другой Банк</td><td>3.001</td><td>3.004</td></tr>
<tr><td><span>БСБ Банк</span><div>* лучший курс покупки USD в <span>4</span> отделениях</div></td>
<td><span>3.003</span></td><td><span>3.009*</span></td><td>3.205</td><td>3.212</td></tr></table>'''
THEMONEY = '''<h1>БСБ Банк</h1><table data-bank-today="cash">
<caption>БСБ Банк<!-- --> · <!-- -->В кассе</caption>
<thead><tr><th>Валюта</th><th>Банк покупает, BYN</th><th>Банк продает, BYN</th><th>Обновлено</th></tr></thead>
<tbody><tr><th><a><span>USD</span> <span>Доллар США</span></a></th><td>3,001</td><td>3,009</td>
<td><time dateTime="2026-12-25T21:10:33.345Z">00:10</time></td></tr>
<tr><th>EUR Евро</th><td>3,205</td><td>3,22</td><td>00:10</td></tr></tbody></table>'''


class SourceTests(unittest.TestCase):
    def test_myfin_today_and_correct_column(self):
        self.assertEqual(src.parse_bsb_usd_sale(MYFIN, day=DAY), D('3.009'))

    def test_myfin_rejects_stale_unrelated_bank_and_reversed_rates(self):
        for h in (MYFIN.replace('26 декабря','25 декабря'), MYFIN.replace('БСБ Банк','Другой Банк'),
                  MYFIN.replace('3.009*','2.999')):
            with self.subTest(h=h), self.assertRaises(ValueError):
                src.parse_bsb_usd_sale(h, day=DAY)

    def test_themoney_utc_yesterday_is_today_in_minsk(self):
        quote = src.parse_themoney_bsb_usd_sale(THEMONEY, now=NOW)
        self.assertEqual(quote.rate, D('3.009'))
        self.assertEqual(quote.observed_at.astimezone(src.MINSK).date(), DAY)

    def test_reject_stale_future_or_uncertain_themoney(self):
        for h in (THEMONEY.replace('25T21:10','25T20:10'), THEMONEY.replace('25T21:10','26T21:10'),
                  THEMONEY.replace('dateTime=', 'unknown='), THEMONEY.replace('data-bank-today="cash"','data-bank-today="card"'),
                  THEMONEY.replace('В кассе','По карте'), THEMONEY.replace('Банк продает, BYN','Банк покупает, BYN'),
                  THEMONEY.replace('USD</span>', 'EUR</span>'), THEMONEY.replace('3,009','2,999'),
                  THEMONEY.replace('БСБ Банк','Другой банк')):
            with self.subTest(h=h), self.assertRaises(ValueError):
                src.parse_themoney_bsb_usd_sale(h, now=NOW)

    def test_http_423_falls_back_to_cash_sell_quote(self):
        expected = src.parse_themoney_bsb_usd_sale(THEMONEY, now=NOW)
        with patch.object(src, 'fetch_bsb_usd_sale', side_effect=HTTPError(src.MYFIN_URL,423,'Locked',{},None)), \
             patch.object(src, 'fetch_themoney_bsb_usd_sale', return_value=expected) as reserve:
            self.assertEqual(src.fetch_supported_rate(), expected)
            reserve.assert_called_once()

    def test_primary_success_does_not_request_reserve(self):
        with patch.object(src, 'fetch_bsb_usd_sale', return_value=D('3.009')), \
             patch.object(src, 'fetch_themoney_bsb_usd_sale') as reserve:
            self.assertEqual(src.fetch_supported_rate().rate, D('3.009'))
            reserve.assert_not_called()

    def test_neither_source_is_usable(self):
        with patch.object(src,'fetch_bsb_usd_sale',side_effect=ValueError('bad')), \
             patch.object(src,'fetch_themoney_bsb_usd_sale',side_effect=ValueError('stale')):
            with self.assertRaises(ValueError): src.fetch_supported_rate()

    def test_manual_rate_validation(self):
        for invalid in ('NaN','Infinity','0','-3','30','3.009000001'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError): src.validate_rate(invalid)
        self.assertEqual(src.validate_rate('3,009'), D('3.009'))


class MemoryDB:
    def __init__(self):
        self.rows = {}
        self.events = []
    def __enter__(self): return self
    def __exit__(self, *exc): pass
    def execute(self, sql, args=()):
        text = ' '.join(sql.split())
        row = None
        if text.startswith('SELECT rate_date'):
            row = self.rows.get(args[0])
        elif text.startswith('INSERT INTO bsb_exchange_rates('):
            row = (*args, NOW + timedelta(seconds=len(self.events)))
            self.rows[args[0]] = row
        elif text.startswith('INSERT INTO bsb_exchange_rate_events'):
            self.events.append(args)
        elif not text.startswith(('CREATE TABLE','SELECT pg_advisory_xact_lock')):
            raise AssertionError(text)
        return SimpleNamespace(fetchone=lambda: row)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.memory = MemoryDB()
        for p in (patch.object(db,'_connect',return_value=self.memory), patch.object(db,'today',return_value=DAY),
                  patch.object(db,'_retry_after',0.0), patch.object(db,'_retry_day',None)):
            p.start(); self.addCleanup(p.stop)
        self.current = src.SourceQuote(D('3.009'),'TheMoney',NOW)

    def test_reserve_saved_and_reused_by_both_consumers_and_audited(self):
        with patch.object(db,'fetch_supported_rate',return_value=self.current) as fetch:
            q = db.get_quote()
            self.assertEqual(db.get_quote(),q)
            self.assertEqual(db.get_quote(fetch=False),q)
            fetch.assert_called_once()
        self.assertEqual(q.rate,D('3.009'))
        self.assertEqual(len(self.memory.events),1)
        self.assertEqual(self.memory.events[0][3:5],('TheMoney',NOW))

    def test_old_cache_never_used_for_today_and_failure_does_not_write(self):
        yesterday = DAY-timedelta(days=1)
        self.memory.rows[yesterday]=(yesterday,D('3.05'),'Myfin',NOW-timedelta(days=1))
        with patch.object(db,'fetch_supported_rate',side_effect=ValueError('not available')) as fetch:
            self.assertIsNone(db.get_quote())
            self.assertIsNone(db.get_quote())
            fetch.assert_called_once()  # bounded automatic retries
        self.assertNotIn(DAY,self.memory.rows)
        self.assertEqual(db.get_quote(yesterday).rate,D('3.05'))
        self.assertEqual(self.memory.events,[])

    def test_manual_rate_visible_to_both_and_fails_closed_at_midnight(self):
        q = db.set_manual_rate('3,04', actor_id=123, day=DAY)
        self.assertEqual(db.get_quote(),q)
        self.assertEqual(self.memory.events[0][5],'123')
        with patch.object(db,'today',return_value=DAY+timedelta(days=1)), \
             patch.object(db,'fetch_supported_rate',side_effect=ValueError('offline')):
            self.assertIsNone(db.get_quote())
            with self.assertRaises(ValueError): db.set_manual_rate('3,04',day=DAY)

    def test_explicit_refresh_updates_today_but_failure_keeps_previous(self):
        old = db.set_manual_rate('3.04',actor_id=123)
        with patch.object(db,'fetch_supported_rate',side_effect=ValueError('offline')):
            self.assertIsNone(db.get_quote(refresh=True))
        self.assertEqual(db.get_quote(),old)
        with patch.object(db,'fetch_supported_rate',return_value=self.current):
            self.assertEqual(db.get_quote(refresh=True).rate,D('3.009'))
        self.assertEqual(self.memory.events[-1][2],D('3.04'))

    def test_automatic_fetch_cannot_overwrite_concurrent_manual_confirmation(self):
        def concurrent():
            db.set_manual_rate('3.08',actor_id=123)
            return self.current
        with patch.object(db,'fetch_supported_rate',side_effect=concurrent):
            self.assertEqual(db.get_quote().rate,D('3.08'))
        self.assertEqual(len(self.memory.events),1)

    def test_refresh_cannot_overwrite_concurrent_manual_confirmation(self):
        db.set_manual_rate('3.04',actor_id=123)
        def concurrent():
            db.set_manual_rate('3.08',actor_id=123)
            return self.current
        with patch.object(db,'fetch_supported_rate',side_effect=concurrent):
            self.assertEqual(db.get_quote(refresh=True).rate,D('3.08'))
        self.assertEqual(len(self.memory.events),2)

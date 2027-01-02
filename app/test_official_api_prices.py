"""API USD isolation, historic accounting and compact pricing navigation."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import copy,json,sqlite3,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from PySide6.QtWidgets import QApplication,QWidget,QPushButton
from PySide6.QtCore import QEvent
from official_api_prices import ApiPriceCache,OfficialApiPrices,parse_document,PriceBook,DOCUMENT
from test_official_credit_rates import Network,Reply,DOC as CREDIT_DOC

APP=QApplication.instance() or QApplication([])
DOC=b'''# Pricing
Prices per 1M tokens.
### Standard pricing data
| Model | Short context input | Short context output | Short context cached input | Short context 30m write | Short context 12h write | Long context input | Long context output | Long context cached input | Long context 30m write | Long context 12h write |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gpt-6.1-sol | $2.00 | $10.00 | $0.10 | $2.50 | $5.00 | $4.00 | $15.00 | $0.20 | $5.00 | $10.00 |
| gpt-5.5-pro (<272K context length) | $30.00 | $180.00 | - | - | - | $60.00 | $270.00 | - | - | - |

| Model | Input | Output | Cached input |
| --- | --- | --- | --- |
| gpt-4.1 | $2.00 | $8.00 | $0.50 |
### Fast pricing data
| Model | Input | Output | Cached input |
| --- | --- | --- | --- |
| gpt-6.1-sol | $999 | $999 | $999 |
'''

class NewModelPricingTests(unittest.TestCase):
    def test_only_the_first_matching_price_fills_the_gap_before_discovery(self):
        from official_api_prices import historical_rate
        model='gpt-77-new'
        history=dict(manual={},builtin={},versions=[
            dict(observed_at=10,rates={'gpt-77':dict(rates=[1,.1,3])}),
            dict(observed_at=20,rates={model:dict(rates=[2,.2,6])}),
            dict(observed_at=30,rates={model:dict(rates=[4,.4,12])})])
        original=copy.deepcopy(history)
        book=PriceBook(history)
        for stamp in (1,10,19,20,29,30,31):
            expected=(2,.2,6) if stamp<30 else (4,.4,12)
            self.assertEqual(book.rate(model+'-2027-01-01',stamp),expected)
            self.assertEqual(historical_rate(model,stamp,history),expected)
            self.assertIsNone(book.rate(model+'-custom',stamp))
        self.assertEqual(history,original)
        for manual in ([0,0,0],[None,None,None]):
            history['manual'][model]=manual
            self.assertEqual(PriceBook(history).rate(model,1),None if manual[0] is None else tuple(manual))

    def test_first_partial_price_cannot_borrow_a_later_cache_rate(self):
        model='gpt-77-new'
        book=PriceBook(dict(manual={},builtin={},versions=[
            dict(observed_at=10,rates={model:dict(rates=[3,None,6])}),
            dict(observed_at=20,rates={model:dict(rates=[4,.4,12])})]))
        for stamp in (1,10,19):
            self.assertEqual(book.rate(model,stamp,0),(3,0,6))
            self.assertIsNone(book.rate(model,stamp,1))
            self.assertIsNone(book.rate(model,stamp,None))
        self.assertEqual(book.rate(model,20,1),(4,.4,12))

    def test_explicit_dated_manual_price_is_kept_for_only_that_model(self):
        from project_cost import rate
        model='gpt-77-new'
        dated=model+'-2027-01-01'
        history=dict(manual={dated:[0,0,0]},builtin={},versions=[
            dict(observed_at=20,rates={model:dict(rates=[2,.2,6])})])
        book=PriceBook(history)
        for stamp in (10,30):
            self.assertEqual(book.rate(dated,stamp),(0,0,0))
            self.assertEqual(rate(dated,stamp=stamp,history=history),(0,0,0))
            self.assertEqual(book.rate(model+'-2027-01-02',stamp),(2,.2,6))

    def test_astra_before_and_after_first_observation_and_explicit_manual_price(self):
        from project_cost import RATES
        model='gpt-6.3-astra'
        history=dict(manual={},builtin=RATES,versions=[dict(observed_at=100,rates={model:dict(rates=[9,.5,45])})])
        book=PriceBook(history)
        self.assertEqual(book.rate(model,99),(8,.4,40))
        self.assertEqual(book.rate(model,100),(9,.5,45))
        history['manual'][model]=[0,0,0]
        book=PriceBook(history)
        self.assertEqual(book.rate(model,99),(0,0,0))
        self.assertEqual(book.rate(model,101),(0,0,0))
        self.assertIsNone(book.rate('gpt-6.3-astra-custom',101))

    def test_upgrade_backfills_verified_launch_rates_in_old_cache(self):
        from official_api_prices import price_history
        from project_cost import RATES
        cached=dict(baseline={'gpt-6.1-sol':[1,.05,5]},versions=[])
        with patch('official_api_prices.catalogue',return_value=cached):
            book=PriceBook(price_history({},RATES))
        self.assertEqual(book.rate('gpt-6.2-astra',1795000000),(8,.4,40))
        self.assertEqual(book.rate('gpt-6.2-sol',1795000000),(2,.1,10))
        self.assertEqual(book.rate('gpt-6.3-astra-2026-12-11',1797200000),(8,.4,40))
        self.assertIsNone(book.rate('codex-auto-review',1797200000))
        self.assertEqual(book.rate('gpt-6.1-sol',1795000000),(1,.05,5))

    def test_new_model_checks_once_and_network_failure_retries(self):
        now=[1800000000.]
        service=OfficialApiPrices(Path('unused-price-test.json'),clock=lambda:now[0],network=Network())
        self.addCleanup(service.deleteLater)
        service.cache.data=ApiPriceCache.empty()
        service.cache.data.update(checked_at=now[0]-20,attempted_at=now[0]-20)
        with patch.object(service,'request') as request:
            service.observe_models(['gpt-6.1-sol'])
            request.assert_not_called()
            service.observe_models(['gpt-6.3-sol-2026-11-19'])
            request.assert_called_once()
            service.cache.data['attempted_at']=now[0]
            now[0]+=60;service.observe_models(['gpt-6.3-sol'])
            request.assert_called_once()
            now[0]+=service.RETRY_SECONDS;service.ensure_due()
            self.assertEqual(request.call_count,2)


class ApiPricesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.file=self.root/'api.json';self.now=1800000000.;self.network=Network();self.network.next=Reply(DOC,url=DOCUMENT)
        self.service=OfficialApiPrices(self.file,clock=lambda:self.now,network=self.network)
        self.addCleanup(self.service.close);self.addCleanup(self.service.deleteLater)
        self.path_patch=patch('official_api_prices.cache_path',return_value=self.file);self.path_patch.start();self.addCleanup(self.path_patch.stop)
        self.prefs_patch=patch('cost_preferences.path',return_value=self.root/'prefs.json');self.prefs_patch.start();self.addCleanup(self.prefs_patch.stop)
    def test_only_standard_short_context_usd_is_selected(self):
        rates=parse_document(DOC)
        self.assertEqual(rates['gpt-6.1-sol']['rates'],[2,.1,10])
        self.assertEqual(rates['gpt-5.5-pro']['rates'],[30,None,180])
        self.assertEqual(len(rates),3)
        with self.assertRaises(ValueError):parse_document(CREDIT_DOC)
        for raw in [DOC.replace(b'Standard pricing data',b'Batch pricing data'),DOC.replace(b'$2.00',b'2 credits',1),
                    DOC.replace(b'Short context input',b'Long context input',1),DOC.replace(b'$0.10',b'$999',1)]:
            with self.assertRaises(ValueError):parse_document(raw)
    def test_api_and_credit_caches_cannot_be_interchanged(self):
        from official_credit_rates import RateCache,parse_document as credits
        cache=RateCache(self.file);cache.accept(credits(CREDIT_DOC),self.now)
        self.assertTrue(ApiPriceCache(self.file).invalid)
        self.service.cache.accept(parse_document(DOC),self.now)
        self.assertTrue(RateCache(self.file).invalid)
    def test_standard_table_splits_heading_and_truncation(self):
        prefix=b'Prices per 1M tokens\n## Standard pricing data\n'
        header=b'| Model | Input | Output | Cached input |\n|---|---|---|---|\n'
        rows=[f'| gpt-{n} | $1 | $2 | $0.1 |\n'.encode() for n in range(4)]
        for i in range(3):
            rates=parse_document(prefix+header+b''.join(rows[:4-i])+b''.join(b'\n'+header+r for r in rows[4-i:]))
            self.service.cache.accept(rates,self.now+i)
        self.assertEqual(len(self.service.cache.data['versions']),1)
        before=self.file.read_bytes()
        with self.assertRaises(ValueError):
            self.service.cache.accept(parse_document(prefix+header+b''.join(rows[:3])),self.now+6)
        for tail in (header,header+rows[0],header.replace(b'Input',b'Output')+rows[-1]):
            with self.assertRaises(ValueError):parse_document(prefix+header+b''.join(rows)+b'\n'+tail)
        self.assertEqual(self.file.read_bytes(),before)

    def test_only_exact_zero_cached_rows_can_use_a_price_missing_cache(self):
        from official_api_prices import historical_rate
        from project_cost import snapshot
        from cost_details import detail_snapshot
        from test_cost_extension import fixture
        model='gpt-6.1-sol'
        dbpath,_=fixture(self.root)
        rates=parse_document(DOC);rates[model]['rates']=[2,None,10]
        self.service.cache.accept(rates,min(self.now,time.time())-86400)
        with closing(sqlite3.connect(dbpath)) as db,db:
            db.execute('UPDATE cost_revision_events SET cached=0 WHERE stamp=(SELECT MIN(stamp) FROM cost_revision_events)')
            data=snapshot(db,time.time(),{})
        project=data['ranges']['all'][0]
        self.assertEqual(project['tokens'],2000)
        self.assertEqual(project['pending_tokens'],1000)
        self.assertAlmostEqual(project['cost'],.0036)
        detail=detail_snapshot(dbpath,project,price_table=data['price_table'],price_history=data['price_history'])[0]
        self.assertEqual(detail['pending_tokens'],1000)
        self.assertAlmostEqual(detail['cost'],project['cost'])
        history=data['price_history'];book=PriceBook(history)
        for count,expect in ((0,(2,0,10)),(1,None),(None,None),(False,None)):
            self.assertEqual(historical_rate(model,self.now,history,count),expect)
            self.assertEqual(book.rate(model,self.now,count),expect)
    def test_live_controller_updates_separate_api_cache(self):
        self.service.request();self.network.next.finished.emit()
        self.assertFalse(self.service.cache.error);self.assertEqual(self.service.cache.data['unit'],'usd_per_million_tokens')
        self.assertEqual(self.service.cache.data['context'],'short')
        self.assertEqual(ApiPriceCache(self.file).data,self.service.cache.data)
    def test_user_overrides_and_unknown_cache_price_are_preserved(self):
        from cost_preferences import defaults,prices,price_history
        self.service.cache.accept(parse_document(DOC),self.now)
        value=defaults();value['prices']={'gpt-6.1-sol':[0,0,0],'custom':[3,1,5],'gpt-4.1':[None,None,None]}
        result=prices(value)
        self.assertEqual(result['gpt-6.1-sol'],(0,0,0));self.assertEqual(result['custom'],(3,1,5))
        self.assertNotIn('gpt-4.1',result);self.assertNotIn('gpt-5.5-pro',result)
        book=PriceBook(price_history(value))
        self.assertEqual(book.rate('gpt-6.1-sol',self.now+1),(0,0,0));self.assertIsNone(book.rate('gpt-4.1',self.now+1))
    def test_first_listing_fills_only_missing_prices_and_later_edits_are_forward_only(self):
        from official_api_prices import price_history
        from project_cost import RATES,pricing_revision
        self.service.cache.accept(parse_document(DOC),self.now)
        newer=parse_document(DOC);newer['gpt-6.1-sol']['rates']=[4,.2,20]
        self.service.cache.accept(newer,self.now+100)
        history=price_history({},RATES);book=PriceBook(history)
        self.assertEqual(book.rate('gpt-6.1-sol',self.now-1),(2,.1,10))
        self.assertEqual(book.rate('gpt-6.1-sol',self.now+99),(2,.1,10))
        self.assertEqual(book.rate('gpt-6.1-sol-2026-10-01',self.now+100),(4,.2,20))
        self.assertEqual(book.rate('gpt-4.1',self.now-1),(2,.5,8));self.assertEqual(book.rate('gpt-4.1',self.now),(2,.5,8))
        self.assertIsNone(book.rate('unknown',self.now+100))
        before=pricing_revision(RATES,history);self.service.cache.accept(newer,self.now+150)
        self.assertEqual(before,pricing_revision(RATES,price_history({},RATES)))
        with self.assertRaises(ValueError):self.service.cache.accept(parse_document(DOC),self.now-1)
        with patch.dict(RATES,{'gpt-6.1-sol':(99,99,99)}):
            self.assertEqual(PriceBook(price_history({},RATES)).rate('gpt-6.1-sol',self.now-1),(2,.1,10))
    def test_success_without_new_model_rechecks_and_reprices_once_when_listed(self):
        from cost_preferences import price_history
        from official_api_prices import historical_rate
        model='gpt-77-new'
        listed=DOC.replace(b'### Fast pricing data',b'| gpt-77-new | $2 | $10 | $0.1 |\n### Fast pricing data')
        self.service.cache.accept(parse_document(DOC),self.now-60)
        updates=[]
        self.service.updated.connect(lambda:updates.append(self.now))
        start=self.now
        self.service.observe_models([model+'-2027-01-01',model])
        self.assertTrue(self.service.busy)
        self.network.next.finished.emit()
        self.assertFalse(updates)
        self.assertIsNone(historical_rate(model,start-20,price_history()))
        self.assertEqual(len(self.service.cache.data['versions']),1)
        self.now=start+899
        self.service.observe_models([model])
        self.assertEqual(len(self.network.calls),1)
        self.network.next=Reply(listed,url=DOCUMENT)
        self.now=start+900
        self.service.ensure_due()
        self.assertTrue(self.service.busy)
        self.service.observe_models([model])
        self.network.next.finished.emit()
        self.assertEqual(updates,[self.now])
        self.assertEqual(len(self.service.cache.data['versions']),2)
        self.assertEqual(self.service.cache.data['versions'][-1]['observed_at'],self.now)
        self.assertEqual(historical_rate(model,start-20,price_history()),(2,.1,10))
        self.now=start+7200
        self.service.observe_models([model])
        self.assertEqual(len(self.network.calls),2)

    def test_missing_model_retries_are_bounded_shared_and_stop_when_inactive(self):
        start=self.now
        self.service.cache.accept(parse_document(DOC),start-60)
        for minute in (0,1,14,15,16,30,59,60,61,239,240,241,719,720,721,1439,1440,1441):
            self.now=start+minute*60
            self.network.next=Reply(DOC,url=DOCUMENT)
            self.service.observe_models(['gpt-77-new','gpt-77-future'])
            self.assertEqual(self.service.busy,minute in (0,15,60,240,720,1440),minute)
            if self.service.busy:self.network.next.finished.emit()
        self.assertEqual(len(self.network.calls),6)
        self.assertEqual(len(self.service.cache.data['versions']),1)
        self.now+=60
        self.network.next=Reply(DOC,url=DOCUMENT)
        self.service.observe_models(['codex-auto-review'])
        self.assertTrue(self.service.busy)
        self.network.next.finished.emit()
        self.assertIsNone(PriceBook(dict(manual={},builtin={},versions=self.service.cache.data['versions'])).rate('codex-auto-review',start))
        self.now+=901
        self.service.observe_models([])
        self.assertFalse(self.service.busy)
        self.now+=86400
        self.network.next=Reply(DOC,url=DOCUMENT)
        self.service.ensure_due()
        self.assertTrue(self.service.busy)
        self.network.next.finished.emit()

    def test_pending_download_covers_arrivals_and_transient_empty_reports_do_not_restart_checks(self):
        start=self.now
        self.service.request()
        self.service.observe_models(['gpt-77-new'])
        self.network.next.finished.emit()
        self.now+=60
        self.service.observe_models([])
        self.service.observe_models(['gpt-77-new'])
        self.assertEqual(len(self.network.calls),1)
        self.now=start+901
        self.service.observe_models([])
        self.assertFalse(self.service.busy)
        self.now=start+5*3600
        self.network.next=Reply(DOC,url=DOCUMENT)
        self.service.observe_models(['gpt-77-new'])
        self.assertTrue(self.service.busy)
        self.network.next.finished.emit()
        self.now+=901
        self.service.ensure_due()
        self.assertEqual(len(self.network.calls),2)

    def test_failed_lookup_keeps_old_table_then_only_uses_exact_review_price(self):
        from cost_preferences import price_history
        model='codex-auto-review'
        start=self.now
        self.service.cache.accept(parse_document(DOC),start-60)
        original=copy.deepcopy(self.service.cache.data)
        self.network.next=Reply(CREDIT_DOC,url=DOCUMENT)
        self.service.observe_models([model])
        self.network.next.finished.emit()
        self.assertTrue(self.service.cache.error)
        for key in ('baseline','checked_at','versions'):
            self.assertEqual(self.service.cache.data[key],original[key])
        self.assertIsNone(PriceBook(price_history()).rate(model,start-20))
        self.now=start+899
        self.service.ensure_due()
        self.assertEqual(len(self.network.calls),1)
        listed=DOC.replace(b'### Fast pricing data',b'| codex-auto-review | $1 | $5 | $0.1 |\n### Fast pricing data')
        self.network.next=Reply(listed,url=DOCUMENT)
        self.now+=1
        self.service.ensure_due()
        self.assertTrue(self.service.busy)
        self.network.next.finished.emit()
        self.assertFalse(self.service.cache.error)
        self.assertEqual(PriceBook(price_history()).rate(model,start-20),(1,.1,5))
        self.assertTrue(all(call.url().toString()==DOCUMENT for call in self.network.calls))

    def test_pricing_list_deduplicates_an_observed_dated_model_and_uses_its_base_price(self):
        from pricing_ui import PricingEditor
        self.service.cache.accept(parse_document(DOC),self.now)
        host=QWidget();host.resize(246,430);host.show()
        try:
            editor=PricingEditor(host,['gpt-4.1-2026-01-01','gpt-4.1'],price_service=self.service)
            editor.models_page();APP.processEvents()
            entries=[(name,row.state) for name,row in editor.model_rows if name.startswith('gpt-4.1')]
            self.assertEqual(entries,[('gpt-4.1','官方')])
        finally:host.close();host.deleteLater();APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)

    def test_listing_reprices_existing_groups_details_charts_and_exports_without_rescanning(self):
        from test_cost_extension import fixture
        from project_cost import snapshot
        from cost_details import detail_snapshot,export_rows
        from datetime import datetime
        model='gpt-77-new-2027-01-01'
        now=datetime(2026,12,26,13,30).timestamp()
        dbpath,_=fixture(self.root,model,now-50)
        cache={}
        with closing(sqlite3.connect(dbpath)) as db,db:
            raw=db.execute('SELECT * FROM cost_revision_events ORDER BY id').fetchall()
            before=snapshot(db,now,{},cache=cache)
            self.assertEqual(before['ranges']['all'][0]['pending_tokens'],2000)
            self.assertFalse(before['chart_cost']['days'])
            rates=parse_document(DOC)
            rates['gpt-77-new']=dict(name='gpt-77-new',rates=[2,.1,10])
            self.service.cache.accept(rates,now+1)
            with patch('project_cost_store.revision_events',side_effect=AssertionError('unexpected full read')):
                after=snapshot(db,now+2,{},cache=cache)
            self.assertEqual(after,snapshot(db,now+2,{}))
            self.assertNotEqual(before['price_revision'],after['price_revision'])
            rates['gpt-77-new']['rates']=[4,.2,20]
            self.service.cache.accept(rates,now+3)
            later=snapshot(db,now+4,{},cache=cache)
            self.assertEqual(later['ranges'],after['ranges'])
            self.assertEqual(db.execute('SELECT * FROM cost_revision_events ORDER BY id').fetchall(),raw)
        data=json.loads(json.dumps(later))
        project=data['ranges']['all'][0]
        self.assertEqual((project['tokens'],project['pending_tokens']),(2000,0))
        self.assertAlmostEqual(project['cost'],.00682)
        for record in (project['model_usage'][0],project['session_usage'][0]):
            self.assertEqual(record['pending_tokens'],0)
            self.assertAlmostEqual(record['cost'],project['cost'])
        for series,key in [('days','2026-12-26'),('hours','13')]:
            amount,count=data['chart_cost'][series][key][model]
            self.assertEqual(count,2000)
            self.assertAlmostEqual(amount,project['cost'])
        details=detail_snapshot(dbpath,project,now=now+4,price_table=data['price_table'],price_history=data['price_history'])
        self.assertEqual(len(details[0]['turns']),2)
        for turn in details[0]['turns']:self.assertAlmostEqual(turn['cost'],.00341)
        exported=list(export_rows(data,'all','','all'))
        self.assertEqual(exported[0]['unpriced_tokens'],0)
        self.assertEqual(exported[0]['usd_cost'],project['cost'])

    def test_summary_details_and_json_roundtrip_use_same_history_within_one_day(self):
        from test_cost_extension import fixture
        from project_cost import snapshot
        from cost_details import detail_snapshot
        dbpath,original=fixture(self.root)
        with closing(sqlite3.connect(dbpath)) as db:
            stamps=sorted(r[0] for r in db.execute('SELECT stamp FROM cost_revision_events'))
            raw_before=db.execute('SELECT * FROM cost_revision_events ORDER BY id').fetchall()
        self.assertEqual(len(stamps),2)
        rates=parse_document(DOC);rates['gpt-6.1-sol']['rates']=[4,.2,20]
        self.service.cache.accept(rates,sum(stamps)/2)
        with closing(sqlite3.connect(dbpath)) as db,db:data=snapshot(db,time.time(),{})
        project=data['ranges']['all'][0]
        self.assertAlmostEqual(project['cost'],.00341+.00682)
        data=json.loads(json.dumps(data));project=data['ranges']['all'][0]
        details=detail_snapshot(dbpath,project,price_table=data['price_table'],price_history=data['price_history'])
        self.assertAlmostEqual(details[0]['cost'],project['cost'])
        rates['gpt-6.1-sol']['rates']=[10,1,50];self.service.cache.accept(rates,time.time()+10)
        with closing(sqlite3.connect(dbpath)) as db,db:
            after=snapshot(db,time.time(),{})
            self.assertEqual(db.execute('SELECT * FROM cost_revision_events ORDER BY id').fetchall(),raw_before)
        self.assertAlmostEqual(after['ranges']['all'][0]['cost'],project['cost'])
    def test_compact_editor_keeps_manual_fields_in_secondary_page(self):
        from pricing_ui import PricingEditor
        from cost_preferences import load
        self.service.cache.accept(parse_document(DOC),self.now)
        host=QWidget();host.resize(246,430);host.show();editor=PricingEditor(host,price_service=self.service);APP.processEvents()
        try:
            self.assertEqual(editor.page,'home');self.assertFalse(editor.findChildren(QPushButton,'pricingModel'))
            self.assertEqual(editor.price_refresh.text(),'更新模型价格')
            editor.models_button.click();APP.processEvents();self.assertEqual(editor.page,'models')
            self.assertTrue(editor.model_rows);editor.search.setText('gpt-6.1-sol')
            editor.edit_model('gpt-6.1-sol');editor.price_fields[0].setText('0');editor.finish_model()
            self.assertEqual(editor.page,'models');self.assertEqual(editor.draft['prices']['gpt-6.1-sol'][0],0)
            editor.go_back();self.assertEqual(editor.page,'home');self.assertEqual(editor.draft['prices']['gpt-6.1-sol'][0],0)
            editor.commit_draft();self.assertEqual(load()['prices']['gpt-6.1-sol'][0],0)
        finally:host.close();host.deleteLater();APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    def test_editor_price_refresh_does_not_save_or_overwrite_currency_draft(self):
        from pricing_ui import PricingEditor
        host=QWidget();host.resize(246,430);host.show();editor=PricingEditor(host,price_service=self.service)
        try:
            editor.currency.setCurrentIndex(editor.currency.findData('CNY'));editor.fx.setText('7.1')
            self.assertFalse(editor.fx_refresh.isHidden())
            editor.price_refresh.click();self.assertTrue(self.service.busy)
            self.network.next.finished.emit();self.assertEqual(editor.draft['currency'],'CNY');self.assertEqual(editor.draft['fx'],7.1)
            self.assertFalse((self.root/'prefs.json').exists())
            self.assertIn('上次检查',editor.price_status.text())
        finally:host.close();host.deleteLater();APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)

if __name__=='__main__':unittest.main()

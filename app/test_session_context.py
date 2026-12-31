"""Synthetic log fixtures only. No account requests, hooks or real profiles."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from activity_targets import ActivityTargets
from enhanced_core import ActivityReducer, RolloutTail, Session
from session_context import ContextLimits, ContextReading, EMPTY


def event(kind, second=1, **fields):
    return dict(type='event_msg',timestamp=f'2026-12-29T05:10:{second:02}Z',
                payload=dict(type=kind,**fields))


def count(used, second=2, window=258400, total=9999999, **fields):
    return event('token_count',second,info=dict(
        last_token_usage=dict(total_tokens=used, input_tokens=0, cached_input_tokens=0),
        total_token_usage=dict(total_tokens=total),model_context_window=window,**fields))


def model(slug='small', window=272000, limit=None):
    return dict(slug=slug,context_window=window,effective_context_window_percent=95,
                auto_compact_token_limit=limit)


class ReadingTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        self.cache=self.home/'models_cache.json'
        self.cache.write_text(json.dumps(dict(models=[model(),model('large',500000)])),encoding='utf-8')
        self.source=ContextLimits(self.home)
        self.reducer=ActivityReducer()
        self.reducer.apply('a',event('task_started',turn_id='one'))
        self.state=self.reducer.sessions['a']

    def read(self,sid='a'):
        return self.source.reading(self.reducer.sessions[sid])

    def test_only_latest_snapshot_not_cumulative_or_sum_of_parts(self):
        sample=count(237800)
        sample['payload']['info']['last_token_usage'].update(
            input_tokens=230000,cached_input_tokens=227000,output_tokens=7800,reasoning_output_tokens=6100)
        self.assertEqual(self.reducer.apply('a',sample),[])
        self.assertEqual(self.read(),ContextReading(237800,258400,244800))
        self.assertEqual(self.read().percent,'92%')
        self.assertTrue(self.read().near)
        self.assertEqual(self.read().limit-self.read().used,7000)
        self.assertFalse(self.state.waiting_reason)
        self.assertFalse(self.state.done)

    def test_model_metadata_and_effective_window_must_agree(self):
        self.reducer.apply('a',dict(type='turn_context',payload=dict(model='small')))
        self.reducer.apply('a',count(195000,window=475000))
        self.assertEqual(self.read(),ContextReading(195000,475000))
        self.reducer.apply('a',dict(type='turn_context',payload=dict(model='large')))
        self.assertEqual(self.read(),EMPTY)
        self.reducer.apply('a',count(195100,3,475000))
        self.assertEqual(self.read().limit,450000)
        self.assertFalse(self.read().near)

    def test_ambiguous_window_or_unknown_model_does_not_get_a_guessed_limit(self):
        self.cache.write_text(json.dumps(dict(models=[model(),model('other',limit=160000)])))
        self.reducer.apply('a',count(130000))
        self.assertIsNone(self.read().limit)
        self.reducer.apply('a',dict(type='turn_context',payload=dict(model='custom')))
        self.assertIsNone(self.read().limit)
        self.assertIsNotNone(self.read().fraction)

    def test_new_model_cannot_borrow_old_window_when_not_reported(self):
        self.reducer.apply('a',dict(type='turn_context',payload=dict(model='small')))
        self.reducer.apply('a',count(195000))
        self.reducer.apply('a',event('task_started',3,turn_id='two'))
        self.reducer.apply('a',dict(type='turn_context',payload=dict(model='large')))
        self.reducer.apply('a',count(47000,4,window=None))
        self.assertEqual(self.read(),ContextReading(47000))
        self.reducer.apply('a',event('task_started',5,turn_id='three',model_context_window=258400))
        self.reducer.apply('a',dict(type='turn_context',payload=dict(model='small')))
        self.reducer.apply('a',count(49000,6,window=None))
        self.assertEqual(self.read(),ContextReading(49000,258400,244800))

    def test_limits_config_override_refresh_and_cap(self):
        path=self.home/'config.toml'
        path.write_text('profile="demo"\n[profiles.demo]\nmodel_auto_compact_token_limit=180000')
        self.reducer.apply('a',count(175000))
        with patch('session_context.time.monotonic',return_value=1):
            self.assertEqual(self.read().limit,180000)
        with patch('session_context.time.monotonic',return_value=28),patch.object(Path,'stat',side_effect=AssertionError):
            self.assertEqual(self.read().limit,180000)
        path.write_text('model_auto_compact_token_limit=500000')
        with patch('session_context.time.monotonic',return_value=35):
            self.assertEqual(self.read().limit,244800)

    def test_unavailable_metadata_does_not_hide_reported_usage(self):
        self.cache.write_text('bad')
        self.reducer.apply('a',count(110000))
        self.assertEqual(self.read(),ContextReading(110000,258400))
        self.reducer.apply('a',count(119000,3,auto_compact_token_limit=125000))
        self.assertEqual(self.read().limit,125000)
        self.assertTrue(self.read().near)

    def test_window_from_start_and_missing_fields(self):
        self.reducer.apply('a',event('task_started',turn_id='two',model_context_window=258400))
        self.reducer.apply('a',count(20000,window=None))
        self.assertEqual(self.read().window,258400)
        self.reducer.apply('b',count(90000,window=None))
        self.assertEqual(self.read('b').percent,'—')
        self.assertIsNone(self.read('b').limit)
        self.reducer.apply('a',event('token_count',3,info=None))
        self.assertEqual(self.read().used,20000)

    def test_missing_last_and_invalid_fields_never_create_zero(self):
        for value in (None,False,-3,0,1.3,'23',float('nan'),2**61):
            self.reducer.apply('a',count(value))
            self.assertEqual(self.read(),EMPTY)
        for value in (None,{},[],{'total_token_usage':{'total_tokens':3000}}):
            self.reducer.apply('a',event('token_count',3,info=value))
            self.assertEqual(self.read().percent,'—')

    def test_compacted_file_and_rate_repetitions_do_not_resurrect_old_window(self):
        self.reducer.apply('a',count(245150))
        self.reducer.apply('a',dict(type='compacted',timestamp='2026-12-29T05:10:03Z',payload={}))
        self.assertEqual(self.read(),EMPTY)
        self.reducer.apply('a',count(245150,4))
        self.assertEqual(self.read(),EMPTY)
        self.reducer.apply('a',count(245150,4,total=None))
        self.assertEqual(self.read(),EMPTY)
        self.reducer.apply('a',count(42474,5))
        self.assertEqual(self.read().used,42474)
        self.assertFalse(self.read().near)
        self.reducer.apply('a',count(251000,1),historical=True)
        self.assertEqual(self.read().used,42474)

    def test_live_compaction_waits_for_matching_turn_and_refresh(self):
        self.reducer.apply('a',count(196000))
        self.reducer.set_compacting('a',True,'other')
        self.assertEqual(self.read().used,196000)
        self.reducer.set_compacting('a',True,'one')
        self.assertTrue(self.read().compacting)
        self.reducer.set_compacting('a',False,'one')
        self.assertEqual(self.read(),EMPTY)
        self.reducer.apply('a',count(21000,3))
        self.assertEqual(self.read().used,21000)

    def test_does_not_revive_previous_task_or_expose_subagent(self):
        target=ActivityTargets()
        before=ActivityReducer(boot=2_000_000_000)
        self.assertEqual(before.apply('c',count(25000),historical=True),[])
        self.assertTrue(before.sessions['c'].done)
        before.sessions['d']=Session(done=False,source_subagent=True)
        before.apply('d',count(202000))
        target.sync(before.sessions,pending=[('c','seen')],displayed=['d'])
        self.assertEqual(set(self.source.snapshot(before.sessions,target)),{'c'})
        target.sync(before.sessions)
        self.assertEqual(self.source.snapshot(before.sessions,target),{})

    def test_incremental_poll_preserves_identity_and_ignores_partial_line(self):
        sid='11111111-1111-4111-8111-111111111111'
        folder=self.home/'sessions'
        folder.mkdir()
        path=folder/('rollout-2026-12-29-'+sid+'.jsonl')
        path.write_text(json.dumps(count(89000))+'\n',encoding='utf8')
        tail=RolloutTail(self.home)
        tail.set_pins([sid])
        tail.poll()
        targets=ActivityTargets()
        targets.sync(tail.reducer.sessions,displayed=[sid])
        get=lambda:self.source.snapshot(tail.reducer.sessions,targets)[sid].used
        self.assertEqual(get(),89000)
        data=json.dumps(count(93000,5))+'\n'
        with path.open('a',encoding='utf8') as f:f.write(data[:12])
        tail.poll()
        self.assertEqual(get(),89000)
        with path.open('a',encoding='utf8') as f:f.write(data[12:])
        events=tail.poll()
        self.assertFalse(any(x.get('kind')=='status' for x in events))
        self.assertEqual(get(),93000)

    def test_one_publication_per_batch_and_empty_snapshot_clears(self):
        from enhanced import ActivityThread
        target=ActivityTargets()
        target.sync(self.reducer.sessions)
        sent=[]
        adapter=SimpleNamespace(context_limits=self.source,targets=target,
            tail=SimpleNamespace(reducer=self.reducer),event=SimpleNamespace(emit=sent.append),last_contexts={})
        for n in (26000,32000,149000):self.reducer.apply('a',count(n))
        for _ in range(3):ActivityThread.publish_contexts(adapter)
        self.assertEqual(len(sent),1)
        self.assertEqual(sent[0]['readings']['a'].used,149000)
        self.state.source_subagent=True
        ActivityThread.publish_contexts(adapter)
        self.assertEqual(sent[-1],dict(kind='session_contexts',readings={}))


if __name__=='__main__':
    unittest.main()

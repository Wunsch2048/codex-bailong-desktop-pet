"""Only locally sealed, non-overlapping historical observations may display."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from codex_connection import source_identity
from quota_archive import recover, read_archive
from quota_history import store,WEEK
from quota_identity import account_key
from quota_ledger import account_snapshot,watch_prefix
from quota_reviewed import inspect_period
from token_calendar import TokenUsageIndex
from test_quota_accounts import START,READY,anchor


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.index=TokenUsageIndex(self.home/'usage.sqlite3',self.home)
        self.db=self.enterContext(closing(self.index.connect()))
        self.key=account_key('example',source_identity(self.home),self.home)
        self.secret=(self.home/'quota-identity.key').read_bytes()
        self.now=START+4*WEEK
        self.cycle=anchor(self.now+WEEK-100,75,4*WEEK-5,'prolite')
        self.history=account_snapshot(self.db,self.key,self.cycle,self.now,True,READY,{})[0]
        self.end=START+WEEK-600
        self.cache={}
        self.seed(START,self.end)
        self.db.commit()

    def seed(self,t,d):
        store(self.db,t,d,100,'live','plus')
        for n in (10,30):
            fp=str(t+n)
            self.db.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',(fp,t+n,n,'same','m',n,0,1))
            store(self.db,t+n,d,90-n/2,'log','plus')
        store(self.db,t+50,d,75,'live','plus')
        args=(1,t,t+50,d,'plus')
        row,seal=inspect_period(self.db,self.secret,self.key,*args,self.now-100)
        self.assertEqual(row['used'],40)
        self.db.execute('INSERT INTO quota_reviewed_periods VALUES(?,?,?,?,?,?,NULL,NULL)',(*args,seal))

    def archived(self,history=None,cache=None):
        return recover(self.db,self.home,self.home,self.history if history is None else history,
                       self.now,{} if cache is None else cache)

    def test_scoped_replay_needs_no_optional_metadata_and_has_no_accounting_effect(self):
        writes=self.db.total_changes
        baseline=json.dumps(self.history)
        found=self.archived()
        self.assertEqual(len(found),1)
        self.assertTrue(found[0]['reviewed'])
        self.assertEqual(found[0]['records'],2)
        self.assertIsNone(found[0]['estimated_total'])
        self.assertFalse(found[0]['eligible'])
        self.assertNotIn(self.key,json.dumps(found))
        self.assertEqual(read_archive(self.index.path,self.home,self.history,self.now,{},lambda:False),found)
        self.assertEqual(self.db.total_changes,writes)
        self.assertEqual(baseline,json.dumps(self.history))
        self.assertEqual(self.db.execute('SELECT sum(tokens) FROM usage').fetchone()[0],40)
        with patch('quota_archive._claims',side_effect=sqlite3.OperationalError('unavailable')):
            self.assertEqual(self.archived(),found)

    def test_changed_fingerprint_preserving_total_revokes_only_modified_period(self):
        self.seed(START+86400,self.end+86400)
        before=self.archived()
        self.assertEqual(len(before),2)
        self.assertTrue(before[0]['early_rise'])
        self.db.execute("UPDATE usage SET fingerprint='changed' WHERE stamp=?",(START+10,))
        self.assertEqual(self.db.execute('SELECT sum(tokens) FROM usage').fetchone()[0],80)
        after=self.archived()
        self.assertEqual(len(after),1)
        self.assertEqual(before[0]['start'],after[0]['start'])
        self.assertFalse(after[0]['early_rise'])

    def test_cannot_transfer_seal_to_another_owner_or_index_secret(self):
        other=account_key('other',source_identity(self.home),self.home)
        h=account_snapshot(self.db,other,dict(self.cycle,reset_at=self.cycle['reset_at']-1500),
                           self.now,True,READY,{})[0]
        self.assertEqual(self.archived(h),[])
        self.db.execute("UPDATE quota_reviewed_periods SET owner=2")
        self.assertEqual(self.archived(h),[])
        self.db.execute("UPDATE quota_reviewed_periods SET owner=1")
        (self.home/'quota-identity.key').write_bytes(b'1'*32)
        self.assertEqual(self.archived(),[])

    def test_exact_refill_bounds_are_bound_to_previous_seal(self):
        self.seed(START+86400,self.end+86400)
        a,b=START+140,START+250
        args=1,START,START+50,self.end,'plus'
        _,seal=inspect_period(self.db,self.secret,self.key,*args,self.now-100,a,b)
        self.db.execute('UPDATE quota_reviewed_periods SET seal=?,low_at=?,full_at=? WHERE start=?',
                        (seal,a,b,START))
        after=self.archived()
        self.assertEqual(after[0]['rise_span'],(a,b))
        self.assertNotIn('next_rise',after[1])
        self.db.execute('UPDATE quota_reviewed_periods SET low_at=low_at-10 WHERE start=?',(START,))
        self.assertEqual(len(self.archived()),1)
        self.assertNotIn('rise_span',self.archived()[0])

    def test_invalid_refill_timing_cannot_be_sealed(self):
        args=1,START,START+50,self.end,'plus'
        for a,b in [(START,START+41),(START+50,START+50),(START+100,self.end+10)]:
            self.assertIsNone(inspect_period(self.db,self.secret,self.key,*args,self.now-100,a,b))

    def test_vetoes_unknown_registration_later_signed_clock_or_competing_claim(self):
        self.assertEqual(self.archived(dict(self.history,active=None)),[])
        with patch('quota_archive._claims',return_value=({(self.end+2,'plus'):{'other'}},{self.key:set()})):
            self.assertEqual(self.archived(),[])
        self.db.execute("INSERT INTO quota_account_samples VALUES(?,?,?,?,?,NULL,'')",
                        (1,START+62,self.end,71,'plus'))
        self.assertFalse(self.archived())

    def test_modified_observation_or_seal_drops_archive_cache(self):
        self.assertTrue(self.archived(cache=self.cache))
        watch_prefix(self.db,self.now-3600)
        self.db.execute("UPDATE quota_reviewed_periods SET seal=?",('0'*64,))
        account_snapshot(self.db,self.key,self.cycle,self.now,True,READY,{},
                         cache=self.cache,midnight=self.now-3600)
        self.assertNotIn('archive',self.cache)
        self.assertFalse(self.archived(cache=self.cache))

    def test_rejects_bad_batch_even_when_day_and_amount_match(self):
        self.db.execute('UPDATE quota_observations SET remaining=remaining+1 WHERE stamp=?',(START+10,))
        self.assertFalse(self.archived())
        self.db.execute('UPDATE quota_observations SET remaining=remaining-1 WHERE stamp=?',(START+10,))
        self.assertTrue(self.archived())
        self.db.execute('UPDATE quota_reviewed_periods SET through=?',(self.now,))
        self.assertFalse(self.archived())

    def test_automatic_same_period_does_not_duplicate_a_review(self):
        auto=dict(self.archived()[0],reviewed=False)
        with patch('quota_archive._closed_periods',return_value=[auto]):
            found=self.archived()
            self.assertEqual(len(found),1)
            self.assertTrue(found[0]['reviewed'])

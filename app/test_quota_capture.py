"""Quota attribution fixtures. Every session and owner is synthetic."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing

from quota_capture import reading
from quota_history import record_line, migrate, WEEK
from quota_ledger import account_snapshot, watch_prefix
from token_analytics import migrate as analytics_migrate, usage_fingerprint
from test_quota_accounts import START,A,B,C,EA,READY,anchor,event

FIVE=START+14000


def live(account,dt,end=EA,short=FIVE,weekly=79,left=60,plan='plus',login='login1'):
    cycle=anchor(end,weekly,dt,plan)
    windows=[dict(name='5小时',resetsAt=short,remaining=left,plan=plan)] if short else []
    return account,reading(windows,START+dt,cycle,login)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.db=self.enterContext(closing(sqlite3.connect(':memory:')))
        self.db.execute('CREATE TABLE files (path TEXT PRIMARY KEY,offset INTEGER,highwater INTEGER)')
        self.db.execute('CREATE TABLE usage (fingerprint TEXT PRIMARY KEY,stamp REAL,tokens INTEGER)')
        self.db.execute('CREATE INDEX usage_stamp ON usage(stamp)')
        analytics_migrate(self.db)
        migrate(self.db)
        self.total=0

    def add(self,dt,tokens,end=EA,short=FIVE,weekly=79,left=60,plan='plus'):
        self.total+=tokens
        obj=event(dt,self.total,end,weekly,plan)
        if short:
            obj['payload']['rate_limits']['primary']=dict(used_percent=100-left,window_minutes=300,resets_at=short)
        fingerprint=usage_fingerprint(obj,self.total,obj['payload']['info']['total_token_usage'])
        self.db.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',
            (fingerprint,START+dt,tokens,'same thread','m',tokens-10,10,1))
        record_line(self.db,json.dumps(obj).encode())
        return obj

    def replay(self,*pairs,current=A,now=400,cache=None):
        sums=dict(self.db.execute("SELECT date(stamp,'unixepoch','localtime'),sum(tokens) FROM usage GROUP BY 1"))
        h,_=account_snapshot(self.db,current,None,START+now,True,READY,sums,pairs,
                             cache=cache,midnight=START+now-3600)
        assigned=sum(c['used'] for row in h['accounts'] for c in row['cycles'])
        self.assertEqual(self.total,assigned+sum(h['unassigned'].values()))
        self.assertNotIn('login1',json.dumps(h))
        self.assertNotIn(A,json.dumps(h))
        return h

    def proof(self):
        return list(self.db.execute("""SELECT owner,prior,following,basis FROM quota_event_evidence
            ORDER BY stamp"""))

    def test_account_identity_dual_samples_and_switch_in_same_conversation(self):
        self.add(5,100)
        self.add(18,200,EA+46,FIVE+46,41,12)
        self.add(32,300,weekly=78,left=59)
        h=self.replay(live(A,0),live(B,12,EA+46,FIVE+46,41,12,login='login2'),
                      live(A,28,weekly=78,left=59,login='login3'),live(A,40,weekly=77,left=58,login='login3'))
        self.assertEqual([r['cycles'][0]['used'] for r in h['accounts']],[400,200])
        self.assertFalse(h['conflict'])
        self.assertEqual(self.proof(),[(1,START,None,'dual_near'),(2,START+12,None,'dual_near'),
                                       (1,START+28,START+40,'dual_span')])
        self.assertEqual(self.db.execute('SELECT count(distinct login) FROM quota_live_evidence').fetchone()[0],3)
        self.assertEqual(self.db.execute('SELECT short_deadline,short_remaining FROM quota_live_evidence WHERE owner=2').fetchone(),(FIVE+46,12))
        self.assertEqual(self.replay(),h)

    def test_unconfirmed_other_clock_waits_for_late_authority(self):
        self.add(15,100,EA+46,FIVE+46)
        h=self.replay(live(A,0))
        self.assertEqual(h['cycles'][0]['used'],0)
        self.assertIsNone(self.proof()[0][0])
        h=self.replay(live(B,22,EA+46,FIVE+46,login='login2'),current=B)
        self.assertEqual(h['cycles'][0]['used'],100)
        self.assertEqual(self.proof(),[(2,None,START+22,'dual_near')])

    def test_same_week_different_verified_short_windows_separate(self):
        self.add(10,100)
        self.add(40,200,short=FIVE+46)
        h=self.replay(live(A,5),live(B,30,short=FIVE+46,login='login2'))
        self.assertEqual([r['cycles'][0]['used'] for r in h['accounts']],[100,200])
        self.assertFalse(h['conflict'])
        self.assertFalse(h['unassigned'])

    def test_exact_double_collision_revokes_earlier_assignment_and_cache(self):
        self.add(10,140)
        cache={}
        old=4*WEEK
        h=self.replay(live(A,0),live(A,30),cache=cache,now=old)
        self.assertEqual(h['cycles'][0]['used'],140)
        watch_prefix(self.db,START+old-3600)
        self.assertEqual(self.replay(cache=cache,now=old),h)
        self.assertEqual(self.db.execute('SELECT changed FROM quota_prefix_dirty').fetchone()[0],0)
        h=self.replay(live(B,45,weekly=12,left=12,login='login2'),cache=cache,now=old)
        self.assertTrue(h['conflict'])
        self.assertEqual(sum(h['unassigned'].values()),140)
        self.assertIsNone(h['anomaly'])
        self.assertEqual(self.proof(),[(None,None,None,'overlap')])
        self.assertTrue(all(not r['cycles'][0]['eligible'] for r in h['accounts']))

    def test_missing_short_or_unknown_competitor_never_resolves_close_accounts(self):
        self.add(15,200,short=None)
        h=self.replay(live(A,0),live(B,23,EA+46,FIVE+46))
        self.assertEqual(h['cycles'][0]['used'],0)
        self.add(52,300)
        h=self.replay((C,anchor(EA,44,55)))
        self.assertTrue(h['conflict'])
        self.assertEqual(sum(h['unassigned'].values()),500)

    def test_clock_pair_conflict_cannot_replace_by_latest_log(self):
        one=self.add(13,200)
        h=self.replay(live(A,0))
        self.assertFalse(h['unassigned'])
        one['payload']['rate_limits']['primary']['resets_at']+=46
        record_line(self.db,json.dumps(one).encode())
        h=self.replay(live(A,45))
        self.assertEqual(self.proof(),[(None,None,None,'contradiction')])
        self.assertEqual(sum(h['unassigned'].values()),200)
        self.assertEqual(h['cycles'][0]['used'],0)

    def test_simultaneous_events_same_week_and_balance_are_kept_separate(self):
        self.add(10,100)
        self.add(10,200,short=FIVE+120)
        h=self.replay(live(A,5),live(B,15,short=FIVE+120,login='login2'))
        self.assertEqual([r['cycles'][0]['used'] for r in h['accounts']],[100,200])

    def test_outlying_balance_waits_for_bracket_and_never_crosses_logins(self):
        self.add(18,120,weekly=64,left=35)
        self.replay(live(A,0))
        self.assertEqual(self.proof(),[(None,None,None,'balance')])
        self.replay(live(A,32,weekly=60,left=31,login='login2'))
        self.assertIsNone(self.proof()[0][0])
        h=self.replay(live(A,24,weekly=61,left=33))
        self.assertEqual(self.proof(),[(1,START,START+24,'dual_span')])
        self.assertFalse(h['unassigned'])

    def test_observed_only_short_limit_cannot_invent_week_or_balance(self):
        request=reading([dict(name='5小时',plan='plus',resetsAt=FIVE,remaining=11)],START,None,'login1')
        h=self.replay((A,request))
        self.assertFalse(h['cycles'])
        self.assertFalse(self.db.execute('SELECT 1 FROM quota_account_samples').fetchone())
        self.assertEqual(self.db.execute('SELECT short_remaining FROM quota_live_evidence').fetchone(),(11,))
        self.assertIsNone(reading([dict(name='5小时',resetsAt=START-1,remaining=11)],START,None,'login1'))

    def test_late_scanning_uses_event_time_and_not_current_owner(self):
        self.replay(live(A,0),live(A,40),live(B,100,EA+46,FIVE+46,login='login2'),current=B)
        self.add(15,230)
        self.add(333,300)
        h=self.replay(current=B)
        self.assertEqual(self.proof()[0],(1,START,START+40,'dual_span'))
        self.assertIsNone(self.proof()[1][0])
        self.assertEqual(h['accounts'][1]['cycles'][0]['used'],230)
        self.assertEqual(sum(h['unassigned'].values()),300)

    def test_only_future_login_cannot_take_a_far_older_event(self):
        self.add(5,190)
        h=self.replay(live(A,280))
        self.assertEqual(sum(h['unassigned'].values()),190)
        self.assertIsNone(self.proof()[0][0])
        h=self.replay(live(A,15))
        self.assertEqual(h['cycles'][0]['used'],190)

    def test_full_moving_clock_requires_the_same_authenticated_span(self):
        self.add(36,160,START+WEEK+23,short=None,weekly=100)
        self.replay(live(A,0,START+WEEK,short=None,weekly=100),
                    live(A,120,START+WEEK+31,short=None,weekly=100))
        self.assertEqual(self.proof(),[(1,START,START+120,'full_span')])
        self.db.execute("UPDATE quota_live_evidence SET login='other' WHERE stamp=?",(START+120,))
        self.replay()
        self.assertEqual(self.proof(),[(None,None,None,'unconfirmed')])

    def test_wrong_short_balance_vetoes_matching_week(self):
        self.add(10,175,weekly=79,left=5)
        h=self.replay(live(A,0),live(A,20))
        self.assertEqual(self.proof()[0][-1],'balance')
        self.assertEqual(sum(h['unassigned'].values()),175)
        self.assertFalse(h['cycles'][0]['complete'])

    def test_competing_full_clocks_do_not_prove_a_login(self):
        self.add(5,120,START+WEEK,FIVE,weekly=100,left=100)
        h=self.replay(live(A,1,START+WEEK,weekly=100,left=100),
                      live(B,46,START+WEEK+46,FIVE+46,weekly=100,left=100,login='login2'))
        self.assertFalse(self.proof()[0][0])
        self.assertEqual(sum(h['unassigned'].values()),120)

    def test_one_week_only_plan_has_no_fabricated_short(self):
        self.add(10,130,short=None)
        self.replay(live(A,2,short=None),live(A,22,short=None))
        self.assertEqual(self.proof(),[(1,START+2,START+22,'week_span')])
        self.assertFalse(self.db.execute('SELECT 1 FROM quota_event_evidence WHERE short_deadline IS NOT NULL').fetchone())

    def test_repeated_frame_with_filled_short_is_idempotent(self):
        one=self.add(12,120,short=None)
        one['payload']['rate_limits']['primary']=dict(window_minutes=300,used_percent=40,resets_at=FIVE)
        for _ in range(2):record_line(self.db,json.dumps(one).encode())
        h=self.replay(live(A,1),live(A,22))
        self.assertEqual(self.proof(),[(1,START+1,START+22,'dual_span')])
        self.assertEqual(h['cycles'][0]['used'],120)

    def test_anonymous_login_cannot_take_over_or_anchor(self):
        self.add(41,210)
        h=self.replay(live('',40,login=''),current='')
        self.assertFalse(h['active'])
        self.assertIsNone(self.proof()[0][0])
        h=self.replay(live(A,50))
        self.assertEqual(h['cycles'][0]['used'],210)

    def test_incomplete_legacy_clock_does_not_inherit_the_wrong_week(self):
        self.add(5,120,end=EA+46,short=None)
        self.db.execute('DELETE FROM quota_event_evidence')
        h=self.replay((A,anchor(EA,79,15)))
        self.assertEqual(h['cycles'][0]['used'],0)
        self.assertEqual(sum(h['unassigned'].values()),120)

    def test_exit_flush_only_writes_verified_queue_to_existing_index(self):
        from token_calendar import TokenUsageIndex
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        idx=TokenUsageIndex(root/'items.sqlite3',root)
        batch=[live(A,20),live(B,27,EA+46,FIVE+46,login='login2')]
        self.assertFalse(idx.flush_quota(batch))
        self.assertFalse(idx.path.exists())
        idx.prepare()
        self.assertFalse(idx.flush_quota(batch))
        self.assertFalse(idx.path.exists())
        idx.connect().close()
        self.assertTrue(idx.flush_quota(batch))
        self.assertTrue(idx.flush_quota(batch))
        with closing(idx.connect()) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM quota_account_samples').fetchone()[0],2)
            self.assertEqual(list(db.execute('SELECT short_deadline FROM quota_live_evidence ORDER BY stamp')),[(FIVE,),(FIVE+46,)])
            self.assertFalse(db.execute('SELECT 1 FROM usage').fetchone())
            db.execute('BEGIN IMMEDIATE')
            self.assertFalse(idx.flush_quota([live(C,40)]))
            db.rollback()
            self.assertFalse(db.execute('SELECT 1 FROM quota_accounts WHERE digest=?',(C,)).fetchone())

    def test_new_plan_keeps_same_identity_and_does_not_inherit_pending_usage(self):
        self.add(21,100)
        self.add(50,200,plan='prolite',weekly=92)
        h=self.replay(live(A,2),live(A,35),live(A,51,plan='prolite',weekly=92))
        self.assertEqual(len(h['accounts']),1)
        self.assertEqual([(c['plan'],c['used']) for c in h['cycles']],[('prolite',200),('plus',100)])
        self.assertEqual(h['cycles'][0]['previous_plan'],'plus')
        self.assertIsNone(h['anomaly'])

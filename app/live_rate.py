"""Recent local output-counter changes. Never reuse completed-turn averages."""
import math,time
from collections import deque
from enhanced_core import terminal_status

COMPLETED_SAMPLE_SECONDS = 5.
FINAL_SAMPLE_WINDOW = 1.


def summarize_rates(details):
    measured = [row for row in details if row['rate'] is not None]
    active = [row for row in measured if not row.get('recent')]
    shown = active or measured
    return dict(rate=sum(row['rate'] for row in shown) if shown else None,
                sessions=len(active), details=details, metric='observed_output',
                recent=bool(shown and not active),
                expires=min((row['expires'] for row in measured if row.get('expires') is not None), default=None))


class LiveOutputRate:
    def __init__(self):self.sessions={}
    def finish(self,sid,turn,status,*,stamp=None,now=None,historical=False):
        """A terminal belongs to its own turn, whether from IPC, history or a log."""
        s=self.sessions.get(sid)
        if not s or turn and s.get('turn') and s['turn']!=turn:return
        now=time.monotonic() if now is None else now
        wall=time.time()
        if stamp is None:stamp=wall
        if (not historical and status=='completed'
                and s['active'] and s['rate'] is not None and s['rate']>0 and s.get('increased')
                and 0<=stamp-s['sampled_at']<=FINAL_SAMPLE_WINDOW
                and 0<=now-s['seen']<=FINAL_SAMPLE_WINDOW and wall-stamp<=15):
            s['recent']=dict(session=sid,rate=s['rate'],sampled_at=s['sampled_at'],
                             interval=s['interval'],expires=now+COMPLETED_SAMPLE_SECONDS,recent=True)
        if status!='completed':s.pop('recent',None)
        s.update(turn=turn or s.get('turn'),active=False,rate=None,closed=True)
        s['points'].clear()
    def ingest(self,sid,payload,stamp,*,historical=False,now=None):
        now=time.monotonic() if now is None else now
        if not isinstance(stamp,(int,float)) or not math.isfinite(stamp):return
        wall=time.time()
        if stamp>wall+5:return
        if sid not in self.sessions and len(self.sessions)>=128:self.sessions.pop(next(iter(self.sessions)))
        s=self.sessions.setdefault(sid,dict(water=None,last_stamp=None,active=False,points=deque(maxlen=32),seen=0.,rate=None,ttl=12.,interval=None,sampled_at=None))
        kind=payload.get('type')
        turn=str(payload.get('turn_id') or '')
        outcome=terminal_status(payload)
        if s['last_stamp'] is not None and stamp<s['last_stamp'] and not (outcome and turn and turn==s.get('turn')):
            return  # An older rollout must not rewind the live counter.
        if kind in ('task_started','turn_started'):
            s.update(turn=turn,closed=False,active=not historical,rate=None,seen=now,points=deque(maxlen=32))
            if s['water'] is not None and not historical:s['points'].append((stamp,s['water']))
        elif outcome:
            self.finish(sid,turn,outcome,stamp=stamp,now=now,historical=historical)
        elif kind=='token_count':
            if turn and s.get('turn') and turn!=s['turn'] and not s.get('closed'):return
            info=payload.get('info');usage=info.get('total_token_usage') if isinstance(info,dict) else None
            out=usage.get('output_tokens') if isinstance(usage,dict) else None
            if type(out) is not int or not 0<=out<2**53:return
            previous=s['water'];previous_stamp=s['last_stamp'];s['water']=out;s['last_stamp']=stamp
            if s.get('closed') and turn and turn!=s.get('turn'):s.update(turn=turn,closed=False)
            if turn and not s.get('turn'):s['turn']=turn
            if historical or s.get('closed'):return
            # Old backlog timestamps must not masquerade as output arriving now.
            if wall-stamp>15:return
            if previous is not None and out<previous:s['points'].clear();s['rate']=None
            if not s['active']:
                # A fresh increase can attach to a task that predates our 512KB tail/bootstrap.
                if previous is None or out<=previous or previous_stamp is None or not 0<stamp-previous_stamp<=300:return
                s['active']=True;s['points'].append((previous_stamp,previous))
            points=s['points']
            if points and stamp<=points[-1][0]:return
            if points and stamp-points[-1][0]>300:
                points.clear()
                s.update(rate=None,interval=None,sampled_at=None,recent=None,increased=False)
            points.append((stamp,out))
            while len(points)>2 and (points[1][0]<stamp-10 or points[0][0]<stamp-300):
                points.popleft()
            if len(points)>=2:
                elapsed=stamp-points[0][0];delta=out-points[0][1]
                s['rate']=delta/elapsed if .1<=elapsed<=300 and delta>=0 else None;s['seen']=now
                s['interval']=elapsed;s['sampled_at']=stamp;s['ttl']=max(12.,min(180.,elapsed*2.5))
                s['increased']=previous is not None and out>previous
                if s['rate'] is not None and s['increased']:s['recent']=None
    def snapshot(self,now=None):
        now=time.monotonic() if now is None else now
        details=[]
        for sid,s in self.sessions.items():
            valid=s['active'] and s['rate'] is not None and 0<=now-s['seen']<s['ttl']
            recent=s.get('recent')
            if not valid and recent and now<recent['expires']:
                details.append(dict(recent))
            elif s['active']:
                details.append(dict(session=sid,rate=s['rate'] if valid else None,
                                    expires=s['seen']+s['ttl'] if valid else None,
                                    sampled_at=s['sampled_at'],interval=s['interval'],waiting=now-s['seen']>12))
        return summarize_rates(details)

def display(value):
    if value is None or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0:return '—'
    return f'{value/1000:.1f}k' if value>=10000 else f'{value:,.1f}'

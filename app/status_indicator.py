"""One fixed header slot. Visual activity and actionable reminders are independent."""
import time
import json
from collections import deque
from pathlib import Path
from desktop_core import atomic_json
from session_read_state import session_id,non_user_sessions
from PySide6.QtCore import Qt,QTimer,Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget
from status_ribbon import RibbonMotion,paint_ribbon

ACTIVE={'thinking','working','responding'}
WORK_ORDER=('think','work','reply','other')


def phase(state,display=''):
    if state=='working' and display=='正在等待其他聊天':return 'other'
    return {'thinking':'think','responding':'reply'}.get(state,'work')

class StatusIndicator(QWidget):
    changed=Signal()
    focusResult=Signal(int,str)
    def __init__(self,parent=None,clock=None):
        super().__init__(parent)
        self.setObjectName('codex_status_indicator');self.setFixedSize(22,22)
        self.clock=clock or time.monotonic
        self.state='idle';self.active=0;self.waiting=0;self.completed=False
        self.busy_since=self.clock();self.completed_at=None;self.seen=deque(maxlen=64)
        self.unread=[];self.store=None;self.ledger=None;self.acknowledged_at=None;self.excluded_sessions=set()
        self.island=False;self._last_signature=None
        self.completion_times={};self.session_summary=''
        self._hidden_at=self.clock();self._motion_offset=0.;self._motion_holds={'hidden'}
        self.motion=RibbonMotion(self._motion_now())
        self.roster=None;self.waiting_reason='';self.collaborating=False
        self._phase_session='';self._just_finished=''
        self.focus_watch=None;self._focus_version=0;self._targets=();self._focused=''
        self.focusResult.connect(self._receive_focus,Qt.ConnectionType.QueuedConnection)
        self._tick_at=None;self._paint_at=None
        # Retain ~19 seconds at the fast cadence, spanning the 10-second
        # runtime snapshot interval so a periodic pause cannot fall between samples.
        self._tick_gaps=deque(maxlen=1200);self._paint_gaps=deque(maxlen=1200);self._paint_costs=deque(maxlen=300)
        self.timer=QTimer(self);self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(16);self.timer.timeout.connect(self._tick)
        self._sync()

    def is_busy(self):return self.state in ACTIVE or self.active>0

    def set_store(self,path,home=None):
        self.store=Path(path)
        from completion_ledger import CompletionLedger
        self.ledger=CompletionLedger(self.store.with_suffix('.sqlite3'))
        try:
            data=json.loads(self.store.read_text(encoding='utf-8'))
            def keys(value):
                return [(session_id(v[0]),v[1]) for v in value if isinstance(v,list) and len(v)==2 and all(isinstance(s,str) and len(s)<=512 for s in v)] if isinstance(value,list) else []
            if isinstance(data,dict):
                stored_unread=keys(data.get('unread',[]))
                self.unread=[key for key in stored_unread if key[0] and key[1]]
                self.seen=deque(keys(data.get('seen',[])),maxlen=64)
                for key in stored_unread:
                    if key not in self.unread and key not in self.seen:self.seen.append(key)
                # Older builds could persist child completions after reading an
                # inherited parent header. Remove only proven child notices;
                # retain seen keys so stale events cannot resurrect them.
                from codex_connection import data_home
                excluded=non_user_sessions(data_home(home),[sid for sid,turn in self.unread])
                repaired=self.exclude_sessions(excluded)
                if not repaired and self.unread!=stored_unread:self._save()
        except (OSError,ValueError):pass
        self.ledger.remember(list(self.seen)+self.unread)
        self._sync();self.update()

    def _save(self):
        if self.store:
            try:
                atomic_json(self.store,dict(unread=self.unread,seen=list(self.seen)))
                if self.ledger:self.ledger.remember(list(self.seen)+self.unread)
            except OSError:pass

    def acknowledge(self,session=None):
        sid=session_id(session) if session is not None else None
        return self.acknowledge_keys(k for k in self.unread if sid is None or k[0]==sid)

    def acknowledge_keys(self,keys):
        # A new completion arriving during a click must remain unread.
        keys=set(keys)
        if not keys.intersection(self.unread):return False
        self.unread=[k for k in self.unread if k not in keys]
        self.acknowledged_at=self.clock()
        if not self.unread:
            self.completed_at=None;self.completed=False
            if self.state=='complete':self.state='idle'
        self._save();self._sync();self.update();return True

    def exclude_sessions(self,ids):
        """Repair proven internal notices without a user-read acknowledgement."""
        ids={session_id(s) for s in ids};self.excluded_sessions.update(ids)
        removed=[k for k in self.unread if k[0] in ids]
        if not removed:return False
        for key in removed:
            if key not in self.seen:self.seen.append(key)
        self.unread=[k for k in self.unread if k[0] not in ids]
        self.acknowledged_at=None
        if not self.unread:self.completed_at=None
        self._save();self._sync();self.update();return True

    def acknowledge_seen(self,keys):
        seen={(session_id(s),str(t)) for s,t in keys}
        before=len(self.unread)
        self.unread=[key for key in self.unread if key not in seen or self.clock()-self.completion_times.get(key,-float('inf'))<2]
        if len(self.unread)==before:return False
        self.acknowledged_at=None;self.completed=False
        if not self.unread:self.completed_at=None
        if not self.is_busy() and self.state=='complete':self.state='idle'
        self._save();self._sync();self.update();return True

    def observe(self,event):
        self._retire_resumed_notice(event)
        if event.get('user_message') and event.get('session'):self.acknowledge(event['session'])
        was_busy=self.is_busy()
        self.state=event.get('state','idle')
        self._phase_session=session_id(event.get('session') or '')
        self._just_finished=''
        self.waiting_reason=event.get('waiting_reason','') if self.state=='waiting' else ''
        self.collaborating=self.state=='working' and event.get('display')=='正在等待其他聊天'
        count=event.get('active',0)
        self.active=max(0,count) if isinstance(count,(int,float)) else 0
        count=event.get('waiting',0)
        self.waiting=max(0,count) if isinstance(count,(int,float)) else 0
        if self.is_busy():
            self.completed=False
            if not was_busy:self.busy_since=self.clock()
        elif self.state in ('offline','interrupted'):
            self.completed=False
        self._sync();self.update()

    def _retire_resumed_notice(self,event):
        """A new working turn supersedes only this session's old completion."""
        sid=session_id(event.get('session',''));turn=str(event.get('turn') or '')
        if not sid or not turn or event.get('state') not in ACTIVE:return
        removed=[key for key in self.unread if key[0]==sid and key[1]!=turn]
        if not removed:return
        # A replay of an already completed turn is not evidence of new work.
        current=(sid,turn)
        if current in self.seen or current in self.unread or self.ledger and self.ledger.contains(current):return
        self.unread=[key for key in self.unread if key not in removed]
        for key in removed:self.completion_times.pop(key,None)
        self.completed=False;self.acknowledged_at=None
        if not self.unread:self.completed_at=None
        # Keep seen IDs and the durable ledger: retired completions stay deduped.
        self._save()

    def notify_complete(self,event):
        key=(session_id(event.get('session','')),str(event.get('turn','')))
        if key[0] in self.excluded_sessions:return False
        if not key[0] or not key[1]:return False
        if key in self.seen or key in self.unread or self.ledger and self.ledger.contains(key):return False
        self.seen.append(key)
        if key not in self.unread:self.unread.append(key)
        self.completion_times[key]=self.clock()
        if len(self.completion_times)>128:self.completion_times={k:v for k,v in self.completion_times.items() if k in self.unread}
        self.acknowledged_at=None
        # The monitor emits the aggregate status immediately after completion.
        # Retain other running tasks, then reconcile with that status event.
        if any(v['session']==key[0] for v in self._sessions({'waiting'})):
            self.waiting=max(0,self.waiting-1)
        self.active=max(0,self.active-1)
        self.waiting=min(self.active,self.waiting)
        self.state='waiting' if self.active and self.active==self.waiting else 'working' if self.active else 'complete'
        self._phase_session=''
        self._just_finished=key[0]
        # The receipt precedes the roster write on the desktop path. Avoid
        # inserting a synthetic "work" frame before the next aggregate event.
        self.collaborating=False
        if self.state=='waiting':
            pending=[v for v in self._sessions({'waiting'}) if v['session']!=key[0]]
            self.waiting_reason=pending[0].get('waiting_reason','') if pending else ''
        elif self.active==1:
            left=[v for v in self._sessions(ACTIVE) if v['session']!=key[0]]
            if len(left)==1:
                self.state=left[0]['state']
                self.collaborating=self.state=='working' and left[0]['text']=='正在等待其他聊天'
                self.waiting_reason=left[0].get('waiting_reason','')
        self.completed=True;self.completed_at=self.clock()
        self._save()
        self._sync(completion=True);self.update();return True

    def _sessions(self,states):
        if self.roster is None:return []
        return [v for v in self.roster.items.values() if v['state'] in states]

    def request_text(self):
        reasons={v.get('waiting_reason','') for v in self._sessions({'waiting'})}
        if self.state=='waiting':reasons.add(self.waiting_reason)
        return '待你确认' if reasons=={'approval'} else '待你输入' if reasons=={'input'} else '待你操作'

    def watch_foreground(self,home,stop):
        from status_focus import FocusWatch
        # Initialise comtypes on the application thread, then give UI Automation
        # its own MTA on the worker. Absence of UIA leaves priority deterministic.
        try:
            import comtypes
        except (ImportError,OSError):
            return
        self.focus_watch=FocusWatch(home,stop,self.focusResult.emit)
        self._sync()

    def _watch(self,targets):
        if 'surface' in self._motion_holds:
            return
        if self._motion_holds or not self.isVisible():targets=()
        if targets!=self._targets:
            self._targets=targets
            if self._focused not in targets:self._focused=''
        if self.focus_watch is not None:
            self._focus_version=self.focus_watch.track(targets)

    def _receive_focus(self,version,sid):
        if version!=self._focus_version or (sid and sid not in self._targets):return
        if sid!=self._focused:
            self._focused=sid
            self._sync()
            self.update()

    def _work_phases(self):
        # Use the roster's live text, never the transient "已等待聊天" label.
        n=max(0,int(self.active)-max(int(self.waiting),int(self.state=='waiting')))
        if self.state in ACTIVE:n=max(1,n)
        if not n:return {}
        rows=[v for v in self._sessions(ACTIVE) if v['session']!=self._just_finished
              and v['session'] not in self.excluded_sessions]
        rows.sort(key=lambda v:v.get('updated',0),reverse=True)
        phases={v['session']:phase(v['state'],v.get('text')) for v in rows[:n]}
        if self.state in ACTIVE and (self._phase_session or not phases):
            key='other' if self.collaborating else phase(self.state)
            phases={self._phase_session:key,**{s:k for s,k in phases.items() if s!=self._phase_session}}
            phases=dict(list(phases.items())[:n])
        if not phases:phases['']='work'
        return phases

    def _roles(self,watch=False):
        phases=self._work_phases()
        if watch:
            choices=tuple(sorted(s for s in phases if s)) if len(set(phases.values()))>1 else ()
            self._watch(choices if len(choices)>1 else ())
        alert=('ask' if self.state=='waiting' or self.waiting else
               'offline' if self.state=='offline' else 'pause' if self.state=='interrupted' else '')
        if not phases:return alert or ('done' if self.unread else 'idle'),'',''
        order=sorted(phases.values(),key=WORK_ORDER.index)
        main=phases.get(self._focused,order[0]) if self._focused else order[0]
        order.remove(main)
        other=next((k for k in order if k!=main),order[0] if order else '')
        return main,other,alert or ('done' if self.unread else '')

    def glyph_key(self):
        # Existing title, task count, accessibility and capsule still expose
        # an actionable request even when work is the main animation.
        if self.state=='waiting' or self.waiting>0:return 'ask'
        return self._roles()[0]

    def visual(self,now=None):
        return {'ask':'waiting','done':'attention','offline':'warning','pause':'paused',
                'idle':'idle'}.get(self.glyph_key(),'busy')

    def _sync(self,completion=False):
        main,secondary,alert=self._roles(watch=True)
        key='ask' if alert=='ask' else main
        from settings_controls import motion_enabled
        self.motion.set_state(main,self._motion_now(),secondary=secondary,alert=alert,completion=completion,
                              animate=motion_enabled() and (self.isVisible() or 'surface' in self._motion_holds))
        request=self.request_text() if key=='ask' else ''
        signature=(key,main,secondary,alert,request,self.state,self.active,self.waiting,len(self.unread))
        if signature==self._last_signature:
            self._sync_timer();return
        labels={'done':'任务已完成','work':'正在执行任务','think':'正在思考','reply':'正在回复',
                'ask':request,'other':'等待其他会话，无需你操作','pause':'任务已中断',
                'offline':'未连接或监听异常','idle':'待命'}
        text='Codex '+labels[main]
        if secondary and secondary!=main:text+='\n其他会话'+labels[secondary]
        if alert and alert!='done':text+='\n'+labels[alert]
        if self.unread:text+=f'\n{len(self.unread)} 条完成提醒待查看'
        self.setToolTip(text);self.setAccessibleName(text.replace('\n','，'))
        self._sync_timer()
        self._last_signature=signature;self.changed.emit()

    def _sync_timer(self):
        from settings_controls import motion_enabled
        running=motion_enabled() and self.isVisible() and not self._motion_holds and self.motion.moving(self._motion_now())
        if running:
            interval=self.motion.interval(self._motion_now())
            if self.timer.interval()!=interval:self.timer.setInterval(interval)
            if not self.timer.isActive():self.timer.start()
        elif not running:
            self.timer.stop();self._tick_at=None;self._paint_at=None

    def set_island(self,value):self.island=value;self.update()

    def motion_policy_changed(self):
        from settings_controls import motion_enabled
        if not motion_enabled():self.motion.settle()
        self._sync_timer();self.update()

    def _motion_now(self,now=None):
        now=self.clock() if now is None else now
        return (self._hidden_at if self._hidden_at is not None else now)-self._motion_offset

    def freeze_motion(self,reason='surface'):
        if not self._motion_holds:self._hidden_at=self.clock()
        self._motion_holds.add(reason);self.timer.stop()
        if reason=='hidden' and 'surface' not in self._motion_holds:self._watch(())
        self._tick_at=None;self._paint_at=None

    def resume_motion(self,reason='surface'):
        self._motion_holds.discard(reason)
        if not self._motion_holds and self._hidden_at is not None:
            self._motion_offset+=self.clock()-self._hidden_at;self._hidden_at=None
        self._sync()

    def _tick(self):
        now=time.perf_counter()
        if self._tick_at is not None:self._tick_gaps.append((now-self._tick_at)*1000)
        self._tick_at=now
        self._sync_timer()
        if self.updatesEnabled():self.update()

    def timing_snapshot(self):
        def summary(values):
            if not values:return dict(samples=0)
            ordered=sorted(values)
            return dict(samples=len(ordered),p50Ms=round(ordered[len(ordered)//2],3),
                        p95Ms=round(ordered[int(len(ordered)*.95)],3),maxMs=round(ordered[-1],3),
                        over50ms=sum(v>50 for v in ordered))
        return dict(intervalMs=self.timer.interval(),precise=True,timerActive=self.timer.isActive(),
                    callback=summary(self._tick_gaps),paint=summary(self._paint_gaps),paintCpu=summary(self._paint_costs),
                    displayFpsMeasured=False)

    def showEvent(self,event):
        if 'surface' not in self._motion_holds and self._hidden_at is not None and self.clock()-self._hidden_at>.4:
            self.motion.settle()
        super().showEvent(event);self.resume_motion('hidden')

    def hideEvent(self,event):
        self.freeze_motion('hidden');super().hideEvent(event)

    def paintEvent(self,event):
        started=time.perf_counter()
        animating=self.timer.isActive() and not self._motion_holds
        if self._paint_at is not None and animating:self._paint_gaps.append((started-self._paint_at)*1000)
        self._paint_at=started if animating else None
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self.width()/16,self.height()/16)
        from settings_controls import motion_enabled
        pose=self.motion.sample(self._motion_now(),still=not motion_enabled())
        paint_ribbon(p,pose,island=self.island)
        p.end();self._paint_costs.append((time.perf_counter()-started)*1000)

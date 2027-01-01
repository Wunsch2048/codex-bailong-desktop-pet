"""Local, read-only Codex activity adapter and desktop motion primitives."""
import json
import math
import os
import re
import time
from collections import deque
from dataclasses import dataclass,field
from datetime import datetime
from pathlib import Path
from status_reactions import tool_activity
from session_context import SessionContext
from session_read_state import session_id,is_subagent_metadata,rollout_alias,local_boot_time,before_boot


def clean_text(text, limit=180):
    if not isinstance(text, str):
        return ''
    text = re.sub(r'<(?:environment_context|in-app-browser-context|external_codex_apps_open_page)[\s\S]*?(?:</[^>]+>|/>)', '', text)
    text = re.sub(r'\b(?:sk-[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9._-]+)\b', '[已隐藏凭据]', text)
    text = re.sub(r'```[\s\S]*?```', '[代码片段]', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:limit] + ('…' if len(text) > limit else '')


def content_text(content):
    if isinstance(content, str):
        return clean_text(content)
    if not isinstance(content, list):
        return ''
    return clean_text(' '.join(c.get('text', '') for c in content if isinstance(c, dict)))


def event_time(value):
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def safe_time(value):
    stamp=event_time(value)
    return time.time() if stamp is None else stamp


TOOL_OPERATIONS={
    'send_message_to_thread':'chat_send','send_input':'chat_send',
    'wait_threads':'chat_wait','wait_agent':'chat_wait',
    'view_image':'image_view','imagegen':'image_create','image_gen':'image_create',
    'update_plan':'plan','spawn_agent':'collab_start','resume_agent':'collab_resume',
    'close_agent':'collab_close','create_thread':'thread_start','fork_thread':'thread_fork',
    'handoff_thread':'thread_handoff',
}
COLLAB_OPERATIONS={
    'wait':'chat_wait','sendinput':'chat_send','spawnagent':'collab_start',
    'resumeagent':'collab_resume','closeagent':'collab_close',
}
ITEM_OPERATIONS={
    'commandexecution':'execute','filechange':'edit','websearch':'research',
    'imageview':'image_view','imagegeneration':'image_create','plan':'plan',
    'enteredreviewmode':'review','exitedreviewmode':'review',
}
TERMINAL_FAILURES=('task_failed','turn_failed')
TERMINAL_COMPLETIONS=('task_complete','task_completed','turn_completed')
TERMINAL_ABORTS=('task_aborted','turn_aborted','task_cancelled','turn_cancelled','task_canceled','turn_canceled')


def terminal_status(payload):
    """Normalize rollout lifecycle events before updating status or live speed."""
    kind=payload.get('type')
    if kind in TERMINAL_FAILURES:return 'failed'
    if kind in TERMINAL_ABORTS:return 'interrupted'
    if kind in TERMINAL_COMPLETIONS:
        status=payload.get('status')
        if status in ('failed','error'):return 'failed'
        if status in ('interrupted','aborted','cancelled','canceled'):return 'interrupted'
        return 'completed'
    return None

CONFIRMED_OPERATIONS={'chat_send','chat_wait','image_create','thread_start','thread_fork','thread_handoff',
                      'collab_start','collab_resume','collab_close'}
SHORT_OPERATIONS=CONFIRMED_OPERATIONS|{'plan','review','web_open','web_find'}
TOOL_WRAPPERS=('functions.exec','exec','multi_tool_use.parallel')


def operation_kinds(payload):
    """Read tool names only; never turn arbitrary code/content into UI text."""
    name=str(payload.get('name') or payload.get('tool') or payload.get('tool_name') or '').lower()
    if payload.get('namespace')=='collaboration':
        collab=COLLAB_OPERATIONS.get(name.replace('_',''))
        if collab:return [collab]
    names=[name]
    if name in TOOL_WRAPPERS:
        args=payload.get('arguments',payload.get('input',''))
        if isinstance(args,str):
            # exec is a wrapper: identify only explicit nested tool invocations.
            names=re.findall(r'\btools\.([A-Za-z0-9_]+)\s*\(',args) or [name]
    kinds=[]
    for tool in names:
        leaf=re.split(r'__|\.',tool.lower())[-1]
        kind=TOOL_OPERATIONS.get(leaf)
        if kind is None:
            kind='read' if any(v in tool.lower() for v in ('read_file','read_mcp')) else tool_activity(tool)
        if kind not in kinds:kinds.append(kind)
    return kinds


def item_operations(item):
    kind=str(item.get('type','')).casefold()
    if kind in ('websearch','extension') and (kind=='websearch' or item.get('kind')=='web.search'):
        action=item.get('action')
        return [{'openPage':'web_open','findInPage':'web_find'}.get(action.get('type'),'research')
                if isinstance(action,dict) else 'research']
    if kind in ('mcptoolcall','dynamictoolcall','extension'):
        return operation_kinds(item)
    if kind in ('collabtoolcall','collabagenttoolcall'):
        tool=str(item.get('tool','')).casefold().replace('_','')
        return [COLLAB_OPERATIONS.get(tool,'tool')]
    return [ITEM_OPERATIONS[kind]] if kind in ITEM_OPERATIONS else []


def operation_failed(payload):
    result=payload.get('result',payload.get('output'))
    return (payload.get('status') in ('failed','error','declined','cancelled','canceled','interrupted')
            or payload.get('success') is False or payload.get('isError') is True
            or isinstance(result,dict) and (result.get('isError') is True or result.get('is_error') is True
                                            or result.get('success') is False))


def confirmed_output(payload):
    # Use explicit result metadata. Tool text can contain arbitrary content.
    name=str(payload.get('name') or payload.get('tool') or payload.get('tool_name') or '').lower()
    if name in TOOL_WRAPPERS:return False
    result=payload.get('output')
    return (payload.get('success') is True or payload.get('status')=='completed'
            or isinstance(result,dict) and result.get('success') is True)


def operation_label(kinds,finished=False,failed=False,images=0):
    labels={'edit':('正在编辑文件','编辑了文件'),'execute':('正在运行命令','运行了命令'),
            'research':('正在查找资料','查找了资料'),'read':('正在读取文件','读取了文件'),
            'create':('正在生成内容','生成了内容'),'tool':('正在使用工具','使用了工具'),
            'chat_send':('正在向聊天发送消息','已向聊天发送消息'),
            'chat_wait':('正在等待其他聊天','已等待聊天'),
            'image_view':('正在查看图像',f'已查看 {images} 张图像' if images else '已查看图像'),
            'image_create':('正在生成图像','已生成图像'),'plan':('正在更新计划','已更新计划'),
            'review':('正在审查代码','已结束代码审查'),
            'collab_start':('正在启动协作','已启动协作'),'collab_resume':('正在恢复协作','已恢复协作'),
            'collab_close':('正在结束协作','已结束协作'),
            'thread_start':('正在新建聊天','已新建聊天'),'thread_fork':('正在分叉聊天','已分叉聊天'),
            'thread_handoff':('正在交接聊天','已交接聊天'),
            'web_open':('正在打开网页','已打开网页'),'web_find':('正在查找网页内容','已查找网页内容')}
    if failed:
        if len(kinds)==1:
            return {'execute':'命令未成功','edit':'文件修改未成功','chat_send':'聊天消息发送失败',
                    'chat_wait':'等待聊天失败','image_create':'图像生成失败'}.get(kinds[0],'操作未成功')
        return '操作未成功'
    return ' · '.join(labels.get(kind,labels['tool'])[int(finished)] for kind in kinds)


def codex_limits(data):
    """Accept a legacy unscoped value, but never substitute a different bucket."""
    if not isinstance(data,dict):return None
    buckets=data.get('rateLimitsByLimitId')
    if buckets is not None and not isinstance(buckets,dict):return None
    if buckets:
        limits=buckets.get('codex')
    else:
        limits=data.get('rateLimits',data)
    if not isinstance(limits,dict):return None
    if any(obj.get(key) not in (None,'codex') for obj in (data,limits) for key in ('limit_id','limitId')):return None
    return limits


def _quota_window(item,allow_unknown):
    if not isinstance(item,dict):return None
    used=item.get('usedPercent',item.get('used_percent'))
    minutes=item.get('windowDurationMins',item.get('window_minutes'))
    reset=item.get('resetsAt',item.get('resets_at'))
    if used is None and allow_unknown:remaining=None
    elif type(used) in (int,float) and 0<=used<=100:remaining=round(100-used,1)
    else:return None
    if minutes is None and allow_unknown:name='额度窗口'
    elif type(minutes) in (int,float) and 0<minutes<2**53:
        name={300:'5小时',10080:'一周'}.get(minutes,f'{minutes:g}分钟')
    else:return None
    if reset is not None and (type(reset) not in (int,float) or not 0<reset<253402271999):return None
    return {'name':name,'remaining':remaining,'resetsAt':reset}


def windows_from_limits(limits,*,allow_unknown=False):
    limits=codex_limits(limits)
    if not limits:return []
    windows=[]
    for key in ('primary','secondary'):
        item=limits.get(key)
        if item is None:continue
        window=_quota_window(item,allow_unknown)
        if window is None:
            # Partial live responses are usable. Anonymous log snapshots
            # still need the complete set of clocks for matching.
            if allow_unknown:continue
            return []
        plan=limits.get('planType',limits.get('plan_type'))
        if plan:window['plan']=str(plan).lower()[:40]
        windows.append(window)
    return windows


@dataclass
class Session:
    title: str = 'Codex 对话'
    state: str = 'idle'
    message: str = '等待新的 Codex 消息'
    turn: str = ''
    closed_turn: str = ''
    completed_turn: str = ''
    done: bool = True
    source_subagent: bool = False
    attached_parent: str = ''
    provenance_known: bool = False
    display: str = ''
    calls: dict = field(default_factory=dict)
    image_items: set = field(default_factory=set)
    compacting: bool = False
    compaction_turn: str = ''
    hook_compacting: bool = False
    compaction_ended_at: float = 0
    waiting_reason: str = ''
    updated: float = 0
    runtime_active: bool|None = None
    runtime_turn: str = ''
    historical_only: bool = False
    turn_is_fallback: bool = False
    unconfirmed_turn: str = ''
    context: SessionContext = field(default_factory=SessionContext)

    @property
    def source_hidden(self):return self.source_subagent or bool(self.attached_parent)


class ActivityReducer:
    def __init__(self,boot=0):
        self.sessions = {}
        self.last_quota = None
        self.boot = boot

    def defer_turn(self,sid,turn,title=None):
        """Retain an exact IPC lookup candidate without a task, pin or reminder."""
        if not turn:return
        s=self.sessions.setdefault(sid,Session())
        if s.source_hidden or not s.done or turn in (s.closed_turn,s.completed_turn,s.turn):return
        s.unconfirmed_turn=turn
        if title:s.title=title

    def _status(self,sid,s,activity='commentary',user_message=False,turn_started=False):
        waiting=s.waiting_reason if not s.done else ''
        label={'input':'等待你的输入','approval':'等待你的批准'}.get(waiting)
        quiet=not s.done and not s.hook_compacting and s.runtime_turn==s.turn and s.runtime_active is False
        compacting=s.compacting or s.hook_compacting
        return dict(kind='status',session=sid,state='waiting' if waiting else 'idle' if quiet else 'working' if compacting else s.state,
                    text=label or ('等待新的 Codex 任务' if quiet else '正在压缩上下文' if compacting else s.message),title=s.title,turn=s.turn,
                    activity='waiting' if waiting else 'idle' if quiet else 'compact' if compacting else activity,display=label or ('等待新任务' if quiet else '正在压缩上下文' if compacting else s.display),
                    compacting=compacting,waiting_reason=waiting,waiting=sum(bool(x.waiting_reason) and not x.done and not x.source_hidden for x in self.sessions.values()),
                    user_message=user_message,turn_started=turn_started,active=sum((not x.done or x.compacting or x.hook_compacting) and not x.source_hidden and not (x.runtime_turn==x.turn and x.runtime_active is False) for x in self.sessions.values()))

    def set_runtime(self,sid,active,turn):
        """Explicit runtime idleness is reversible, never a synthetic completion."""
        s=self.sessions.get(sid)
        if not s or s.source_hidden or s.done or not turn or s.turn!=turn or not isinstance(active,bool):return []
        if active:s.historical_only=False
        if s.runtime_turn==turn and s.runtime_active is active:return []
        s.runtime_turn=turn;s.runtime_active=active
        return [self._status(sid,s)]

    def runtime_events(self,sid,active,turn):
        s=self.sessions.get(sid)
        if s and s.done and turn and turn==s.unconfirmed_turn and active is True and not s.source_hidden:
            # A matching live snapshot can confirm work started on another host.
            s.unconfirmed_turn=''
            self.restore_active(sid,dict(turn=turn,title=s.title))
        if not s or s.source_hidden or s.done or not turn or s.turn!=turn or not isinstance(active,bool):return []
        return self.set_runtime(sid,active,turn)+[dict(kind='animation_lifecycle',session=sid,turn=turn,active=active)]

    def restore_active(self,sid,event):
        turn=event['turn']
        state=self.sessions.get(sid)
        if state and (state.source_hidden or turn in (state.closed_turn,state.completed_turn,state.unconfirmed_turn)):
            return None
        if state and state.turn==turn:
            if state.done:return None
            state.title=event['title']
        else:
            if state and not state.done and state.turn and not state.historical_only:return None
            state=state or self.sessions.setdefault(sid,Session())
            state.title=event['title'];state.turn=turn;state.turn_is_fallback=False
            state.unconfirmed_turn=''
            state.done=False;state.historical_only=True;state.state='working'
            state.message=state.display='任务正在进行'
            state.compacting=False;state.hook_compacting=False;state.waiting_reason='';state.calls.clear();state.image_items.clear()
            state.runtime_turn='';state.runtime_active=None;state.updated=time.monotonic()
        return state

    def terminate(self,sid,status,turn):
        s=self.sessions.get(sid)
        if s and s.done and turn and turn==s.unconfirmed_turn and status in ('completed','failed','interrupted'):
            s.unconfirmed_turn='';s.closed_turn=turn
            return []
        if not s or s.source_hidden or s.done or not turn or s.turn!=turn or status not in ('completed','failed','interrupted'):return []
        s.done=True;s.closed_turn=turn;s.compacting=False;s.hook_compacting=False;s.waiting_reason=''
        silent=status=='completed' and s.historical_only
        s.state='idle' if silent else 'complete' if status=='completed' else 'interrupted'
        s.message=s.display='等待新的 Codex 任务' if silent else {'completed':'任务已完成','failed':'任务执行失败','interrupted':'任务已中断'}[status]
        events=[]
        if status=='completed' and not silent:events.append(dict(kind='complete',session=sid,turn=turn,title=s.title,text=s.message))
        return events+[self._status(sid,s)]

    def set_waiting(self,sid,reason,turn=''):
        s=self.sessions.setdefault(sid,Session())
        if s.source_hidden or s.done or reason not in ('','input','approval'):return []
        if turn and s.turn and turn!=s.turn:return []
        if reason==s.waiting_reason:return []
        s.waiting_reason=reason
        return [self._status(sid,s)]

    @staticmethod
    def _end_compaction(s,stamp):
        changed=s.compacting or s.hook_compacting
        s.compacting=False;s.hook_compacting=False
        s.compaction_ended_at=max(s.compaction_ended_at,stamp)
        return changed

    def set_compacting(self,sid,value,turn=''):
        s=self.sessions.setdefault(sid,Session())
        if s.source_hidden or bool(value)==s.compacting:return []
        if value and s.done and (not turn or turn in (s.closed_turn,s.completed_turn,s.turn)):return []
        if turn and s.turn and turn!=s.turn and not s.done:return []
        # A manual compact is a separate phase, not a new conversation turn.
        if not value and s.done and turn and s.compaction_turn and turn not in (s.compaction_turn,s.turn):return []
        if turn and not s.turn and not s.done:s.turn=turn
        s.compaction_turn=turn if value else ''
        if value:s.context.invalidate()
        s.compacting=bool(value)
        return [self._status(sid,s)]

    def apply(self, sid, obj, historical=False, *, archived=False):
        s = self.sessions.setdefault(sid, Session())
        s.updated=time.monotonic()
        kind = obj.get('type')
        p = obj.get('payload') or {}
        if not isinstance(p, dict):
            return []
        observed=event_time(obj.get('timestamp'))
        stamp=time.time() if observed is None else observed
        events = []
        if kind == 'session_meta':
            # A child rollout can contain the parent's inherited session_meta.
            # Only its own first header establishes provenance, permanently.
            # In forked rollouts session_id may still be the parent's ID.
            # id identifies the file's actual owner.
            owner=p.get('id') or p.get('session_id')
            if not s.provenance_known and (not owner or session_id(owner)==session_id(sid)):
                s.source_subagent=is_subagent_metadata(p);s.provenance_known=True
        if s.source_hidden:
            return []
        limits = p.get('rate_limits')
        if limits is None and isinstance(p.get('info'), dict):
            limits = p['info'].get('rate_limits')
        windows = windows_from_limits(limits)
        if windows and (not self.last_quota or stamp >= self.last_quota['observed']):
            self.last_quota = {'kind': 'quota', 'windows': windows, 'observed': stamp, 'source': 'session'}
            if not historical:
                events.append(self.last_quota)
        typ = p.get('type')
        explicit_turn=str(p.get('turn_id') or '')
        started=kind=='event_msg' and typ in ('task_started','turn_started')
        # Context readings have no task side effects. Keep them available for
        # a restored unread row even when this historical turn stays closed.
        if started or not explicit_turn or not s.turn or s.turn_is_fallback or explicit_turn==s.turn:
            s.context.observe(kind,p,observed)
        outcome=terminal_status(p) if kind=='event_msg' else None
        if historical and (archived or before_boot(observed,self.boot)):
            # Keep provenance and quota above. A settings write, refreshed
            # mtime or archive move cannot prove that a historic task is live.
            if not archived and kind=='event_msg' and (started or typ in ('item_started','item_completed')):
                self.defer_turn(sid,explicit_turn)
            if outcome and s.unconfirmed_turn and explicit_turn in ('',s.unconfirmed_turn):
                s.closed_turn=s.unconfirmed_turn;s.unconfirmed_turn=''
            return events
        if s.unconfirmed_turn and s.done and outcome and explicit_turn in ('',s.unconfirmed_turn):
            s.closed_turn=s.unconfirmed_turn;s.unconfirmed_turn=''
            return events
        if s.unconfirmed_turn and s.done and not started:
            # A missing timestamp must not turn a replay into fresh evidence.
            if historical and observed is None:return events
            item=p.get('item')
            valid_item=(kind=='event_msg' and typ in ('item_started','item_completed')
                        and explicit_turn==s.unconfirmed_turn and isinstance(item,dict) and item_operations(item))
            valid_response=(kind=='response_item' and typ in ('reasoning','function_call','custom_tool_call')
                            and explicit_turn in ('',s.unconfirmed_turn))
            if valid_item or valid_response:
                s.turn=s.unconfirmed_turn;s.unconfirmed_turn='';s.done=False;s.historical_only=historical
                s.runtime_turn='';s.runtime_active=None;s.turn_is_fallback=False
        if (kind=='event_msg' and explicit_turn and s.turn and not s.turn_is_fallback and explicit_turn!=s.turn
            and (outcome or typ in ('item_started','item_completed','error','stream_error'))):
            return events
        if s.closed_turn and s.turn==s.closed_turn:
            new_turn=str(p.get('turn_id') or '') if kind=='event_msg' and typ in ('task_started','turn_started') else ''
            if new_turn and new_turn!=s.closed_turn:s.closed_turn=''
            else:return events
        changed = False
        user_message = False
        item_kinds=[]
        item_failed=False
        retrying=False
        image_added=False
        short_status=False
        was_done, previous_turn=s.done,s.turn
        if kind=='compacted':
            # A saved compaction record proves completion, never its start.
            changed=self._end_compaction(s,stamp)
        elif kind=='event_msg' and typ in ('context_compaction_started','compaction_started'):
            s.compacting=True;changed=True
        elif kind=='event_msg' and typ in ('context_compaction_completed','context_compacted','compaction_completed'):
            changed=self._end_compaction(s,stamp)
        elif kind == 'event_msg' and typ in ('task_started', 'turn_started'):
            s.compacting=False;s.hook_compacting=False;s.waiting_reason=''
            s.unconfirmed_turn=''
            s.compaction_turn=''
            s.runtime_active=None;s.runtime_turn=''
            s.turn = explicit_turn or str(stamp)
            s.turn_is_fallback=not explicit_turn
            s.done = False
            s.state, s.message = 'thinking', '收到任务，正在思考…'
            changed = True
        elif kind == 'event_msg' and typ == 'user_message':
            user_message = True
            s.done = False
            s.state, s.message = 'thinking', '正在处理消息…'
            changed = True
        elif outcome=='failed':
            if not s.done:
                failed=self.terminate(sid,'failed',s.turn)
                if not historical:events.extend(failed)
            return events
        elif kind=='event_msg' and typ in ('error','stream_error'):
            if not s.done and (p.get('willRetry') is True or p.get('will_retry') is True):
                s.state='working';s.message=s.display='Codex 正在重试'
                changed=retrying=True
        elif outcome=='completed':
            changed=s.compacting
            s.compacting=False;s.hook_compacting=False;s.waiting_reason=''
            s.completed_turn=str(p.get('turn_id') or s.turn or '')
            if not s.done:
                s.done = True
                s.state, s.message = 'complete', '任务已完成，可以查看 Codex 回复啦。'
                if not historical:
                    events.append({'kind': 'complete', 'session': sid, 'turn': s.turn, 'title': s.title, 'text': s.message})
                changed = True
        elif outcome=='interrupted':
            s.compacting=False;s.hook_compacting=False;s.waiting_reason=''
            s.done = True
            s.state, s.message = 'interrupted', '任务已暂停或被中断'
            changed = True
        elif kind == 'event_msg' and typ in ('item_started','item_completed'):
            item = p.get('item') or {}
            if not isinstance(item,dict):return events
            it = item.get('type')
            if it == 'UserMessage' and typ=='item_completed':
                user_message = True
                s.state, s.message, s.done = 'thinking', '正在处理消息…', False
                changed = True
            elif it == 'AgentMessage' and typ=='item_completed':
                text = content_text(item.get('content'))
                if text:
                    s.state, s.message = ('responding' if item.get('phase') == 'final_answer' else 'working'), text
                    changed = True
            else:
                item_kinds=item_operations(item)
            if item_kinds:
                turn=p.get('turn_id')
                if isinstance(turn,str) and turn:
                    if turn==s.completed_turn:return events
                    # A bounded rollout tail can begin after task_started.
                    # Keep the explicit ID so IPC and history can retire it.
                    if not s.turn or s.turn_is_fallback:s.turn=turn;s.turn_is_fallback=False
                item_failed=operation_failed(item)
                finished=typ=='item_completed'
                if finished and not item_failed and str(it).casefold()=='imageview':
                    image_id=item.get('id')
                    if isinstance(image_id,str) and image_id and image_id not in s.image_items and len(s.image_items)<128:
                        s.image_items.add(image_id)
                        image_added=True
                if finished and not item_failed and not confirmed_output(item):
                    item_kinds=['tool' if operation in CONFIRMED_OPERATIONS else operation for operation in item_kinds]
                if str(it).casefold()=='enteredreviewmode':finished=False
                s.state='working'
                s.message=s.display=operation_label(item_kinds,finished,item_failed,len(s.image_items))
                short_status=typ=='item_completed' and (item_failed or any(v in SHORT_OPERATIONS for v in item_kinds))
                s.done = False
                changed = True
        elif kind == 'response_item' and typ == 'message' and p.get('role') == 'user':
            user_message = True
            s.state, s.message, s.done = 'thinking', '正在处理消息…', False
            changed = True
        elif kind == 'response_item' and typ in ('function_call', 'custom_tool_call'):
            s.state, s.message = 'working', '正在调用工具：' + clean_text(p.get('name', '工具'), 45)
            s.done = False
            changed = True
        elif kind == 'response_item' and typ == 'message' and p.get('role') == 'assistant':
            text = content_text(p.get('content'))
            if text:
                s.state, s.message = 'responding' if p.get('phase') in ('final', 'final_answer') else 'working', text
                changed = True
        elif kind == 'response_item' and typ == 'reasoning' and not s.done:
            # Never read or display hidden model reasoning.
            s.state, s.message = 'thinking', '正在思考下一步…'
            changed = True
        # Short public operation summaries are independent of commentary prose.
        # Preserve a completed operation through commentary until a real next
        # operation/thinking/final lifecycle event replaces it.
        if changed:
            if not s.done:
                if historical and (was_done or started and previous_turn!=s.turn):s.historical_only=True
                elif not historical and (not explicit_turn or explicit_turn==s.turn):s.historical_only=False
            if user_message or typ in ('task_started','turn_started'):
                s.display='正在思考';s.calls.clear()
                if started and previous_turn!=s.turn:s.image_items.clear()
            elif s.state=='complete':s.display='任务已完成'
            elif s.state=='interrupted':s.display='任务已中断';s.calls.clear()
            elif s.state=='responding':s.display='正在整理回复'
            elif kind=='response_item' and typ in ('function_call','custom_tool_call'):
                kinds=operation_kinds(p);call=str(p.get('call_id',''))
                if call:s.calls[call]=(kinds,str(p.get('name','')).lower() not in TOOL_WRAPPERS)
                while len(s.calls)>64:s.calls.pop(next(iter(s.calls)))
                s.display=operation_label(kinds)
            elif s.state=='thinking':s.display='正在思考下一步'
            if not s.display:s.display='正在处理任务'
        elif kind=='response_item' and typ in ('function_call_output','custom_tool_call_output'):
            call=s.calls.pop(str(p.get('call_id','')),None)
            if call and not s.done:
                kinds,direct=call
                failed=operation_failed(p)
                if not failed and not (direct and confirmed_output(p)):
                    kinds=['tool' if kind in CONFIRMED_OPERATIONS else kind for kind in kinds]
                short_status=failed or any(kind in SHORT_OPERATIONS for kind in kinds)
                s.state='working';s.display=operation_label(tuple(dict.fromkeys(kinds)),True,failed,len(s.image_items));changed=True
        if changed and not historical:
            activity='commentary'
            if s.state=='thinking':activity='thinking'
            elif s.state=='responding':activity='reply'
            elif s.state not in ('working',):activity=s.state
            elif kind=='response_item' and typ in ('function_call','custom_tool_call'):
                kinds=operation_kinds(p)
                activity=next((v for v in ('edit','read','research','execute') if v in kinds),tool_activity(p.get('name','')))
            elif retrying or item_failed:activity='retry'
            elif item_kinds:
                activity=next((v for v in item_kinds if v in ('execute','edit','read','research')),
                              {'image_view':'read','web_open':'research','web_find':'research'}.get(item_kinds[0],'commentary'))
            status=self._status(sid,s,activity,user_message,started)
            if (image_added or short_status or retrying) and status['state']=='working':status['short_status']=True
            events.append(status)
        return events


class RolloutTail:
    """Discovery is bounded separately from append reads of all known active tasks."""
    def __init__(self, home=None):
        from log_catalog import LogCatalog
        self.home=__import__('codex_connection').data_home(home);self.reducer=ActivityReducer(local_boot_time(self.home))
        self.catalog=LogCatalog(self.home);self.files={};self.last_scan=0;self.seeded=False
        self.health=dict(state='unknown',code='starting');self.pins=set();self.generation=None
        self.discovered=set();self.file_ids={};self.queue=[];self.by_id={}
        self.dormant={};self.dormant_queue=deque()
        self.continuations={}
        self.rate_observer=None;self.usage_observer=None
        self.attached={};self.archived=set();self._identity_checked=set();self._identity_scan=-1e9;self._hidden=set();self._rollout_aliases=set()
    def set_pins(self,ids):self.pins={session_id(s) for s in ids}
    def _check_dormant(self):
        """Rotate bounded size probes; only reopen an older rollout on growth."""
        deadline=time.perf_counter()+.01
        for _ in range(min(64,len(self.dormant_queue))):
            if time.perf_counter()>deadline:break
            path=self.dormant_queue.popleft()
            if path not in self.dormant:continue
            try:st=path.stat()
            except OSError:
                self.dormant_queue.append(path);continue
            size,owner=self.dormant[path]
            if getattr(st,'st_ino',None)!=owner or st.st_size<size:
                # Replacing a file is not evidence of a live append.
                self.dormant[path]=(st.st_size,getattr(st,'st_ino',None))
            elif st.st_size>size:
                self.queue.append((path,False))
                continue
            self.dormant_queue.append(path)

    def poll(self):
        from performance_metrics import METRICS
        now=time.monotonic();events=[];readable=0
        if self.last_scan==0:self.catalog.last_check=-1e9
        paths=self.catalog.discover();self.last_scan=now;errors=self.catalog.errors
        if self.generation!=self.catalog.revision:
            aliases={p:rollout_alias(p) for p in paths}
            # A continued page and its original rollout share one reducer,
            # including the existing alias used before the page was created.
            roots={session_id(alias):alias for alias in sorted(aliases.values())
                   if alias!=session_id(alias)}
            self.file_ids={p:roots.get(alias,alias) for p,alias in aliases.items()}
            self._rollout_aliases={session_id(p.stem) for p,alias in aliases.items()
                                   if session_id(p.stem)!=session_id(alias)}
            self.continuations={session_id(p.stem):session_id(alias) for p,alias in aliases.items()
                                if session_id(p.stem)!=session_id(alias)}
            self.generation=self.catalog.revision;new=paths-self.discovered
            self.queue=[item for item in self.queue if item[0] in paths]
            self.dormant={p:mark for p,mark in self.dormant.items() if p in paths}
            def modified(p):
                try:
                    st=p.stat()
                    if not self.seeded and self.home/'sessions' in p.parents:
                        self.dormant[p]=(st.st_size,getattr(st,'st_ino',None))
                    return st.st_mtime
                except OSError:return 0
            ordered=sorted(new,key=modified,reverse=True)
            self.queue.extend((p,self.seeded) for p in (ordered if self.seeded else ordered[:16]))
            if not self.seeded:self.dormant_queue.extend(p for p in ordered[16:] if p in self.dormant)
            self.discovered=set(paths);self.by_id={session_id(self.file_ids[p]):p for p in sorted(paths,key=lambda p:((self.home/'sessions') in p.parents,p.name))}
        if self.seeded:self._check_dormant()
        identities={session_id(s) for s in self.reducer.sessions}|self.pins
        identities.update(session_id(self.file_ids[p]) for p,new in self.queue[:32])
        if now-self._identity_scan>=5 or identities-self._identity_checked:
            from session_read_state import attached_conversations
            self.archived.intersection_update(identities)
            self.attached.update(attached_conversations(self.home,identities,archived=self.archived))
            self._identity_checked=identities;self._identity_scan=now
        for alias,s in self.reducer.sessions.items():s.attached_parent=self.attached.get(session_id(alias),'')
        active={session_id(sid) for sid,s in self.reducer.sessions.items() if not s.source_hidden and (not s.done or s.compacting)}
        important=active|self.pins
        # DB-active/unread/displayed identities are read even if their log has
        # not changed for hours or moved to the archive directory.
        candidates=[(self.by_id[s],False) for s in important if s in self.by_id]
        candidates+=self.queue[:32];self.queue=self.queue[32:]
        live_new={p for p,is_new in self.queue+candidates if is_new}
        for path,is_new in candidates:
            if path in self.files:continue
            previous=next((p for p in self.files if session_id(self.files[p]['sid'])==session_id(self.file_ids[path]) and p not in paths),None)
            if previous is not None:self.files[path]=self.files.pop(previous);continue
            sid=self.file_ids[path];canonical=session_id(sid)
            is_new=path in live_new and (self.home/'sessions') in path.parents
            if canonical!=sid and canonical in self.reducer.sessions and sid not in self.reducer.sessions:
                self.reducer.sessions[sid]=self.reducer.sessions.pop(canonical)
            try:
                st=path.stat();recognized=False
                self.reducer.sessions.setdefault(sid,Session()).attached_parent=self.attached.get(canonical,'')
                mark=self.dormant.get(path)
                resumed=bool(mark and st.st_size>mark[0] and getattr(st,'st_ino',None)==mark[1])
                offset=mark[0] if resumed else 0 if is_new else max(0,st.st_size-512000)
                skip=not is_new and not resumed and offset>0
                with path.open('rb') as header:
                    raw_header=header.readline(4*1024*1024)
                    if resumed and offset:
                        header.seek(offset-1);skip=header.read(1)!=b'\n'
                    meta=json.loads(raw_header)
                if isinstance(meta,dict) and meta.get('type')=='session_meta':
                    self.reducer.apply(sid,meta,historical=True);recognized=True
            except (ValueError,UnicodeError):recognized=False
            except OSError:
                errors+=1
                if path in self.dormant:self.dormant_queue.append(path)
                continue
            self.dormant.pop(path,None)
            self.files[path]=dict(sid=sid,offset=offset,buffer=b'',history=not (is_new or resumed),owner=getattr(st,'st_ino',None),
                skip=skip,recognized=recognized,touched=now,discovery_cutoff=st.st_ctime if is_new else None)
        for path,state in list(self.files.items()):
            if path not in paths:
                # Keep identity/state for a slow task; rebind its moved log.
                self.files.pop(path,None);continue
            try:
                size=path.stat().st_size
                if size<state['offset']:state.update(offset=0,buffer=b'',history=True,skip=False)
                if size==state['offset']:
                    readable+=1;state['history']=False;continue
                with METRICS.span('activity_read'),path.open('rb') as f:
                    f.seek(state['offset']);raw=f.read(4*1024*1024);state['offset']=f.tell();readable+=1
                METRICS.add('activity_bytes',bytes_read=len(raw));state['touched']=now
            except OSError:errors+=1;continue
            lines=(state['buffer']+raw).split(b'\n');state['buffer']=lines.pop()
            if len(state['buffer'])>4*1024*1024:state['buffer']=b'';state['skip']=True
            if state['skip'] and lines:lines.pop(0);state['skip']=False
            sid=state['sid']
            # A DB seed can use UUID while the log has a rollout-* alias.
            canonical=session_id(sid)
            if canonical!=sid and canonical in self.reducer.sessions and sid not in self.reducer.sessions:
                self.reducer.sessions[sid]=self.reducer.sessions.pop(canonical)
            archived=canonical in self.archived or self.home/'archived_sessions' in path.parents
            for line in lines:
                try:obj=json.loads(line)
                except (ValueError,UnicodeError):continue
                if not isinstance(obj,dict):continue
                if obj.get('type') in ('session_meta','event_msg','response_item','turn_context'):state['recognized']=True
                historical=state['history'] or (state.get('discovery_cutoff') is not None and safe_time(obj.get('timestamp'))<state['discovery_cutoff'])
                if self.usage_observer and obj.get('type')=='event_msg' and isinstance(obj.get('payload'),dict) and obj['payload'].get('type')=='token_count':
                    self.usage_observer(str(path.resolve()),obj,historical=historical)
                if self.rate_observer and obj.get('type')=='event_msg' and isinstance(obj.get('payload'),dict):
                    if not self.reducer.sessions[sid].attached_parent:
                        self.rate_observer(sid,obj['payload'],safe_time(obj.get('timestamp')),historical=historical)
                events.extend(self.reducer.apply(sid,obj,historical=historical,archived=archived))
            if state['offset']>=size:state['history']=False;state['discovery_cutoff']=None
        # Keep 32 recently used files plus every active/unread/displayed one.
        active={session_id(sid) for sid,s in self.reducer.sessions.items() if not s.source_hidden and (not s.done or s.compacting)}
        important|=active
        recent=sorted(self.files,key=lambda p:self.files[p]['touched'],reverse=True)[:32]
        for p,v in list(self.files.items()):
            if p in recent or session_id(v['sid']) in important:continue
            if self.home/'sessions' in p.parents:
                self.dormant[p]=(v['offset'],v['owner']);self.dormant_queue.append(p)
            self.files.pop(p)
        protected={p.stem for p in self.files}|important
        disposable=sorted((sid for sid,s in self.reducer.sessions.items() if sid not in protected and session_id(sid) not in important and s.done),key=lambda sid:self.reducer.sessions[sid].updated,reverse=True)
        for sid in disposable[256:]:self.reducer.sessions.pop(sid,None)
        if not self.seeded:
            self.seeded=True
            if self.reducer.last_quota:events.append(self.reducer.last_quota)
            events.append(dict(kind='status',state='idle' if self.files else 'offline',text='已找到本机 Codex 会话，等待新消息' if self.files else '尚未找到本机 Codex 会话，请打开 Codex 并发送消息',title='Codex 状态',active=0))
        hidden={session_id(sid) for sid,s in self.reducer.sessions.items() if s.source_hidden}|set(self.attached)|self._rollout_aliases
        if hidden!=self._hidden:
            self._hidden=hidden
            events.insert(0,dict(kind='hidden_sessions',sessions=sorted(hidden)))
            visible=[(sid,s) for sid,s in self.reducer.sessions.items() if not s.source_hidden]
            if visible:
                sid,s=max(visible,key=lambda pair:(not pair[1].done,pair[1].updated))
                # A metadata repair must also correct the aggregate count when
                # the actual task has been silent for a long time.
                events.append(self.reducer._status(sid,s))
            else:events.append(dict(kind='status',state='idle',text='等待 Codex 新任务',title='Codex 状态',active=0,waiting=0))
        recognized=any(v.get('recognized') for v in self.files.values())
        self.health=dict(state='degraded' if errors or readable and not recognized else 'available' if readable else 'unavailable',code='logs_unreadable' if errors else 'logs_schema' if readable and not recognized else 'logs_idle' if readable else 'logs_missing')
        return events



def motion_step(x, y, tx, ty, speed, dt, bounds):
    left, top, right, bottom = bounds
    tx, ty = max(left,min(tx,right)), max(top,min(ty,bottom))
    dx,dy=tx-x,ty-y
    distance=math.hypot(dx,dy)
    step=max(0,speed)*min(max(dt,0),0.1)
    if distance <= step or distance < 0.5:
        return tx,ty,True
    return max(left,min(right,x+dx/distance*step)),max(top,min(bottom,y+dy/distance*step)),False

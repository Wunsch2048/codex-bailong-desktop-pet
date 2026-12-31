"""Opt-in bridge for trusted local Codex compaction hooks."""

import json
import os
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4

from storage_locations import plain, reparse
from session_read_state import session_id

FOLDER = 'bailong-compaction'
PHASES = {'PreCompact': 'start', 'PostCompact': 'end'}
MAX_AGE = 180


def identifier(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        return None


def record(home, payload, now=None):
    if not isinstance(payload, dict):
        return
    session = identifier(payload.get('session_id'))
    turn = identifier(payload.get('turn_id'))
    phase = PHASES.get(str(payload.get('hook_event_name')))
    if not session or not turn or not phase:
        return
    home = Path(home)
    if not home.is_absolute() or not home.is_dir():
        return
    folder = plain(home / FOLDER)
    folder.mkdir(exist_ok=True)
    target = plain(folder / f'{session}.{phase}.json')
    pending = folder / f'{uuid4().hex}.tmp'
    try:
        with pending.open('x', encoding='utf-8') as output:
            json.dump(dict(turn=turn, stamp=time.time() if now is None else now,
                           manual=payload.get('trigger')=='manual'), output)
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)


def _evidence(path, state, now, observed=None, phase=None):
    try:
        if reparse(path):
            return None, 0
        with path.open('rb') as reader:
            value = json.loads(reader.read(513))
        stamp = value.get('stamp')
        turn = identifier(value.get('turn'))
        if not turn or type(stamp) not in (int, float) or not 0 < stamp <= now:
            return None, 0
        # Last receipt is diagnostic only. An expired or unrelated turn
        # cannot start/finish a current compaction or refresh health.
        if observed is not None:
            observed[phase]=max(observed.get(phase,0),stamp)
        if stamp<now-MAX_AGE:return None,0
        if state.done:
            # A manual compact can have its own turn. Never revive a closed one.
            if value.get('manual') is True and turn not in (state.turn, state.closed_turn, state.completed_turn):
                return turn, stamp
        elif turn == identifier(state.turn):
            return turn, stamp
    except (OSError, ValueError, AttributeError, RecursionError):
        pass
    return None, 0


def poll(home, targets, reducer, ipc_health, now=None, *, ready_sessions=None,observed=None,diagnose=False):
    """Project evidence for known turns. IPC resumes ownership after a snapshot."""
    events = []
    latest = 0
    now = time.time() if now is None else now
    folder = Path(home) / FOLDER
    if ready_sessions is None:
        ready_sessions=set(targets) if ipc_health.get('code')=='ipc_ready' else set()
    # Rotating a four-slot IPC subscription is not a PostCompact. Follow an
    # already observed start until its matching end, expiry or IPC takeover.
    sessions={alias:sid for sid,alias in targets.items()}
    for alias,state in reducer.sessions.items():
        if state.hook_compacting:sessions.setdefault(alias,session_id(alias))
    use_hook=(diagnose or any(sid not in ready_sessions for sid in sessions.values())) and folder.is_dir()
    if use_hook:
        try:
            folder = plain(folder)
        except (OSError, ValueError):
            use_hook = False
    for alias, state in reducer.sessions.items():
        sid = identifier(sessions[alias]) if alias in sessions else None
        value = False
        if isinstance(ready_sessions,dict) and sid in ready_sessions and not state.compacting:
            # A later non-compacting snapshot supersedes stale hook evidence.
            state.compaction_ended_at=max(state.compaction_ended_at,ready_sessions[sid])
        if use_hook and sid and (diagnose or sid not in ready_sessions) and not state.source_hidden:
            started_turn, start = _evidence(folder / f'{sid}.start.json', state, now,observed,'pre_at')
            ended_turn, end = _evidence(folder / f'{sid}.end.json', state, now,observed,'post_at')
            if sid not in ready_sessions:
                if max(start,end)>state.compaction_ended_at:
                    latest = max(latest, start, end)
                value = start > max(end if started_turn == ended_turn else 0, state.compaction_ended_at)
        if value != state.hook_compacting:
            if value:
                state.context.invalidate()
            state.hook_compacting = value
            events.append(reducer._status(alias, state))
    if latest and ipc_health.get('code')!='ipc_ready':
        ipc_health = dict(state='available', code='compaction_hook', success_at=latest)
    return events, ipc_health


def main(home):
    """Codex invokes this synchronously. Never send control output to the hook."""
    try:
        if sys.stdin is not None:
            payload = sys.stdin.buffer.read(1024 * 1024 + 1)
        elif os.name == 'nt':
            # A frozen GUI entry has no Python stdin, even with a redirected pipe.
            import ctypes
            from ctypes import wintypes
            import msvcrt
            kernel = ctypes.WinDLL('kernel32')
            handle = kernel.GetStdHandle
            handle.argtypes = [wintypes.DWORD]
            handle.restype = wintypes.HANDLE
            source = handle(-10)
            if not source or source == ctypes.c_void_p(-1).value:
                return 0
            with os.fdopen(msvcrt.open_osfhandle(source, os.O_RDONLY | os.O_BINARY), 'rb') as reader:
                payload = reader.read(1024 * 1024 + 1)
        else:
            return 0
        if len(payload) <= 1024 * 1024:
            record(home, json.loads(payload))
    except (OSError, ValueError, RecursionError):
        pass
    return 0

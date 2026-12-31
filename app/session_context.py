"""Per-conversation context, independent of billed tokens and task activity."""
from dataclasses import dataclass
import json
from pathlib import Path
import time


def _count(value):
    return value if type(value) is int and 0 < value < 2**53 else None


@dataclass(frozen=True)
class ContextReading:
    used: int | None = None
    window: int | None = None
    limit: int | None = None
    compacting: bool = False

    @property
    def fraction(self):
        if self.used is not None and self.window:
            return min(1., self.used / self.window)

    @property
    def percent(self):
        if self.fraction is None:
            return '—'
        if self.used >= self.window:
            return '100%'
        if self.used * 100 < self.window:
            return '<1%'
        return f'{min(99, round(100 * self.fraction))}%'

    @property
    def near(self):
        return bool(self.limit and self.used is not None and self.used * 100 >= self.limit * 95)


EMPTY = ContextReading()


@dataclass
class SessionContext:
    """Reduce only the rollout's last request, including the first after compaction."""
    stamp: float = 0.
    model: str = ''
    window: int | None = None
    used: int | None = None
    last_sample: tuple | None = None
    reported_limit: int | None = None
    started_window: int | None = None

    def invalidate(self):
        # A rate-limit refresh can repeat the pre-compaction token snapshot.
        # Keep its identity so it cannot make a freshly compacted thread full.
        self.used = None

    def observe(self, kind, payload, stamp):
        event = payload.get('type') if kind == 'event_msg' else None
        if kind not in ('turn_context', 'compacted') and event not in (
                'token_count', 'task_started', 'turn_started', 'context_compaction_started',
                'compaction_started', 'context_compaction_completed', 'context_compacted',
                'compaction_completed'):
            return
        if stamp is not None:
            if stamp < self.stamp:
                return
            self.stamp = stamp
        if kind == 'compacted' or (event and 'compact' in event):
            self.invalidate()
            return
        info = payload.get('info') if event == 'token_count' else payload
        if not isinstance(info, dict):
            return
        model = info.get('model')
        window = _count(info.get('model_context_window'))
        if event in ('task_started', 'turn_started'):
            self.started_window = window
        if isinstance(model, str) and model and model != self.model:
            if self.model:
                self.invalidate()
                # task_started can precede the new model name. Keep only a
                # window attested for this turn, never the previous model's.
                self.window = window or self.started_window
                self.reported_limit = None
            self.model = model
        if kind == 'turn_context':
            self.started_window = None
        if window and window != self.window:
            if self.window:
                self.invalidate()
                self.reported_limit = None
            self.window = window
        limit = _count(info.get('auto_compact_token_limit'))
        if limit:
            self.reported_limit = limit
        if event != 'token_count':
            return
        last = info.get('last_token_usage')
        used = _count(last.get('total_tokens')) if isinstance(last, dict) else None
        if not used:
            return
        self.started_window = None
        total = info.get('total_token_usage')
        sample = (used, _count(total.get('total_tokens')) if isinstance(total, dict) else None)
        if self.used is None and self.last_sample and used == self.last_sample[0]:
            if sample[1] is None or self.last_sample[1] is None:
                return
        if sample != self.last_sample:
            self.last_sample = sample
            self.used = used


class ContextLimits:
    """Read model defaults on the activity thread. Never infer a window from usage."""
    def __init__(self, home):
        self.home = Path(home)
        self._checked = None
        self._signature = None
        self._models = {}
        self._by_window = {}

    def _refresh(self):
        now = time.monotonic()
        if self._checked is not None and now - self._checked < 30:
            return
        self._checked = now
        cache = self.home / 'models_cache.json'
        config = self.home / 'config.toml'
        try:
            try:
                st = cache.stat()
            except FileNotFoundError:
                cache = self.home / 'models_cache.codex_work_desktop.json'
                st = cache.stat()
            try:
                cfg = config.stat()
            except FileNotFoundError:
                cfg = None
            sig = (cache.name, st.st_size, st.st_mtime_ns, (cfg.st_size, cfg.st_mtime_ns) if cfg else None)
            if sig == self._signature:
                return
            if st.st_size > 8 * 1024**2 or (cfg and cfg.st_size > 2 * 1024**2):
                raise ValueError('oversized model metadata')
            settings = {}
            if cfg:
                import tomllib
                settings = tomllib.loads(config.read_text(encoding='utf-8-sig'))
                profile = settings.get('profile')
                if isinstance(profile, str):
                    settings.update(settings.get('profiles', {}).get(profile, {}))
            models = json.loads(cache.read_text(encoding='utf-8-sig')).get('models', [])
            self._index(models, settings)
            self._signature = sig
        except (OSError, ValueError, AttributeError, ImportError, TypeError, RecursionError):
            self._signature = None
            self._models = {}
            self._by_window = {}

    def _index(self, models, settings):
        # Codex applies the compaction cap to the raw context window, not
        # to model_context_window (which already includes the safety margin).
        self._models = {}
        self._by_window = {}
        override = _count(settings.get('model_context_window'))
        configured = _count(settings.get('model_auto_compact_token_limit'))
        for model in models:
            if not isinstance(model, dict):
                continue
            slug = model.get('slug')
            raw = override or _count(model.get('context_window'))
            pct = _count(model.get('effective_context_window_percent'))
            if not isinstance(slug, str) or not raw or not pct or pct > 100:
                continue
            window = raw * pct // 100
            default = _count(model.get('auto_compact_token_limit'))
            limit = min(raw * 9 // 10, configured or default or raw)
            if not 0 < limit <= window:
                continue
            self._models[slug] = (window, limit)
            # A bounded tail may begin after turn_context. Use a reference
            # only if all matching model entries agree on that window.
            if self._by_window.setdefault(window, limit) != limit:
                self._by_window[window] = None

    def reading(self, state):
        if state.compacting or state.hook_compacting:
            return ContextReading(compacting=True)
        data = state.context
        if data.used is None:
            return EMPTY
        limit = data.reported_limit
        if data.window and not limit:
            self._refresh()
            if data.model:
                window, candidate = self._models.get(data.model, (None, None))
                if data.window == window:
                    limit = candidate
            else:
                limit = self._by_window.get(data.window)
        if not data.window or (limit and limit > data.window):
            limit = None
        return ContextReading(data.used, data.window, limit)

    def snapshot(self, sessions, targets):
        result = {}
        for sid in targets.pinned():
            state = sessions.get(targets.alias(sid))
            if state is not None and not state.source_hidden:
                value = self.reading(state)
                if value != EMPTY:
                    result[sid] = value
        return result

"""Local display preferences only. No display string participates in quota attribution."""
from functools import lru_cache
import json
from pathlib import Path
import re
from threading import RLock
from time import monotonic
import unicodedata

from quota_identity import valid_key
from storage_locations import data_dir

MAX_NAME = 24


def plan_label(plan):
    return {'plus':'Plus','pro':'Pro','prolite':'Pro Lite','proheavy':'Pro Heavy',
            'team':'Team','free':'Free','go':'Go','business':'Business',
            'enterprise':'Enterprise','edu':'Edu'}.get(plan, '')


def period_label(cycle):
    plan=plan_label(cycle.get('plan'))
    previous=plan_label(cycle.get('previous_plan'))
    if previous and plan and previous!=plan:
        return f'{previous} → {plan}  '+('首次观测' if cycle.get('observed_change') else '套餐变更')
    kind={'natural':'自然重置','extra':'额外补充','inferred':'起点推定','changed':'套餐或窗口变化',
          'recovered':'历史补录'}.get(cycle.get('kind'),'起点推定')
    if cycle.get('precedes'):kind='升级前记录（推定）'
    elif cycle.get('early_rise'):kind='历史补录  提前回升'
    return '  '.join(filter(None,(plan,kind)))


class AccountRow(dict):
    """The private lookup handle must not be copied into serialized snapshots."""
    def __init__(self, identity, **values):
        super().__init__(values)
        self.identity = identity if valid_key(identity) else ''


def masked_email(email):
    if not isinstance(email, str) or email.count('@') != 1 or len(email) > 254:
        return ''
    local, domain = email.strip().rsplit('@', 1)
    if not re.fullmatch(r'[\w.+~-]{1,64}', local) or not re.fullmatch(r'[A-Za-z0-9.-]+\.[a-zA-Z]{2,63}', domain):
        return ''
    # Keep at least one original character hidden, including one-letter accounts.
    return local[:min(3, len(local)-1)] + '***@' + domain.lower()


def nickname(value):
    if not isinstance(value, str):
        return ''
    return ' '.join(''.join(c for c in value if unicodedata.category(c) not in
                            ('Cc', 'Cf', 'Cs')).split())[:MAX_NAME]


class LocalNames:
    def __init__(self, folder):
        self.path = Path(folder) / 'quota-names.json'
        self.lock = RLock()
        self._verified = {}
        self.rows = None

    def _load(self):
        if self.rows is not None:
            return self.rows
        try:
            rows = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(rows, dict) or not all(valid_key(k) and isinstance(v, dict) for k,v in rows.items()):
                raise ValueError()
        except FileNotFoundError:
            rows = {}
        except (OSError, ValueError, RecursionError):
            # Never replace unreadable user preferences with an empty file.
            raise OSError('暂时无法读取账号昵称') from None
        self.rows = rows
        return rows

    def get(self, identity):
        if not valid_key(identity):
            return '', ''
        with self.lock:
            try:
                row = self._load().get(identity, {})
            except OSError:
                return '', ''
            mask = row.get('mask')
            return nickname(row.get('nickname')), mask if valid_mask(mask) else ''

    def _set(self, identity, field, value):
        from desktop_core import atomic_json
        if not valid_key(identity):
            raise ValueError('账号尚未确认')
        with self.lock:
            rows = self._load()
            row = rows.get(identity, {})
            if row.get(field, '') == value:
                return
            updated = {**rows, identity: {**row, field: value}}
            atomic_json(self.path, updated)
            self.rows = updated

    def rename(self, identity, value):
        self._set(identity, 'nickname', nickname(value))

    def mask_current(self, identity, stamp):
        # A nickname is persistent. The displayed address must be rechecked
        # after a sign-in change, and periodically even with keychain logins.
        with self.lock:
            cached = self._verified.get(identity)
            return bool(cached and cached[0] == stamp and monotonic() < cached[1])

    def remember_mask(self, identity, mask, *, stamp=None):
        if valid_key(identity) and valid_mask(mask):
            try:
                with self.lock:
                    self._set(identity, 'mask', mask)
                    self._verified[identity] = (stamp, monotonic()+900)
            except OSError:
                pass  # An optional name must never turn a valid quota read into an error.


def valid_mask(mask):
    return isinstance(mask, str) and bool(re.fullmatch(r'[\w.+~-]{0,3}\*{3}@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}', mask))


@lru_cache(maxsize=4)
def _book(folder):
    return LocalNames(folder)


def names(directory=None):
    return _book(Path(directory if directory is not None else data_dir()))


def display_names(accounts):
    book = names()
    labels = {}
    for row in accounts:
        label, mask = book.get(getattr(row, 'identity', ''))
        labels[row['id']] = label or mask or f"账号 {row['id']}"
    # A prefix stays visible when a long nickname or address has to be elided.
    from collections import Counter
    duplicates = Counter(label.casefold() for label in labels.values())
    return {i: (f'{i}  {label}' if duplicates[label.casefold()] > 1 else label)
            for i, label in labels.items()}

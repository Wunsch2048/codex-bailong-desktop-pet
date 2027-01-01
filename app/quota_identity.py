"""Anonymous local account identity, independent of subscription and reset dates."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re


SHARED = frozenset(('team', 'business', 'enterprise', 'edu', 'education', 'enterprise_cbp', 'business_cbp'))
# Keep minor server rounding but do not conflate distinct fixed clocks
# within one minute. Wider searches in the ledger are for vetoes only.
CLOCK_SLOP = 5


class QuotaWindows(list):
    """Keep the private ledger key outside the display data and diagnostics."""
    def __init__(self, windows, account=''):
        super().__init__(windows)
        self.account = account if valid_key(account) else ''


def valid_key(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def login_stamp(home):
    # Detect a login change while the short-lived app-server is querying.
    # Do not open the login file or touch a sleeping WSL share.
    from codex_connection import is_wsl_source
    if is_wsl_source(home):
        return None
    try:
        st = (Path(home) / 'auth.json').stat()
        return st.st_ino, st.st_size, st.st_mtime_ns
    except OSError:
        return None


def _secret(path):
    try:
        with path.open('rb') as f:
            return f.read(33)
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0), 0o600)
        except FileExistsError:
            with path.open('rb') as f:
                return f.read(33)
        key = os.urandom(32)
        with os.fdopen(fd, 'wb') as f:
            f.write(key)
        return key


def _valid_identity(account, shared, member):
    fields = (account, member) if shared else (account,)
    return all(isinstance(value, str) and 0 < len(value) <= 512 and value.strip() for value in fields)


def _digest(account, source, secret, *, shared=False, member=None):
    if len(secret) != 32 or not _valid_identity(account, shared, member):
        return ''
    data = json.dumps(['quota-v1', source, account.strip(),
                       member.strip().casefold() if shared else ''], separators=(',', ':'))
    return hmac.new(secret, data.encode(), hashlib.sha256).hexdigest()


def account_key(account, source, directory, *, shared=False, member=None):
    if not _valid_identity(account, shared, member):
        return ''
    try:
        secret = _secret(Path(directory) / 'quota-identity.key')
        return _digest(account, source, secret, shared=shared, member=member)
    except (OSError, ValueError):
        # A failed identity lookup must not take away the current balance.
        return ''


def bind_response(data, home, directory, read_member, *, stamp=None):
    """Drop the raw ID before any result is emitted to workers or the UI."""
    from codex_connection import source_identity
    from enhanced_core import codex_limits
    if not isinstance(data, dict):
        return data
    data = dict(data)
    account = data.pop('accountId', None)
    data.pop('_quota_key', None)
    data.pop('_quota_mask', None)
    if not account:
        return data
    limits = codex_limits(data) or {}
    plan = str(limits.get('planType') or limits.get('plan_type') or '').lower()
    shared = plan in SHARED
    from quota_names import names, masked_email
    member = None
    source = source_identity(home)
    key = '' if shared else account_key(account, source, directory)
    if shared or (key and not names(directory).mask_current(key, stamp)):
        # A workspace ID alone does not distinguish its members. Only the
        # running CLI can corroborate the member. Never persist its email.
        result = read_member()
        identity = result.get('account') if isinstance(result, dict) else None
        route = result.get('workspaceRouting') if isinstance(result, dict) else None
        routed_id = route.get('chatgptAccountId') if isinstance(route, dict) else None
        if (isinstance(identity, dict) and identity.get('type')=='chatgpt' and
                (routed_id is None or routed_id == account) and
                str(identity.get('planType') or '').lower()==plan):
            member = identity.get('email')
    if shared:
        key = account_key(account, source, directory, shared=True, member=member)
    data['_quota_key'] = key
    if key and member:
        data['_quota_mask'] = masked_email(member)
    return data


def matches_window(windows, live):
    """Require corroboration before a session event replaces a live balance."""
    matched = False
    for name in ('一周', '5小时'):
        active = next((w for w in live if w.get('name') == name), None)
        item = next((w for w in windows if w.get('name') == name), None)
        if active is None and item is None:
            continue
        # A match on one clock is not enough to replace the entire list.
        # A missing or rolled-over second clock needs a fresh live read.
        if not active or not item or (item.get('plan') and active.get('plan') and item['plan'] != active['plan']):
            return False
        end, target = item.get('resetsAt'), active.get('resetsAt')
        if not end or not target or abs(end - target) > CLOCK_SLOP:
            return False
        matched = True
    return matched


def needs_confirmation(windows, previous):
    """A session log alone must not announce an apparent refill."""
    for item in windows:
        old=next((w for w in previous if w.get('name')==item.get('name')),None)
        if not old:continue
        was,now=old.get('remaining'),item.get('remaining')
        if isinstance(was,(int,float)) and isinstance(now,(int,float)) and now>was:
            if now>=99 or now-was>1:return True
    return False

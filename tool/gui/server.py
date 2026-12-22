"""Local roster-editor server. Run:  python tool/gui/server.py   (opens http://127.0.0.1:8765). Standard library only."""
import collections, json, os, sys, threading, time, webbrowser, traceback
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote, urlsplit
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))   # the tool/ directory: xfdata (issue #15)
import model, ops, leagueteams, compare, leagues
import diagnostics, version, update_check, selfupdate
import xfdata  # X-Factor descriptions (issue #14) served to the GUI as meta['xf_info'] (issue #15)

PORT = 8765
LOCK = threading.Lock()
STATE = {'m': None, 'upd': None}      # 'upd': the unpacked update waiting for Update now to apply it
LOG = collections.deque(maxlen=200)     # recent request lines, served inside the diagnostics bundle (#31)

STATIC_DIR = os.path.join(HERE, 'static')

def static_path(rel):
    """Map a /static/<path> request to a file inside tool/gui/static (issue #4).
    Returns None for anything that could escape that directory: '..' (plain or
    %-encoded), NUL, backslashes, absolute or drive-letter paths. The URL path
    is decoded first, then the result is re-checked against its real path."""
    rel = unquote(rel)
    if not rel or '..' in rel or '\x00' in rel or '\\' in rel or rel.startswith('/'):
        return None
    p = os.path.realpath(os.path.join(STATIC_DIR, rel))
    base = os.path.realpath(STATIC_DIR)
    try:
        if os.path.commonpath([p, base]) != base:
            return None
    except ValueError:
        return None          # different drive letter (Windows)
    return p if os.path.isfile(p) else None

def need():
    if STATE['m'] is None: raise ValueError('no roster loaded yet')
    return STATE['m']

def _move_target(v):
    """'target' of /api/move: a team number (int or digit string), or an NHL
    three-letter code (converted to its dXSB number)."""
    if isinstance(v, str) and v.isdigit():
        v = int(v)
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v in model.sync.TRI_TEAM0:
        return model.sync.TRI_TEAM0[v] + 1
    raise ValueError('target must be a team number (a whole number) or an NHL team code')

def meta():
    return {'slots': model.list_slots(), 'writable': model.WRITABLE, 'xf': model.xf_catalog(),
            'xf_info': xfdata.meta_payload(),
            'teams': sorted(model.sync.TRI_TEAM0), 'skater_attrs': model.SKATER_ATTRS, 'goalie_attrs': model.GOALIE_ATTRS,
            'leagues': leagueteams.league_list(),
            'loaded': STATE['m'].slot if STATE['m'] else None, 'paths': model.PATH_INFO,
            'version': version.__version__,
            'main_slot': model.main_slot(), 'backup_keep': model.BACKUP_KEEP, 'trash_name': model.trash_name(),
            'update_notice': model.update_notice()}

def status():
    m = STATE['m']
    return {'loaded': m.slot if m else None, 'label': model.slot_label(m.slot) if m else None,
            'edited': len(m.edited) if m else 0, 'pending': len(m.journal.entries) if m else 0,
            'redo': len(m.journal.redo_stack) if m else 0,
            # entries Undo can take back: an entry that added new rows (a created player) is pending but not undoable
            'undoable': sum(1 for e in m.journal.entries if e['revertible']) if m else 0,
            'log': [{'id': i, 'who': w, 'what': c} for i, w, c in m.log][-50:] if m else []}

def jop(m, kind, fn, label=None, players=None, label_fn=None):
    """Run one edit operation as a single journal entry (issue #23). The entry is committed
    even when the operation fails partway (the DB has actually changed then, so throwing
    away the record would lose it); an operation that wrote nothing leaves no entry behind."""
    m.journal.begin(kind, label)
    try:
        out = fn()
    except Exception as e:
        m.journal.commit(label=(label or kind) + ' - failed: ' + str(e), players=players)
        raise
    if label_fn:
        lab = label_fn(out)
    elif isinstance(out, str) and out:
        lab = out
    elif isinstance(out, (list, tuple)) and out and isinstance(out[-1], str):
        lab = out[-1]
    elif isinstance(out, dict) and isinstance(out.get('message'), str):
        lab = out['message']
    else:
        lab = label
    m.journal.commit(label=lab, players=players)
    return out

class H(BaseHTTPRequestHandler):
    # The API only answers the editor's own page. A page from another origin (a DNS-rebinding
    # attack, or a form/fetch from any web page the person has open) must be refused.
    LOOPBACK = ('127.0.0.1', 'localhost')
    EDITOR_HEADER = 'X-NHL24-Editor'

    def _host_ok(self):
        """The Host header must name the loopback address. A rebinding attack resolves its own
        domain to 127.0.0.1 but still sends that domain in Host, so checking Host stops it; a
        missing Host is refused too."""
        host = (self.headers.get('Host') or '').rsplit(':', 1)[0].strip().lower()
        return host in self.LOOPBACK

    def _origin_ok(self):
        """A request that carries Origin must come from this editor's own page: http scheme,
        loopback host, same port as the Host header. No Origin is fine (tests, curl, same-origin GETs)."""
        origin = self.headers.get('Origin')
        if not origin: return True
        try:
            p = urlsplit(origin)
        except ValueError:
            return False
        if p.scheme != 'http' or (p.hostname or '').lower() not in self.LOOPBACK: return False
        return p.netloc == (self.headers.get('Host') or '')

    def _refuse(self, why):
        self.send(403, {'error': why, 'code': 'refused'})

    def log_message(self, fmt, *a):
        # keep the last 200 request lines in memory; the diagnostics bundle
        # (GET /api/diagnostics, issue #31) ships them for support
        LOG.append(time.strftime('%Y-%m-%d %H:%M:%S') + ' ' + self.address_string() + ' ' + fmt % a)
    def send(self, code, obj, ctype='application/json'):
        b = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store'); self.end_headers(); self.wfile.write(b)
    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(n) or b'{}')
    def do_GET(self):
        if not self._host_ok():   # stop DNS rebinding before anything else
            return self._refuse('This request did not come from the editor page (Host: %s). Only the editor itself can talk to it.' % (self.headers.get('Host') or 'none'))
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            with LOCK:
                if u.path in ('/', '/index.html'):
                    return self.send(200, open(os.path.join(HERE, 'index.html'), 'rb').read(), 'text/html; charset=utf-8')
                if u.path == '/portrait.js': return self.send(200, open(os.path.join(HERE, 'portrait.js'), 'rb').read(), 'application/javascript')
                if u.path.startswith('/static/'):
                    fp = static_path(u.path[8:])
                    if fp is None: return self.send(404, {'error': 'not found'})
                    ct = ('text/css; charset=utf-8' if fp.endswith('.css')
                          else 'application/javascript; charset=utf-8' if fp.endswith('.js')
                          else 'application/octet-stream')
                    return self.send(200, open(fp, 'rb').read(), ct)
                if u.path.startswith('/api/portrait/'):
                    tail = u.path.rsplit('/', 1)[1]
                    if tail.endswith('.png'): return self.send(200, ops.portrait_png(need(), int(tail[:-4])), 'image/png')
                    return self.send(200, ops.portrait_info(need(), int(tail)))
                if u.path == '/api/portraits': return self.send(200, ops.portrait_library(need()))
                if u.path.startswith('/api/portraits/') and u.path.endswith('.png'):
                    # preview of a file by raw game id (orphan files have no player row index)
                    wid = u.path.rsplit('/', 1)[1][:-4]
                    if not wid.isdigit(): return self.send(404, {'error': 'not found'})
                    f = os.path.join(model.PORT_DIR, 'src', wid + '.png')
                    if not os.path.isfile(f): return self.send(404, {'error': 'no preview stored'})
                    return self.send(200, open(f, 'rb').read(), 'image/png')
                if u.path == '/api/meta': return self.send(200, meta())
                if u.path == '/api/status': return self.send(200, status())
                if u.path == '/api/pending':
                    # issue #23: the Review-changes drawer. 200 even with no roster loaded.
                    m = STATE['m']
                    if m is None: return self.send(200, {'pending': 0, 'redo': 0, 'entries': []})
                    return self.send(200, {'pending': len(m.journal.entries), 'redo': len(m.journal.redo_stack), 'entries': m.journal.api_entries()})
                if u.path == '/api/paths': return self.send(200, model.PATH_INFO)
                if u.path == '/api/backups': return self.send(200, {'backups': model.list_backups()})
                if u.path == '/api/players':
                    # The extra filters (issue #34) are validated before the
                    # search: `league` against the registry keys, mirroring
                    # /api/teams?league= (a bare ?league= is caught by the
                    # keep_blank_values re-parse); the values are only ever
                    # used as comparison constants, never to build a path.
                    league = q.get('league')
                    if league is None:
                        league = next((v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items() if k == 'league'), None)
                    if league is not None and league not in leagueteams.KNOWN_KEYS:
                        return self.send(400, {'error': f"unknown league {league!r}; known keys: {', '.join(leagueteams.KNOWN_KEYS)}"})
                    def _range(k):
                        raw = q.get(k)
                        if raw is None or raw == '': return None   # empty input = 'any' (no constraint), per the UI labels
                        try: return int(raw)
                        except ValueError:
                            raise ValueError(f'{k} must be a whole number, got {raw!r}')
                    hand = q.get('hand', '')
                    if hand not in ('', 'R', 'L'):
                        return self.send(400, {'error': f"hand must be 'R' or 'L', got {hand!r}"})
                    xf = 0
                    if q.get('xf') not in (None, ''):
                        try: xf = int(q['xf'])
                        except ValueError:
                            return self.send(400, {'error': f"xf must be a whole number, got {q['xf']!r}"})
                        if xf < 0:
                            return self.send(400, {'error': f'xf must be >= 0, got {xf}'})
                    L, n = need().search(q.get('q', ''), q.get('team', ''), q.get('pos', ''), q.get('nhl', '1') == '1', int(q.get('limit', 1000)), q.get('sort', 'ovr'), q.get('dir', 'desc') == 'desc', q.get('lvl') or None,
                                         league=league, agemin=_range('agemin'), agemax=_range('agemax'),
                                         ovmin=_range('ovmin'), ovmax=_range('ovmax'), hand=hand, xf=xf, fa=q.get('fa', '') == '1')
                    return self.send(200, {'players': L, 'total': n})
                if u.path == '/api/export.csv':
                    m = need(); b_ = ops.export_csv(m).encode('utf-8-sig')
                    self.send_response(200); self.send_header('Content-Type', 'text/csv; charset=utf-8'); self.send_header('Content-Length', str(len(b_)))
                    self.send_header('Content-Disposition', 'attachment; filename="%s_players.csv"' % m.slot); self.end_headers(); self.wfile.write(b_); return
                if u.path == '/api/exportpkg':
                    fn, b_ = ops.export_package(need(), q.get('title', ''))
                    self.send_response(200); self.send_header('Content-Type', 'application/zip'); self.send_header('Content-Length', str(len(b_)))
                    self.send_header('Content-Disposition', 'attachment; filename="%s"' % fn); self.end_headers(); self.wfile.write(b_); return
                if u.path == '/api/diagnostics':
                    # issue #31: the support bundle. Works with no roster loaded,
                    # and must never contain save data (see diagnostics.py).
                    fn, b_ = diagnostics.build_zip(diagnostics.collect(STATE['m'], list(LOG)))
                    self.send_response(200); self.send_header('Content-Type', 'application/zip'); self.send_header('Content-Length', str(len(b_)))
                    self.send_header('Content-Disposition', 'attachment; filename="%s"' % fn); self.end_headers(); self.wfile.write(b_); return
                if u.path == '/api/realcheck': return self.send(200, ops.realcheck(need(), q.get('refresh', '1') != '0'))
                if u.path == '/api/myratings': return self.send(200, ops.myratings.preview(need()))     # issue 14: read only
                if u.path == '/api/update-check':
                    # issue #32: the tool's one network call for updates, made when this
                    # request arrives (the Check button, or the daily start-up notice that
                    # the person can switch off). A failure (offline) is a 200 with ok:False - the
                    # Help page shows it as a note, not an error.
                    try:
                        info = update_check.check()
                        return self.send(200, {'ok': True, 'current': version.__version__, **info, 'can_update': selfupdate.can_update(info)})
                    except Exception as e:
                        return self.send(200, {'ok': False, 'current': version.__version__,
                                               'error': 'Could not reach the GitHub releases page (%s). If you are offline that is expected - reconnect and try again, or look it up yourself: %s' % (e, update_check.RELEASES_PAGE)})
                if u.path == '/api/patch/export':
                    return self.send(200, ops.export_patch(need()))      # the .nhlpatch.json for the open roster (issue #26)
                if u.path.startswith('/api/dfo/team/'):   # one team's lines for the Fill from Daily Faceoff button (lines window)
                    return self.send(200, ops.dfo_team(need(), unquote(u.path[len('/api/dfo/team/'):]), q.get('refresh', '1') != '0'))
                if u.path == '/api/dfo':
                    tl = [t for t in q.get('teams', '').upper().split(',') if t] if 'teams' in q else None   # picked teams; absent = all 32
                    return self.send(200, ops.dfo_preview(need(), q.get('refresh', '1') != '0', tl))
                if u.path == '/api/sync/sources':
                    # issue #20: the Sync page's source picker. Registry only -
                    # no roster needed, so no need() call.
                    return self.send(200, {'sources': ops.sync_source_info()})
                if u.path == '/api/sync/preview':
                    # issue #20: the generic preview (?source= is a registry key,
                    # ?refresh= only reaches sources whose fetch accepts it).
                    # A source that is registered but has no data returns
                    # ok:False with guidance, not an error; an unknown key 400s
                    # (get_source's KeyError lists the known keys).
                    return self.send(200, ops.sync_preview(need(), q.get('source', ''), q.get('refresh', '0') != '0'))
                if u.path == '/api/links/search':
                    # issue #20: search box of the Sync page's unmatched list
                    # (normalised substring over the open save)
                    return self.send(200, {'players': ops.sync_link_search(need(), q.get('source', ''), q.get('q', ''))})
                if u.path == '/api/lines/check':
                    # Check all lines (issue #11, plan item 11): ?league=<key>
                    # defaults to 'nhl'. Keys are validated against the whole
                    # registry (the "unknown" bucket included: it is a
                    # read-only league with an info-only report). The parse_qs
                    # above drops blank values, so re-parse the query to catch
                    # a bare ?league= too. The key is only ever a registry
                    # key, never used to build a path or query.
                    key = q.get('league')
                    if key is None:
                        key = next((v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items() if k == 'league'), None)
                    if key is None: key = 'nhl'
                    if key not in leagues.LEAGUES:
                        return self.send(400, {'error': 'unknown league %r; known keys: %s' % (key, ', '.join(leagues.LEAGUES))})
                    return self.send(200, ops.lines_check(need(), key))
                if u.path == '/api/ahlsync/info':
                    import fetch_ahl
                    return self.send(200, fetch_ahl.get_ahl_file_info())
                # /api/ahlsync/apply changes the open roster, so it is POST-only: a GET could be
                # triggered by an <img> tag on any web page. The POST route below is the only way in.
                if u.path == '/api/ahlsync': return self.send(200, ops.ahl_preview(need()))
                if u.path == '/api/offseason/preview':
                    # Offseason wizard preview (issue #28, plan item 28):
                    # ?step=<wizard step>, plus n= for the age step and
                    # age= for the retire step (both default to 1 / 42).
                    # A preview writes nothing, so no journal entry.
                    step = q.get('step')
                    if step not in ops.OFFSEASON_STEPS:
                        return self.send(400, {'error': 'unknown offseason step %r; use one of: %s' % (step, ', '.join(ops.OFFSEASON_STEPS))})
                    def _num(key, default):
                        raw = q.get(key)
                        if raw is None:
                            return default
                        try:
                            return int(raw)
                        except ValueError:
                            raise ValueError('%s must be a whole number, got %r' % (key, raw))
                    if step == 'age':
                        r = ops.offseason_age_preview(need(), _num('n', 1))
                    elif step == 'retire':
                        r = ops.offseason_retire_preview(need(), _num('age', 42))
                    elif step == 'draft':
                        r = ops.offseason_draft_preview(need())
                    elif step == 'assign':
                        r = ops.offseason_assign_preview(need())
                    elif step == 'unsigned':
                        r = ops.offseason_unsigned_preview(need())
                    else:
                        r = ops.offseason_fill_preview(need())
                    return self.send(200, {**r, **status()})
                if u.path.startswith('/api/lines/'): return self.send(200, ops.lines_state(need(), u.path.rsplit('/', 1)[1]))
                if u.path == '/api/leagues': return self.send(200, {'leagues': leagueteams.league_list()})
                if u.path == '/api/teams':
                    # ?league= is validated against the registry keys (minus the "unknown"
                    # bucket); anything else (empty, a number, odd characters) -> 400
                    # (issue #8). The parse_qs above drops blank values, so re-parse the
                    # query here to catch a bare ?league= too. The value is only ever used
                    # as a registry key, never to build a path or query.
                    key = q.get('league')
                    if key is None:
                        key = next((v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items() if k == 'league'), None)
                    if key is None: key = 'nhl'   # no parameter: exactly today's behaviour
                    if key != 'nhl' and key not in leagueteams.KNOWN_KEYS:
                        return self.send(400, {'error': f"unknown league {key!r}; known keys: {', '.join(leagueteams.KNOWN_KEYS)}"})
                    m = need()
                    return self.send(200, {'teams': m.teams() if key == 'nhl' else m.teams(league=key)})
                if u.path.startswith('/api/team/'): return self.send(200, need().team(u.path.rsplit('/', 1)[1]))
                if u.path == '/api/team':
                    # ?n=<team number> (issue #9, plan item 09): n is a dXSB
                    # number (team0 + 1). parse_qs above drops blank values, so
                    # re-parse the query to catch a bare ?n= too. The value is
                    # only ever passed to model.team_by_number, never used to
                    # build a path or query; a number in no league 400s there
                    # with a clear message. /api/team/<tri> above stays the NHL
                    # route, exactly as before.
                    raw = next((v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items() if k == 'n'), None)
                    if raw is None:
                        return self.send(400, {'error': 'missing team number: use /api/team?n=<team number>'})
                    try:
                        n = int(raw)
                    except ValueError:
                        return self.send(400, {'error': f'team number must be an integer, got {raw!r}'})
                    return self.send(200, need().team_by_number(n))
                if u.path.startswith('/api/player/'):
                    return self.send(200, need().detail(int(u.path.rsplit('/', 1)[1])))
            self.send(404, {'error': 'not found'})
        except Exception as e:
            traceback.print_exc(); self.send(400, {'error': str(e) or type(e).__name__})      # a bare exception (StopIteration) used to show as an empty 'Bad Request'
    def do_POST(self):
        if not self._host_ok():   # stop DNS rebinding before anything else
            return self._refuse('This request did not come from the editor page (Host: %s). Only the editor itself can talk to it.' % (self.headers.get('Host') or 'none'))
        u = urlparse(self.path)
        if u.path.startswith('/api/'):
            # A custom header cannot be set by a plain form POST from another web page (that would
            # need a CORS preflight, which fails), and a foreign Origin is refused even when the
            # header is present.
            if (self.headers.get(self.EDITOR_HEADER) or '') != '1':
                return self._refuse('Missing the %s header: API requests must come from the editor page, not another web page.' % self.EDITOR_HEADER)
            if not self._origin_ok():
                return self._refuse('This request came from another web page (Origin: %s).' % self.headers.get('Origin'))
        try:
            b = self.body()
            if u.path == '/api/browse': return self.send(200, {'path': model.browse_folder()})      # waits for the person; do not hold the lock
            if u.path == '/api/update/prepare':             # one-click update, step 1: download + verify + unpack (slow, so outside the lock)
                STATE['upd'] = None
                STATE['upd'] = selfupdate.prepare(update_check.check())      # the release is looked up here, never taken from the request
                return self.send(200, {'ok': True, 'version': STATE['upd']['version']})
            with LOCK:
                if u.path == '/api/setpaths':
                    if STATE['m'] and STATE['m'].edited: return self.send(409, {'error': 'There are unsaved edits. Save or discard them first.'})
                    info = model.set_saves_folder(b.get('path', '')); STATE['m'] = None
                    return self.send(200, {**info, 'slots_list': model.list_slots(), 'meta': meta()})
                if u.path == '/api/load':
                    if STATE['m'] and STATE['m'].edited and not b.get('force'):
                        return self.send(409, {'error': 'There are unsaved edits. Save or discard them first.', 'code': 'unsaved_edits',
                                               'edited': len(STATE['m'].edited)})
                    slot = b.get('slot')
                    if not slot:
                        return self.send(400, {'error': 'No roster slot selected. Please choose a roster from the dropdown.'})
                    STATE['m'] = model.Model(slot); return self.send(200, status())
                if u.path == '/api/copy':
                    m = STATE['m']
                    if m and b['target'] == m.slot and m.edited: return self.send(409, {'error': 'The target is the roster you have open with unsaved edits. Save or discard them first.'})
                    ms = model.main_slot()
                    if b['target'] == ms and not b.get('confirm_main'):
                        return self.send(409, {'error': 'That is your main roster. It will be overwritten - confirm again to continue.'})
                    res = model.copy_roster(b['source'], b['target'])
                    if m and b['target'] == m.slot: STATE['m'] = model.Model(m.slot)
                    return self.send(200, {**res, **status()})
                if u.path == '/api/realcreate':
                    r = jop(need(), 'create', lambda: ops.create_missing(need(), b.get('api_ids', [])), label='create missing players')
                    return self.send(200, {**r, **status()})
                if u.path == '/api/patch/preview':
                    # what applying the patch would do; no writes, so no journal entry
                    return self.send(200, ops.preview_patch(need(), b.get('patch')))
                if u.path == '/api/patch/apply':
                    # apply_patch opens its own journal entry per record; do not wrap it in jop
                    r = ops.apply_patch(need(), b['patch'])
                    return self.send(200, {**r, **status()})
                if u.path == '/api/dfoapply':
                    r = jop(need(), 'lines', lambda: ops.dfo_apply(need(), b.get('teams', [])), label='Daily Faceoff lines')
                    return self.send(200, {**r, **status()})
                if u.path == '/api/ahlsync/apply':
                    # one journal entry for the whole sync batch (issue #19);
                    # a batch that wrote nothing leaves no entry behind
                    r = jop(need(), 'sync', lambda: ops.ahl_apply(need()), label='AHL roster sync')
                    return self.send(200, {**r, **status()})
                if u.path == '/api/ahlsync/fetch':
                    import fetch_ahl
                    res = fetch_ahl.fetch_ahl_rosters()
                    return self.send(200, {
                        'ok': True,
                        'teams': res['teams'],
                        'players': res['players'],
                        'message': f"Downloaded {res['players']} players across {res['teams']} AHL teams into data/ahl_rosters.txt.",
                    })
                if u.path == '/api/offseason/apply':
                    # Offseason wizard apply (issue #28, plan item 28): the
                    # whole step is ONE journal entry (jop), so one Undo takes
                    # exactly one step back. Steps that create players (draft)
                    # are structural and clear with Discard instead.
                    step = b.get('step')
                    if step not in ops.OFFSEASON_STEPS:
                        return self.send(400, {'error': 'unknown offseason step %r; use one of: %s' % (step, ', '.join(ops.OFFSEASON_STEPS))})
                    def _num(key, default):
                        raw = b.get(key)
                        if raw is None:
                            return default
                        if type(raw) is int:
                            return raw
                        try:
                            return int(str(raw))
                        except ValueError:
                            raise ValueError('%s must be a whole number, got %r' % (key, raw))
                    if step == 'age':
                        r = jop(need(), 'offseason', lambda: ops.offseason_age_apply(need(), _num('n', 1)))
                    elif step == 'retire':
                        r = jop(need(), 'offseason', lambda: ops.offseason_retire_apply(need(), _num('age', 42)))
                    elif step == 'draft':
                        r = jop(need(), 'offseason', lambda: ops.offseason_draft_apply(need()))
                    elif step == 'assign':
                        r = jop(need(), 'offseason', lambda: ops.offseason_assign_apply(need()))
                    elif step == 'unsigned':
                        r = jop(need(), 'offseason', lambda: ops.offseason_unsigned_apply(need()))
                    else:
                        r = jop(need(), 'offseason', lambda: ops.offseason_fill_apply(need()))
                    return self.send(200, {**r, **status()})
                if u.path == '/api/sync/apply':
                    # issue #20: apply exactly the selected changes (ids from
                    # /api/sync/preview) as ONE journal entry (kind 'sync');
                    # a batch that wrote nothing leaves no entry behind
                    src_key = b.get('source')
                    if not isinstance(src_key, str) or not src_key:
                        return self.send(400, {'error': 'missing source key (which source to sync)'})
                    sel = b.get('selected', [])
                    if not isinstance(sel, list) or not all(isinstance(x, str) for x in sel):
                        return self.send(400, {'error': 'selected must be a list of the change ids from the preview'})
                    r = jop(need(), 'sync', lambda: ops.sync_apply(need(), src_key, sel),
                            label='Sync: %s' % src_key)
                    return self.send(200, {**r, **status()})
                if u.path == '/api/links/link':
                    # issue #20: remember that a source-side name is this game
                    # player (name or player number). Local-only: data/links.json
                    # is denylisted from git and the data hygiene check.
                    from sources import links
                    if not b.get('source') or not b.get('name'):
                        return self.send(400, {'error': 'need the source key and the source-side name'})
                    if not b.get('link'):
                        return self.send(400, {'error': 'need the game player to link (a name or a player number)'})
                    links.link_player(b['source'], b['name'], b['link'])
                    return self.send(200, {'linked': True, 'links': links.links_for(b['source'])})
                if u.path == '/api/links/unlink':
                    from sources import links
                    if not b.get('source') or not b.get('name'):
                        return self.send(400, {'error': 'need the source key and the source-side name'})
                    ok = links.unlink_player(b['source'], b['name'])
                    return self.send(200, {'unlinked': ok, 'links': links.links_for(b['source'])})
                if u.path == '/api/realmoves':
                    r = jop(need(), 'move', lambda: ops.apply_moves(need(), b.get('ids', [])), label='move players',
                            players=[int(i) for i in b.get('ids', [])])
                    return self.send(200, {**r, **status()})
                if u.path == '/api/realrelease':
                    # issue #122: release the ticked "on no real NHL list" players to the free agents (one journal entry, one Undo)
                    r = jop(need(), 'move', lambda: ops.apply_releases(need(), b.get('ids', []), bool(b.get('retire'))), label='release players',
                            players=[int(i) for i in b.get('ids', [])])
                    return self.send(200, {**r, **status()})
                if u.path == '/api/bulk':
                    # Bulk edit (issue #24): validate op/ids/params before touching anything,
                    # then run the whole batch as ONE journal entry (jop) so one Undo
                    # undoes the whole batch.
                    op = b.get('op'); ids = b.get('ids'); p = b.get('params') or {}
                    if op not in ops.BULK_OPS:
                        return self.send(400, {'error': "unknown bulk op %r; use one of: %s" % (op, ', '.join(ops.BULK_OPS))})
                    if not isinstance(ids, list) or not ids or not all(type(x) is int for x in ids):
                        return self.send(400, {'error': 'pick at least one player first (ids must be player numbers)'})
                    m = need()
                    n = m.d.P.n
                    bad = [i for i in ids if not 0 <= i < n]
                    if bad:
                        return self.send(400, {'error': 'player %d is not in this roster' % bad[0]})
                    if op in ('attr_set', 'attr_add'):
                        if not isinstance(p.get('attr'), str) or p['attr'] not in ops.BULK_ATTRS:
                            return self.send(400, {'error': 'pick an attribute to change (one of the card attributes)'})
                        if type(p.get('value')) is not int:
                            return self.send(400, {'error': 'value must be a whole number'})
                        if op == 'attr_set' and not 1 <= p['value'] <= 99:
                            return self.send(400, {'error': 'for "set attribute" the value must be 1-99'})
                        if op == 'attr_add' and p['value'] == 0:
                            return self.send(400, {'error': 'a change of 0 does nothing; use a positive or negative number'})
                    elif op == 'xf_set':
                        if type(p.get('xf')) is not int or p['xf'] < 0:
                            return self.send(400, {'error': 'pick an X-Factor to set (or "none")'})
                    elif op == 'hand' and p.get('hand') not in ('R', 'L'):
                        return self.send(400, {'error': "handedness must be 'R' or 'L'"})
                    elif op == 'move_team':
                        if not isinstance(p.get('team'), str) or p['team'] not in model.sync.TRI_TEAM0:
                            return self.send(400, {'error': 'pick one of the 32 NHL teams to move them to'})
                    kind = 'move' if op == 'move_team' else ('portrait' if op == 'portrait_reset' else 'edit')
                    if op == 'move_team':
                        p = {**p, 'team': model.sync.TRI_TEAM0[p['team']] + 1}   # the op works on dXSB team numbers
                    r = jop(m, kind, lambda: ops.bulk_edit(m, op, ids, p), players=list(ids))
                    return self.send(200, {**r, **status()})
                if u.path == '/api/trade':
                    # no two players on a team share a number, so a newcomer whose number is taken gets a free one
                    msg = jop(need(), 'trade', lambda: ops.numbers.with_note(need(), lambda: ops.trade(need(), int(b['a']), int(b['b']))),
                              players=[int(b['a']), int(b['b'])])
                    return self.send(200, {'message': msg, **status()})
                if u.path == '/api/replace':
                    msg = jop(need(), 'replace', lambda: ops.numbers.with_note(need(), lambda: ops.replace(need(), int(b['out']), int(b['in']))),
                              players=[int(b['out']), int(b['in'])])
                    return self.send(200, {'message': msg, **status()})
                if u.path == '/api/create':
                    pid, msg = jop(need(), 'create', lambda: ops.create(need(), b))
                    return self.send(200, {'message': msg, 'id': pid, **status()})
                if u.path == '/api/lines/repair':
                    # issue #11, plan item 11: repair one team's lines with
                    # the #10 ovr/position auto-fill. Without apply the call
                    # is a preview (no journal entry); with apply the whole
                    # re-deal is ONE journal entry (issue #23). The preview's
                    # can_apply guards the apply: a team with nothing the
                    # re-deal fixes, or too few players with rows, 400s.
                    team = b.get('team')
                    pv = ops.lines_repair_preview(need(), team)
                    if not b.get('apply'):
                        return self.send(200, {**pv, **status()})
                    after = pv['after']
                    if pv.get('apply_error'):
                        return self.send(400, {'error': pv['apply_error']})
                    if not pv['fixes']:
                        return self.send(400, {'error': 'no repairable issue on %s - the check found nothing the lines re-deal fixes' % pv['name']})
                    r = jop(need(), 'lines', lambda: ops.lines_repair(need(), team),
                            label='repair lines %s' % pv['team'],
                            players=[int(x) for x in after['F'] + after['D'] + after['G']])
                    return self.send(200, {**r, **status()})
                if u.path == '/api/lines/spots':
                    # Repair line spots: a team whose spot columns are mixed up. Without apply a preview
                    # (no journal entry); with apply one journal entry, refused with the reason when it can't be done.
                    team = b.get('team')
                    pv = ops.spots_repair_preview(need(), team)
                    if not b.get('apply'):
                        return self.send(200, {**pv, **status()})
                    if not pv['can_apply']:
                        return self.send(400, {'error': "Can't repair the line spots of %s: %s" % (pv['name'] or team, pv['reason'])})
                    r = jop(need(), 'lines', lambda: ops.spots_repair(need(), team), label='repair line spots %s' % (pv['name'] or team))
                    return self.send(200, {**r, **status()})
                if u.path == '/api/lines/repair-all':
                    league = b.get('league') or 'nhl'
                    r = jop(need(), 'lines', lambda: ops.lines_repair_all(need(), league),
                            label='repair all lines (%s)' % league)
                    return self.send(200, {**r, **status()})
                if u.path.startswith('/api/lines/'):
                    tri = u.path.rsplit('/', 1)[1]
                    msg = jop(need(), 'lines', lambda: ops.set_lines(need(), tri, b['F'], b['D'], b['G'], b.get('special')),
                              label='lines %s' % tri, players=[int(x) for x in b['F'] + b['D'] + b['G']])
                    return self.send(200, {'message': msg, **status()})
                if u.path.startswith('/api/portrait/'):
                    pid = int(u.path.rsplit('/', 1)[1]); m = need()
                    msg = jop(m, 'portrait', lambda: ops.portrait_remove(m, pid) if b.get('remove') else ops.portrait_set(m, pid, b['dds'], b.get('png')),
                              players=[pid])
                    return self.send(200, {'message': msg, **ops.portrait_info(m, pid)})
                if u.path == '/api/portraits':
                    # portrait library (issue #27): id is a player's row index, or a raw
                    # game id when orphan is true; match takes no id
                    m = need(); op = b.get('op'); orphan = bool(b.get('orphan'))
                    if op == 'match':
                        names = b.get('names')
                        if not isinstance(names, list): return self.send(400, {'error': 'missing names list'})
                        return self.send(200, {'matches': ops.portrait_match(m, names)})
                    who = b.get('id')
                    if who is None: return self.send(400, {'error': 'missing player id'})
                    if op == 'set':
                        if 'dds' not in b: return self.send(400, {'error': 'missing dds payload'})
                        i, w = ops._lib_resolve(m, who, orphan)
                        msg = ops.portrait_set(m, i, b['dds'], b.get('png')) if not orphan else ops.portrait_set_file(m, w, b['dds'], b.get('png'))
                    elif op == 'remove':
                        msg = ops.portrait_lib_remove(m, who, orphan)
                    elif op == 'relink':
                        if b.get('to') is None: return self.send(400, {'error': 'missing target player'})
                        msg = ops.portrait_relink(m, who, b['to'], orphan)
                    elif op == 'placeholder':
                        i, w = ops._lib_resolve(m, who, orphan)
                        msg = ops.portrait_placeholder(m, i)
                    else:
                        return self.send(400, {'error': f"unknown operation {op!r}; use set, remove, relink, placeholder or match"})
                    return self.send(200, {'message': msg, **ops.portrait_library(m)})
                if u.path == '/api/release':
                    msg = jop(need(), 'release', lambda: ops.release(need(), int(b['id'])), players=[int(b['id'])])
                    return self.send(200, {'message': msg, **status()})
                if u.path == '/api/retire':
                    # issue #122: release a player and set his overall to the lowest (one journal entry, one Undo)
                    msg = jop(need(), 'release', lambda: ops.retire(need(), int(b['id'])), label='retire player', players=[int(b['id'])])
                    return self.send(200, {'message': msg, **status()})
                if u.path == '/api/move/preview':
                    # what a move would do; no writes, so no journal entry
                    tn = _move_target(b.get('target'))
                    return self.send(200, {**ops.move_preview(need(), int(b['id']), tn), **status()})
                if u.path == '/api/move':
                    # one journal entry for the whole move (issue #13); the
                    # players list is auto-mapped - both the mover's and the
                    # displaced player's records change
                    tn = _move_target(b.get('target'))
                    msg = jop(need(), 'move', lambda: ops.numbers.with_note(need(), lambda: ops.move_to(need(), int(b['id']), tn)))
                    return self.send(200, {'message': msg, **status()})

                if u.path == '/api/autofix':
                    r = jop(need(), 'fix', lambda: ops.autofix(need(), b.get('team') or None), label='fix lines')
                    return self.send(200, {**r, **status()})
                if u.path == '/api/park':
                    r = jop(need(), 'move', lambda: ops.park(need(), bool(b.get('apply'))), label='send to farm team')
                    return self.send(200, {**r, **status()})
                if u.path == '/api/import':
                    r = jop(need(), 'import', lambda: ops.import_csv(need(), b['csv'], bool(b.get('apply'))), label='CSV import')
                    return self.send(200, {**r, **status()})
                if u.path == '/api/discard':
                    m = need(); STATE['m'] = model.Model(m.slot); return self.send(200, status())
                if u.path == '/api/save':
                    ms = model.main_slot()
                    if b['target'] == ms and not b.get('confirm_main'):
                        return self.send(409, {'error': 'That is your main roster. It will be overwritten - confirm again to continue.'})
                    res = need().save(b['target']); return self.send(200, {**res, **status()})
                if u.path == '/api/update/apply':               # step 2: hand over to the helper, which swaps the files and restarts the editor
                    if STATE['m'] and STATE['m'].edited: return self.send(409, {'error': 'There are unsaved edits. Save or discard them first, then update.'})
                    if not STATE['upd']: return self.send(409, {'error': 'There is no prepared update. Press Update now again.'})
                    selfupdate.apply(STATE['upd']['new_root'], pid=os.getpid())
                    self.send(200, {'ok': True, 'version': STATE['upd']['version']})
                    threading.Timer(1.0, lambda: os._exit(0)).start()       # the helper waits for this process to end
                    return
                if u.path == '/api/update-notice':
                    return self.send(200, {'update_notice': model.set_update_notice(b.get('on'))})
                if u.path == '/api/backup-keep':
                    n = model.set_backup_keep(b['n']); return self.send(200, {'backup_keep': n})
                if u.path == '/api/backups/trash':
                    paths = model.trash_backups(b.get('names') or [])
                    return self.send(200, {'trashed': [os.path.basename(p) for p in paths]})
                # issue #23: the journal stack moves, it is not itself journaled
                if u.path == '/api/journal/undo':
                    e = need().journal.undo()
                    return self.send(200, {**status(), 'undone': e['label'] or e['kind']})
                if u.path == '/api/journal/redo':
                    e = need().journal.redo()
                    return self.send(200, {**status(), 'redone': e['label'] or e['kind']})
                if u.path == '/api/journal/revert':
                    e = need().journal.revert(int(b['id']))
                    return self.send(200, {**status(), 'reverted': e['label'] or e['kind']})
                if u.path == '/api/journal/undoall':
                    es = need().journal.undo_all()
                    return self.send(200, {**status(), 'undone': len(es)})
                if u.path.startswith('/api/ovrpreview/'):
                    return self.send(200, need().preview_ovr(int(u.path.rsplit('/', 1)[1]), b.get('attrs') or {}, b.get('ovr')))
                # Side-by-side comparison (issue #25). ValueErrors from the
                # validators are mapped to human-readable 400s by the handler.
                if u.path == '/api/compare/players':
                    return self.send(200, compare.compare_players(need(), b.get('ids')))
                # issue 14, My ratings: Remember / Forget write only data/my_ratings.json (not the roster);
                # Apply writes cards on the open roster as one undoable journal entry
                if u.path == '/api/myratings/remember':
                    m = need(); e = ops.myratings.remember(m, int(b['id']))
                    return self.send(200, {'entry': e, 'player': m.detail(int(b['id']))})
                if u.path == '/api/myratings/forget':
                    m = need()
                    gone = ops.myratings.forget(m, int(b['id'])) if b.get('id') is not None else ops.myratings.forget(k=b.get('key'))
                    return self.send(200, {'removed': gone, 'player': m.detail(int(b['id'])) if b.get('id') is not None else None})
                if u.path == '/api/myratings/apply':
                    m = need()
                    r = jop(m, 'edit', lambda: ops.myratings.apply(m, b.get('keys') or []), label='cards from my ratings list',
                            label_fn=lambda r: 'cards from my ratings list: %d player(s)' % r['applied'])
                    return self.send(200, {**r, **status()})
                if u.path == '/api/compare/teams':
                    return self.send(200, compare.compare_teams(need(), b.get('league'), b.get('teams')))
                if u.path.startswith('/api/player/'):
                    pid = int(u.path.rsplit('/', 1)[1]); m = need()
                    if b.get('revert'):
                        m.revert(pid); ch = []      # the per-player revert records its own journal entry (issue #23)
                    else:
                        ch = jop(m, 'edit', lambda: m.edit(pid, b), label='edit', players=[pid],
                                 label_fn=lambda c: '; '.join(c) if c else 'edit')
                    det = m.detail(pid)      # det['ovr_check'].warning = non-blocking "overall far from attributes" notice (tool/ovr_calc.py)
                    return self.send(200, {'changes': ch, 'player': det, 'warning': det['ovr_check']['warning'], **status()})
            self.send(404, {'error': 'not found'})
        except Exception as e:
            traceback.print_exc(); self.send(400, {'error': str(e) or type(e).__name__, 'code': getattr(e, 'code', '')})      # code: lets the page tell "no rosters yet" from "wrong folder"

class Srv(ThreadingHTTPServer):
    # on Windows SO_REUSEADDR lets a 2nd copy bind the same port, so an OLD server keeps answering. On Linux it only lets a restart
    # bind while the old connections sit in TIME_WAIT (about a minute); without it "restart the editor" fails with "port in use".
    allow_reuse_address = os.name != 'nt'

def _exit_with_parent():
    """--exit-with-parent (the Mac app): the app holds our stdin open, so end of file means it has quit or crashed.
    Taking LOCK first lets a request that is writing a save finish."""
    try:
        while sys.stdin.buffer.read(4096): pass
    except (OSError, ValueError): pass
    LOCK.acquire(timeout=60)
    os._exit(0)

def main():
    try: srv = Srv(('127.0.0.1', PORT), H)
    except OSError:
        print('\nPort %d is already in use: an OLD copy of the editor is still running. Close its window (or run  %s ) and start again.' % (PORT, 'taskkill /F /IM python.exe' if os.name == 'nt' else 'pkill -f tool/gui/server.py')); return
    url = f'http://127.0.0.1:{PORT}/'
    print('NHL 24 Roster Editor running at', url, '- press Ctrl+C to stop')
    if '--no-browser' not in sys.argv: threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    if '--exit-with-parent' in sys.argv: threading.Thread(target=_exit_with_parent, daemon=True).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: pass

if __name__ == '__main__': main()

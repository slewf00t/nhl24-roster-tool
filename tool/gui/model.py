"""Editing model for the roster GUI: loads a save slot, exposes players as plain dicts, stages edits in memory, saves safely."""
import os, sys, shutil, time
HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, '..'))
sys.path.insert(0, TOOL)
import nhlsave, sync, eaattr, newplayers, ovr_calc
from rostermod import DB, is_roster_row, team_names
import journal
import verify_crc
import leagueteams  # non-NHL team listings (issue #8), same directory
from leagues import NHL_ROSTER_RULES, health_issues, league_of  # the registry (issue #7); rules + health messages (issue #12)

ROOT = os.path.abspath(os.path.join(TOOL, '..'))          # ...\NHL 24\RosterTool
GAME = os.path.abspath(os.path.join(ROOT, '..'))          # first guess: RosterTool sits inside the game folder
CONFIG = os.path.join(ROOT, 'config.json')                # remembers the folder picked in the editor: {"saves": "...", "writable": [..] (optional)}
TITLE_ID = 'CUSA37933'
LEGACY_WRITABLE = ['RosterCustom4', 'RosterCustom5', 'RosterCustom6']      # the original setup: game "Custom Roster 5/6/7"
LEGACY_PROTECTED = {'RosterCustom3': 'base roster saved by the game', 'RosterCustom7': 'your trades + lines roster',
                    'RosterCustom8': 'original roster', 'RosterCustom9': 'old test'}
# Team health: the team's line spots are not each held once, so no lineup can be read or set (Repair line spots).
SPOTS_MIXED = "Line spots are mixed up in the roster, so the lines can't be set"
MAIN_SLOT = 'RosterCustom4'        # the user's main roster; overwriting it always asks twice (issue #30)
SAVES = ''; BACKUPS = ''; PORT_DIR = ''; WRITABLE = []; PROTECTED = {}
BACKUP_KEEP = 10; DEFAULT_BACKUP_KEEP = 10    # backups per source slot kept before they count as "old" (issue #30)
PATH_INFO = {'ok': False, 'source': 'none'}

import glob, json, subprocess

_IS_WINDOWS = os.name == 'nt'
_IS_MAC = sys.platform == 'darwin'

def _has_slots(p):
    try: return os.path.isdir(p) and any(n.startswith('RosterCustom') and os.path.isfile(os.path.join(p, n, 'DATA')) for n in os.listdir(p))
    except OSError: return False

class NoRostersError(ValueError):
    """The folder is the game's save folder, but it holds no Custom Roster yet (the game creates one only when a roster is saved in it)."""
    code = 'no_rosters'

# PS4Recomp (the native Mac port, 24mac) keeps saves in <data>/saves/<game title> [CUSA37933]/user_<id>/RosterCustomN; this is the title part as a glob.
_RECOMP_TITLE = '*[[]' + TITLE_ID + ']'

def _is_recomp_dir(p):
    """True for PS4Recomp's per-user save folder: .../saves/<game title> [CUSA37933]/user_<id>."""
    p = os.path.normpath(p); title = os.path.dirname(p)
    return (os.path.basename(p).startswith('user_') and os.path.basename(title).endswith('[' + TITLE_ID + ']')
            and os.path.basename(os.path.dirname(title)) == 'saves')

def _save_dir_candidates(path):
    """Folders under what the user picked that could be the game's save folder (the game folder, 'user', 'savedata' or the CUSAxxxxx folder itself)."""
    if not path: return
    path = os.path.expanduser(str(path).strip().strip('"').strip("'"))
    if not os.path.isdir(path): return
    esc = glob.escape(path)
    for pat in (os.path.join('user', 'home', '*', 'savedata', '*'), os.path.join('home', '*', 'savedata', '*'),
                os.path.join('*', 'user', 'home', '*', 'savedata', '*'), os.path.join('*', 'savedata', '*'), os.path.join('savedata', '*'),
                os.path.join('data', 'saves', _RECOMP_TITLE, 'user_*'), os.path.join('saves', _RECOMP_TITLE, 'user_*'), os.path.join(_RECOMP_TITLE, 'user_*'),
                os.path.join('*', 'data', 'saves', _RECOMP_TITLE, 'user_*'), 'user_*', '', '*'):
        c = [path] if not pat else glob.glob(os.path.join(esc, pat))
        for x in sorted(c, key=lambda y: (os.path.basename(y) != TITLE_ID, y)):
            if 'RosterBackups' in x.replace('\\', '/').split('/'): continue          # our own backups are not the game's saves
            yield x

def find_saves(path):
    """Given a folder the user picked (the game folder, 'user', 'savedata', or the CUSAxxxxx folder itself), return the folder
    that holds the RosterCustomN slots, or None."""
    for x in _save_dir_candidates(path):
        if _has_slots(x): return os.path.abspath(x)
    return None

def find_empty_saves(path):
    """The game's own save folder (named after the title id) under what the user picked when it holds no Custom Roster yet, else None.
    Lets the editor say "your game folder is right, you just have no roster saved" instead of "nothing found"."""
    for x in _save_dir_candidates(path):
        if (os.path.basename(os.path.normpath(x)) == TITLE_ID or _is_recomp_dir(x)) and not _has_slots(x): return os.path.abspath(x)
    return None

def _game_of(saves):
    """.../<game>/user/home/<id>/savedata/<title>  ->  <game>;  PS4Recomp's <data>/saves/<title>/user_<id>  ->  <data>;
    anything else -> the folder above RosterTool."""
    if _is_recomp_dir(saves): return os.path.abspath(os.path.join(saves, '..', '..', '..'))
    parts = os.path.normpath(saves).split(os.sep)
    for i in range(len(parts) - 4):
        if parts[i] == 'user' and parts[i + 1] == 'home' and parts[i + 3] == 'savedata' and i > 0:
            return os.sep.join(parts[:i]) or os.sep
    return GAME

def _read_config():
    try: return json.load(open(CONFIG, encoding='utf8'))
    except Exception: return {}

def _common_dirs():
    out = []
    if os.name == 'nt':
        for d in 'DCEFGH':
            out += [d + ':\\Games\\NHL 24', d + ':\\NHL 24', d + ':\\Games\\NHL24']
        out += [os.path.join(os.environ.get('APPDATA', ''), 'shadPS4'), os.path.join(os.path.expanduser('~'), 'Documents', 'NHL 24')]
    else:
        out += [os.path.expanduser('~/NHL 24'), os.path.expanduser('~/Games/NHL 24')]
        # not ~/Library/Application Support/PS4Recomp: 24mac copies the saves out of it on first launch and never reads it again,
        # so finding it by itself could open a stale copy
        if _IS_MAC: out += [os.path.expanduser('~/Library/Application Support/shadPS4')]
    return [x for x in out if x]

def _apply_backup_keep(cfg):
    """The setting of how many generations of backups to keep before a backup counts as "old" (issue #30)."""
    global BACKUP_KEEP
    try: n = int(cfg.get('backup_keep', DEFAULT_BACKUP_KEEP))
    except (TypeError, ValueError): n = DEFAULT_BACKUP_KEEP
    BACKUP_KEEP = n if 1 <= n <= 1000 else DEFAULT_BACKUP_KEEP

def _apply(saves, source):
    global SAVES, BACKUPS, GAME_DIR, PORT_DIR, WRITABLE, PROTECTED, PATH_INFO
    SAVES = saves; GAME_DIR = _game_of(saves)
    BACKUPS = os.path.join(GAME_DIR, 'RosterBackups'); PORT_DIR = os.path.join(GAME_DIR, 'user', 'portrait_override')
    cfg = _read_config(); _apply_backup_keep(cfg)
    names = [n for n in sorted(os.listdir(saves)) if n.startswith('RosterCustom') and os.path.isfile(os.path.join(saves, n, 'DATA'))]
    if isinstance(cfg.get('writable'), list): WRITABLE = [n for n in cfg['writable'] if n in names]; PROTECTED = {}
    elif cfg.get('saves'): WRITABLE = names; PROTECTED = {}              # a folder was picked in the editor: every slot may be written (a backup is made first)
    else: WRITABLE = list(LEGACY_WRITABLE); PROTECTED = dict(LEGACY_PROTECTED)
    PATH_INFO = {'ok': True, 'source': source, 'saves': saves, 'game': GAME_DIR, 'backups': BACKUPS, 'portraits': PORT_DIR, 'writable': [n for n in WRITABLE if n in names],
                 'slots': len(names)}
    return PATH_INFO

def configure(path=None):
    """Find the save folder: the folder given, else the one remembered in config.json, else auto-detect. Never raises."""
    global SAVES, BACKUPS, PORT_DIR, WRITABLE, PROTECTED, PATH_INFO
    cands = [('chosen', path)] if path else ([('remembered', _read_config().get('saves'))] if _read_config().get('saves') else []) + \
            [('auto', GAME)] + [('auto', c) for c in _common_dirs()]
    for src, c in cands:
        s = find_saves(c)
        if s: return _apply(s, src)
    SAVES = BACKUPS = PORT_DIR = ''; WRITABLE = []; PROTECTED = {}
    # a game folder that is found but holds no Custom Roster yet is a different problem from "no game folder at all" (first-run help)
    empty = next((e for e in (find_empty_saves(c) for _, c in cands) if e), None)
    PATH_INFO = {'ok': False, 'source': 'none', 'saves': '', 'game': GAME, 'backups': '', 'portraits': '', 'writable': [], 'slots': 0,
                 'looked': [c for _, c in cands if c], 'problem': 'no_rosters' if empty else 'no_folder', 'empty_saves': empty or ''}
    return PATH_INFO

def set_saves_folder(path):
    s = find_saves(path)
    if not s:
        empty = find_empty_saves(path)
        if empty: raise NoRostersError("That is your game's save folder, but it has no Custom Roster in it yet. The game only creates one when you save "
                                       "a roster to a Custom Roster slot. Do that in NHL 24 first, then come back and press Check again.")
        raise ValueError("I couldn't find any roster saves in that folder. Pick your NHL 24 game folder (the one that contains the 'user' folder), "
                         "or the folder that contains the RosterCustom folders.")
    cfg = _read_config(); cfg['saves'] = s
    tmp = CONFIG + '.tmp'; json.dump(cfg, open(tmp, 'w', encoding='utf8'), indent=1); os.replace(tmp, CONFIG)
    return _apply(s, 'chosen')

# The Windows folder picker. The Python that ships in the release zip is the "embeddable" build, which has no tkinter, so on Windows
# the picker comes from PowerShell (present on every Windows 10/11); tkinter stays as the fallback and for other systems.
_PS_PICKER = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;Add-Type -AssemblyName System.Windows.Forms;"
              "$d=New-Object System.Windows.Forms.FolderBrowserDialog;$d.Description='Select your NHL 24 game folder';$d.ShowNewFolderButton=$false;"
              "$o=New-Object System.Windows.Forms.Form;$o.TopMost=$true;"
              "if($d.ShowDialog($o) -eq [System.Windows.Forms.DialogResult]::OK){[Console]::Out.Write($d.SelectedPath)}")
_TK_PICKER = ("import tkinter as tk\nfrom tkinter import filedialog\nr=tk.Tk();r.withdraw()\n"
              "try: r.attributes('-topmost',True)\nexcept Exception: pass\nprint(filedialog.askdirectory(title='Select your NHL 24 game folder'))")

# macOS: the standard folder dialog through AppleScript. Cancel (error -128) is an empty path, like the other pickers.
_MAC_PICKER = ('tell me to activate\ntry\nreturn POSIX path of (choose folder with prompt "Select your NHL 24 game folder")\n'
               'on error number -128\nreturn ""\nend try')

def _run_picker(cmd):
    """Run a folder-picker process; returns the chosen path ('' when the person cancelled) or None when the picker could not run."""
    kw = {'creationflags': 0x08000000} if _IS_WINDOWS else {}          # CREATE_NO_WINDOW: no console flash behind the dialog
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=600, **kw)
    except Exception:
        return None
    if r.returncode != 0: return None
    out = (r.stdout or b'').decode('utf-8', 'replace').strip().splitlines()
    return out[-1].strip() if out else ''

def browse_folder():
    """Open the operating system's folder dialog (in a separate process so a missing tkinter cannot hurt the server)."""
    pickers = []
    if _IS_WINDOWS: pickers.append(['powershell.exe', '-NoProfile', '-NonInteractive', '-STA', '-ExecutionPolicy', 'Bypass', '-Command', _PS_PICKER])
    if _IS_MAC: pickers.append(['/usr/bin/osascript', '-e', _MAC_PICKER])
    pickers.append([sys.executable, '-c', _TK_PICKER])
    for cmd in pickers:
        p = _run_picker(cmd)
        if p is not None: return p
    raise ValueError('The folder window is not available on this computer. Type or paste the folder path instead.')

configure()
# ---- portrait placeholders
# The patched emulator only follows "which player's card is open" for players that have a <id>.dds file in portrait_override.
# A created player without a file is invisible to it and it keeps showing the previous picture (e.g. Demidov's). An EMPTY file
# named <id>.dds makes it track him and fall back to the grey silhouette (confirmed in game 2026-10-29).
PLACEHOLDER_MIN_ID = 56000          # ids the tool hands out to players it creates (< 57000)

def ensure_portrait_placeholders(db):
    """Create an empty <wBIz>.dds for every created player (wBIz >= 56000) who has no file yet. Returns how many were added."""
    if not PORT_DIR: return 0
    d = db if hasattr(db, 'player_get') else DB(db); n = 0
    try:
        os.makedirs(PORT_DIR, exist_ok=True)
        have = set(os.listdir(PORT_DIR))
        for i in range(d.P.rec_cnt):
            w = d.player_get(i, 'wBIz')
            if w >= PLACEHOLDER_MIN_ID and ('%d.dds' % w) not in have:
                open(os.path.join(PORT_DIR, '%d.dds' % w), 'wb').close(); have.add('%d.dds' % w); n += 1
    except OSError:
        pass
    return n

POS = {1: 'C', 2: 'LW', 3: 'RW', 4: 'LD', 5: 'RD', 6: 'G'}
SKATER_ATTRS = list(eaattr.SKATER)                 # 25 card attributes (names as in eaattr)
GOALIE_ATTRS = list(eaattr.GOALIE)                 # 19 goalie attributes
SKATER_SILVER = list(eaattr.XF_SILVER)             # 5 silver slots
GOALIE_SILVER = list(eaattr.XF_SILVER)             # 5 silver slots; goalie cards show all five, tPzs is the fifth (issue #16)
# Role words (under POTENTIAL on the card), read from in-game cards. Forwards and defencemen use different words.
ROLE_F = {0: 'Unknown', 1: 'Franchise', 2: 'Elite', 3: 'Top 6 F', 4: 'Top 9 F', 5: 'Bottom 6 F', 6: 'AHL Top 6 F', 7: 'AHL Bottom 6 F'}
ROLE_D = {0: 'Unknown', 1: 'Franchise', 2: 'Elite', 3: 'Top 4 D', 4: 'Top 6 D', 5: '7th D', 6: 'AHL Top 2 D'}   # D 2 'Elite' not yet seen in game
ROLE_G = {1: 'Franchise', 2: 'Elite', 3: 'Starter', 4: 'Fringe Starter', 5: 'Backup'}
def role_labels(kind, pos):
    return ROLE_G if kind == 'G' else (ROLE_D if pos in ('LD', 'RD') else ROLE_F)
def xf_catalog():
    sk = {int(k): v for k, v in eaattr.XF_CODES.items()}
    gk = {int(k): v for k, v in eaattr.GK_CODES.items()}
    return {'skater': sk, 'goalie': gk}

def pot_tag(v): return 'HIGH' if v == 1 else ('MED' if 2 <= v <= 4 else 'LOW')
TAG_VALUE = {'HIGH': 1, 'MED': 3, 'LOW': 5}

# The search index re-imports the constants above, so it must be imported only
# after they exist (module import order avoids the cycle). issue #34.
import searchindex  # noqa: E402

def _nicknames():
    try:
        import json
        return json.load(open(os.path.join(ROOT, 'slot_names.json'), encoding='utf8'))
    except Exception: return {}

def slot_label(slot):
    try: base = 'Custom Roster %d' % (int(slot.replace('RosterCustom', '')) + 1)
    except Exception: return slot
    nick = _nicknames().get(slot)
    return f'{nick} ({base})' if nick else base

def list_slots():
    out = []
    if not os.path.isdir(SAVES): return out
    for n in sorted(os.listdir(SAVES)):
        if n.startswith('RosterCustom') and os.path.isfile(os.path.join(SAVES, n, 'DATA')):
            out.append({'slot': n, 'label': slot_label(n), 'writable': n in WRITABLE, 'note': PROTECTED.get(n, '')})
    return out

class Model:
    def __init__(self, slot):
        path = os.path.join(SAVES, slot)
        if not os.path.isfile(os.path.join(path, 'DATA')): raise ValueError('no such slot: ' + slot)
        self.slot = slot; self.r = nhlsave.Roster(path); self.d = DB(self.r.db)
        d = self.d
        self.sk = newplayers.Skaters(type('S', (), {'d': d})())
        self.G = d.tabs['mHuy']; self.gf = {x[0]: x for x in self.G.fields}
        self.gby = {}
        for i in range(self.G.rec_cnt): self.gby.setdefault(d.get(self.G, self.gf, i, 'wBIz'), i)
        self.snap = {}; self.edited = set(); self.log = []
        self.num_snap = {}      # player -> jersey number before his first number edit (per-player Undo, issue 13)
        self.names = [(sync.fixm(d.first(i)), sync.fixm(d.last(i))) for i in range(d.P.n)]
        # Search index (issue #34): built once per loaded save; kept fresh by
        # sidx_touch (edits) and sidx_structural (team moves / new players).
        self.sidx = searchindex.PlayerIndex(self)
        self.sidx_touched = set()
        self.sidx_stale = False
        # Change journal (issue #23): every state-changing op is one entry.
        self.journal = journal.Journal(self.d, self)
        self._loaded_P = d.P.rec_cnt
        self._fp = {}
        self._capture_baseline()

    # ---- lookup
    def rows(self, i):
        w = self.d.player_get(i, 'wBIz')
        if w in self.gby: return 'G', self.gby[w]
        r = self.sk.byw.get(w)
        return ('S', r) if r is not None else (None, None)
    def table(self, kind):
        return (self.G, self.gf) if kind == 'G' else (self.sk.T, self.sk.f)
    def g(self, kind, r, col):
        T, f = self.table(kind); return self.d.get(T, f, r, col)
    def team_tri(self, i):
        t = self.d.player_get(i, 'dXSB')
        return sync.TEAM_NAME.get(t - 1, '') if 1 <= t <= 32 else ''
    def age(self, i): return 2026 - (self.d.player_get(i, 'qFnd') + 1900)
    def club_name(self, t):
        """name of any team (AHL / junior / Euro) by 1-based dXSB; "Team N" when the number has no kOtt
        record. Names come from the buDa field, never the record position (issue 98): position names
        team 320 "Russia" while buDa says Canada."""
        if not hasattr(self, '_tn'):
            self._tn = team_names(self.d)
        return self._tn.get(t, 'Team %d' % t) if t > 0 else ''
    def parent_tri(self, i):
        p = self.d.player_get(i, 'dbBW')
        return sync.TEAM_NAME.get(p - 1, '') if 1 <= p <= 32 else ''

    def summary(self, i):
        kind, r = self.rows(i)
        first, last = self.names[i]
        s = {'id': i, 'first': first, 'last': last, 'team': self.team_tri(i), 'age': self.age(i),
             'pos': POS.get(self.d.player_get(i, 'gkKW'), '?'), 'kind': kind, 'edited': i in self.edited}
        if not s['team']:
            s['parent'] = self.parent_tri(i); s['lvl'] = self.level(i); t_ = self.d.player_get(i, 'dXSB'); s['club'] = self.club_name(t_) if t_ else 'Free agent'
        if kind:
            s['ovr'] = self.g(kind, r, 'hFLF'); s['role'] = self.g(kind, r, 'QoMA'); s['pot'] = pot_tag(self.g(kind, r, 'mBef'))
            s['role_name'] = role_labels(kind, s['pos']).get(s['role'], 'Role %d' % s['role'])
            # same gold/silver shape as detail(); lets the list rows and the
            # team tables draw X-Factor chips (issue #15)
            s['xf'] = {'gold': self.g(kind, r, 'JGFa'),
                       'silver': [self.g(kind, r, c) for c in (GOALIE_SILVER if kind == 'G' else SKATER_SILVER)]}
        return s

    def level(self, i):
        t = self.d.player_get(i, 'dXSB')
        if 1 <= t <= 32: return 'nhl'
        if 37 <= t <= 68: return 'ahl'
        if t >= 69 and self.d.player_get(i, 'dbBW') and self.age(i) <= 29: return 'pros'
        return 'other'

    # ---- search index maintenance (issue #34)
    def _sidx_refresh(self):
        """Apply pending index updates before a search: a full rebuild when a
        structural op (create / trade / replace / release / park) happened,
        otherwise an in-place patch of the touched rows only."""
        if self.sidx_stale:
            self.sidx_stale = False
            self.sidx_touched = set()
            self.sidx.rebuild()
        else:
            for i in self.sidx_touched:
                self.sidx.patch(i)
            self.sidx_touched = set()

    def sidx_touch(self, i):
        """A non-structural change (edit / revert / lines / portrait) affected player i."""
        self.sidx_touched.add(i)

    def sidx_structural(self):
        """The player set or a player's team changed (issue #34): the index must
        be rebuilt wholesale before the next search - an in-place patch cannot
        see new records or a changed team / league / club."""
        self.sidx_stale = True

    def search(self, q='', team='', pos='', nhl_only=True, limit=200, sort='ovr', desc=True,
               lvl=None, league=None, agemin=None, agemax=None, ovmin=None, ovmax=None, hand='', xf=0, fa=False):
        """Same filters, sorting and result shape as the old linear scan, but
        driven by the player index (issue #34): full-DB searches cost a scan +
        sort of precomputed rows instead of a per-player summary rebuild.
        The legacy params keep exactly today's semantics (lvl default 'nhl';
        team = NHL tri or parent tri); a `team` that is not an NHL tri is tried
        as an int team number and matches non-NHL clubs, a value that is
        neither matches nothing, as a nonsense team does today. The new
        filters combine with AND in this order (cheap static ones first):
        league (a registry key, validated in the route) -> fa -> pos -> q ->
        age/ovr (after the kind check, so unrated players are excluded as
        today) -> hand -> xf. An age/ovr bound left as None (the default,
        and what the route sends for empty inputs) means 'any' - the UI
        labels the inputs 'empty = any'. Constraining by default would hide
        players the old search showed (legends and special records whose
        computed age exceeds 99), reviewed in #34 round 1. Returned dicts
        are owned by the index (shared references) - do not mutate them; the
        server only JSON-encodes them."""
        if lvl is None: lvl = 'nhl' if nhl_only else 'all'
        self._sidx_refresh()
        ql = q.strip().lower()
        tnum = None
        if team and team not in sync.TRI_TEAM0:
            try: tnum = int(team)
            except ValueError: tnum = -1   # matches nothing, as a nonsense team today
        out = []
        for s in self.sidx.rows:
            if not s['last'] and not s['first']: continue
            if '_' in s['first'] or '_' in s['last']: continue   # EA sandbox debug names (SDB_CLASS_NAME_n); kept out at query-time, not in rebuild(), so PlayerIndex.rows[i] still == player i (issue #34)
            if lvl != 'all' and s['lvl'] != lvl: continue
            if team:
                if tnum is not None:
                    if s['number'] != tnum: continue
                elif not (s['team'] == team or (s['lvl'] != 'nhl' and s['parent'] == team)): continue
            if league and s['league'] != league: continue
            if fa and s['number'] != 0: continue
            if pos and (s['pos'] != pos and not (pos == 'F' and s['pos'] in ('C', 'LW', 'RW')) and not (pos == 'D' and s['pos'] in ('LD', 'RD'))): continue
            if ql and ql not in s['namekey']: continue
            if not s['kind']: continue
            if agemin is not None and s['age'] < agemin: continue
            if agemax is not None and s['age'] > agemax: continue
            if ovmin is not None and s['ovr'] < ovmin: continue
            if ovmax is not None and s['ovr'] > ovmax: continue
            if hand and s['hand'] != hand: continue
            if xf and not (xf == s['xf_gold'] or xf in (s['xf_silver'] or ())): continue
            out.append(s)
        POSO = {'C': 0, 'LW': 1, 'RW': 2, 'LD': 3, 'RD': 4, 'G': 5}; POTO = {'LOW': 0, 'MED': 1, 'HIGH': 2}   # ascending = low to high
        key = {'name': lambda s: (s['last'].lower(), s['first'].lower()), 'team': lambda s: (s['team'], s['last'].lower()),
               'club': lambda s: (s['club'].lower(), s['last'].lower()),
               'pos': lambda s: (POSO.get(s['pos'], 9), -s.get('ovr', 0)), 'age': lambda s: (s['age'], -s.get('ovr', 0)),
               'role': lambda s: ((8 - s['role'] if s.get('role') else -1), s.get('ovr', 0)), 'pot': lambda s: (POTO.get(s.get('pot'), -1), s.get('ovr', 0)),
               'ovr': lambda s: (s.get('ovr', 0), s['last'].lower())}.get(sort) or (lambda s: (s.get('ovr', 0), s['last'].lower()))
        out.sort(key=key, reverse=bool(desc))
        return out[:limit], len(out)

    # ---- team view (read-only)
    def _roster_index(self):
        """-> (blocks {team0: [eGlu rows]}, occ {row: [player]}, norow {team0: [players on the team without an NHL roster row]}, on-flag column, slot columns)"""
        d = self.d; E = d.E
        bits = [f[0] for f in E.fields if f[3] == 1]; on = bits[66]
        blocks = {t: [] for t in range(32)}
        for r in range(E.n):
            t = d.get(E, d.ef, r, 'dXSB')
            if t < 32 and is_roster_row(d, r): blocks[t].append(r)
        occ = {}; norow = {t: [] for t in range(32)}
        for i in range(d.P.n):
            t = d.player_get(i, 'dXSB')
            if not 1 <= t <= 32: continue
            rs = [r for r in d.roster_row(i) if is_roster_row(d, r)]
            if not rs: norow[t - 1].append(i)
            for r in rs: occ.setdefault(r, []).append(i)
        return blocks, occ, norow, on, [b for b in bits if b != on]

    def _team_state(self, t, idx, rules=None):
        """One team's players + health under `rules` (issue #12): (players, dsk, dg, issues, norow).

        rules=None keeps the pre-issue-12 behaviour: the NHL rules with the
        legacy wording byte for byte (this index is NHL-only); any other
        RosterRules set from tool/leagues.py is applied instead and names its
        league in the messages.
        """
        blocks, occ, norow, on, slots = idx; d = self.d; E = d.E
        players = []; empty = 0
        # a row no NHL player holds may still be bound to a player who left the team (Anaheim's first row still
        # belongs to Gudas after he was traded): that row is not free, so it is not counted as an empty roster row
        loose = [r for r in blocks[t] if not occ.get(r)]
        owner = {}
        if loose and hasattr(d, 'L'):
            import lineup
            owner = lineup._row_players(self, loose)
        for r in blocks[t]:
            ps = occ.get(r) or []
            if not ps:
                if owner.get(r) is None: empty += 1
                continue
            for p in ps:
                s = self.summary(p)
                s['row'] = r; s['dressed'] = bool(d.get(E, d.ef, r, on))
                s['slots'] = sum(d.get(E, d.ef, r, b) for b in slots)
                s['group'] = 'G' if s['pos'] == 'G' else ('D' if s['pos'] in ('LD', 'RD') else 'F')
                players.append(s)
        dsk = sum(1 for s in players if s['dressed'] and s['group'] != 'G'); dg = sum(1 for s in players if s['dressed'] and s['group'] == 'G')
        nr = [self.summary(i) for i in norow[t]]
        if rules is None:
            rules = NHL_ROSTER_RULES
        issues = health_issues(rules, dsk, dg, empty, [x['first'] + ' ' + x['last'] for x in nr], len(players))
        if self._spots_mixed(blocks[t]):
            issues = [SPOTS_MIXED] + issues
        return players, dsk, dg, issues, nr

    def _spots_mixed(self, rows):
        """True when the team's line spot columns are not each held by exactly one of its roster rows (the rule of
        lineup.bad_columns; hidden columns may be held by nobody). Its lines can't be read or set then."""
        import lineup, slotmap
        d = self.d; E = d.E; hidden = set(slotmap.OTHER_TAGS)
        for b in lineup.ALL_TAGS:
            if b not in d.ef: continue
            n = sum(d.get(E, d.ef, r, b) for r in rows)
            if n != 1 and not (b in hidden and n == 0):
                return True
        return False

    def teams(self, league='nhl', rules=None):
        """Teams of a league as plain dicts (read-only), health-checked against
        the league's roster rules (issue #12). 'nhl' (the default) runs the
        classic path below; rules=None keeps the pre-issue-12 behaviour (NHL
        rules, legacy wording byte for byte) and any RosterRules passed in is
        applied instead. Any other registry key returns the info-only listing
        from leagueteams (one entry per team number, shells included,
        issue #8), which applies `rules` or - when rules is None - that
        league's own rules from the tool/leagues.py registry; leagues without
        rules keep issues == [] (no false problems, no invented limits)."""
        if league != 'nhl':
            return leagueteams.league_teams(self, league, rules)
        idx = self._roster_index(); out = []
        for t in range(32):
            players, dsk, dg, issues, nr = self._team_state(t, idx, rules)
            out.append({'team': sync.TEAM_NAME[t], 'index': t, 'roster': len(players), 'dressed_skaters': dsk, 'dressed_goalies': dg,
                        'ok': not issues, 'issues': issues})
        return out

    def team(self, tri):
        t = sync.TRI_TEAM0[tri]; idx = self._roster_index()
        players, dsk, dg, issues, nr = self._team_state(t, idx)
        order = {'F': 0, 'D': 1, 'G': 2}
        players.sort(key=lambda s: (order[s['group']], not s['dressed'], -s.get('ovr', 0)))
        return {'team': tri, 'players': players, 'not_dressable': nr, 'dressed_skaters': dsk, 'dressed_goalies': dg, 'issues': issues,
                'lines_readable': SPOTS_MIXED not in issues}   # False: Fix lines / Set lines are refused

    def team_by_number(self, n):
        """Roster payload by team number (issue #9, plan item 09): the team() keys
        plus number, name (club_name), league, league_name and info_only.
        NHL numbers (1-32) delegate to team(tri) - the tri comes from
        sync.TEAM_NAME, the inverse of sync.TRI_TEAM0 - so the NHL page and
        its health checks are exactly as before (info_only = False). Any other
        league number gets the info-only payload from
        leagueteams.roster_for(self, n). Raises ValueError for a number in no
        league (the registry 'unknown' bucket) so the route can 400 it."""
        lg = league_of(n)
        if lg is None or lg.key == 'unknown':
            raise ValueError('team number %d belongs to no league (the registry "unknown" bucket); '
                             'known league keys: %s' % (n, ', '.join(leagueteams.KNOWN_KEYS)))
        if lg.key == 'nhl':
            out = self.team(sync.TEAM_NAME[n - 1])
            out['info_only'] = False
        else:
            out = leagueteams.roster_for(self, n)
        out.update({'number': n, 'name': self.club_name(n), 'league': lg.key, 'league_name': lg.name})
        return out

    def detail(self, i):
        kind, r = self.rows(i)
        if not kind: raise ValueError('player has no rating row')
        d = self.d; s = self.summary(i)
        s.update(searchindex.detail_fields(self, i))   # number / league / league_name / hand, read live from the DB
        cols = eaattr.GOALIE if kind == 'G' else eaattr.SKATER
        s['attrs'] = {k: self.g(kind, r, c) for k, c in cols.items()}
        gold = self.g(kind, r, 'JGFa')
        sil = [self.g(kind, r, c) for c in (GOALIE_SILVER if kind == 'G' else SKATER_SILVER)]
        s['xf'] = {'gold': gold, 'silver': [c for c in sil if c]}
        s['xf_slots'] = {'silver': len(GOALIE_SILVER if kind == 'G' else SKATER_SILVER)}
        s['pot_raw'] = self.g(kind, r, 'mBef')
        s['ovr_check'] = self.ovr_check(i, s['ovr'], s['attrs'])
        s['role_labels'] = role_labels(kind, s['pos'])
        from ops import numbers
        s['bio'] = {'number': d.player_get(i, 'sVRt'), 'birth_year': d.player_get(i, 'qFnd') + 1900,
                    'draft_year': d.player_get(i, 'YKzW') + 1900, 'draft_round': d.player_get(i, 'ccjU'), 'draft_pick': d.player_get(i, 'tTfW'),
                    'free_numbers': numbers.free_numbers(self, i)}     # numbers no teammate wears (the Number picker, issue 13)
        from ops import myratings
        s['my_rating'] = myratings.status(self, i, card=s)     # in the user's ratings list? (issue 14)
        return s

    # ---- journal (issue #23): state the journal must keep in sync when entries are applied
    def _capture_baseline(self):
        """Bytes of the rows that define each player's state at load time: P row, rating row
        (skater / goalie) and every roster row. A player counts as edited while any of these
        differs (line edits move only roster-row bits, moves move P-row team fields)."""
        d = self.d; self._fp = {}
        def rb(T, r): return bytes(d.db[T.rec0 + r * T.rs:T.rec0 + (r + 1) * T.rs])
        for i in range(d.P.rec_cnt): self._fp[('ubPc', i)] = rb(d.P, i)
        for i in range(d.P.rec_cnt):
            kind, r = self.rows(i)
            if kind:
                T, _ = self.table(kind); self._fp[(T.tag, r)] = rb(T, r)
        for r in range(d.E.rec_cnt): self._fp[(d.E.tag, r)] = rb(d.E, r)

    def _pname(self, p):
        try:
            first, last = self.names[p]
        except IndexError:
            d = self.d; first, last = d.first(p), d.last(p)
        return (first + ' ' + last).strip() or ('player %d' % p)

    def _entry_players(self, entry):
        """Player ids an entry touched: P rows are players themselves, rating rows map back
        through their wBIz, roster rows through the current occupancy."""
        d = self.d
        w2p = {}
        for i in range(d.P.rec_cnt):
            w = d.player_get(i, 'wBIz')
            if w: w2p[w] = i
        occ = self._roster_index()[1] if any(f['table'] == d.E.tag for f in entry['fields']) else {}
        out = []; seen = set()
        for f in entry['fields']:
            if f['table'] == 'ubPc':
                ids = [f['row']]
            elif f['table'] in (self.sk.T.tag, self.G.tag):
                T, fm = (self.G, self.gf) if f['table'] == self.G.tag else (self.sk.T, self.sk.f)
                ids = [w2p.get(d.get(T, fm, f['row'], 'wBIz'))]
            elif f['table'] == d.E.tag:
                ids = list(occ.get(f['row'], []))
            else:
                ids = []
            for p in ids:
                if p is not None and p not in seen:
                    seen.add(p); out.append(p)
        return out

    def on_journal_commit(self, entry, players=None):
        if players is None:
            players = self._entry_players(entry)
        entry['players'] = players
        entry['names'] = [self._pname(p) for p in players]

    def _recompute_edited(self):
        d = self.d
        erows = {}
        for r, ps in self._roster_index()[1].items():
            for p in ps: erows.setdefault(p, []).append(r)
        edited = set()
        for i in range(d.P.rec_cnt):
            if i >= self._loaded_P:
                edited.add(i); continue            # created after load: always a pending change
            kind, r = self.rows(i)
            cells = [('ubPc', i)] + ([(self.table(kind)[0].tag, r)] if kind else []) + [(d.E.tag, r) for r in erows.get(i, [])]
            for tag, r in cells:
                orig = self._fp.get((tag, r))
                if orig is None:
                    edited.add(i); break
                T = d.tabs[tag]
                if bytes(d.db[T.rec0 + r * T.rs:T.rec0 + (r + 1) * T.rs]) != orig:
                    edited.add(i); break
        self.edited = edited

    def on_journal_apply(self, action, entries):
        """Undo/redo/revert moved the DB: drop row snapshots that are back at their loaded
        bytes (the per-player Revert button would otherwise restore stale state), resnapshot
        rows that are still different, and recompute the edited set from the baseline."""
        d = self.d
        kind_of = {self.sk.T.tag: 'S', self.G.tag: 'G'}
        for f in (fl for e in entries for fl in e['fields']):
            if f['table'] not in kind_of or f['table'] == 'ubPc':
                continue
            T = d.tabs[f['table']]
            cur = bytes(d.db[T.rec0 + f['row'] * T.rs:T.rec0 + (f['row'] + 1) * T.rs])
            key = (kind_of[f['table']], f['row'])
            if cur == self._fp.get((f['table'], f['row'])):
                self.snap.pop(key, None)
            elif key not in self.snap:
                self.snap[key] = cur
        affected = set(p for e in entries for p in e.get('players', []))
        self.log = [l for l in self.log if l[0] not in affected]
        self._recompute_edited()
        # issue #34: the DB moved again, so bring the search index back in line with it.
        # A player-row write (team / club / level / hand) or a roster-row write (the other
        # side of a swapped row also changed) can change the index's static fields and
        # needs a full rebuild. Rating-row-only entries (attribute / overall / X-Factor,
        # the whole-row revert) just re-patch the players they touched.
        structural = any(f['table'] in ('ubPc', d.E.tag) for e in entries for f in e['fields'])
        if structural:
            self.sidx_structural()
        else:
            for p in affected:
                self.sidx_touch(p)

    # ---- edits
    def _snapshot(self, kind, r):
        T, _ = self.table(kind); key = (kind, r)
        if key not in self.snap:
            off = T.rec0 + r * T.rs; self.snap[key] = bytes(self.d.db[off:off + T.rs])
    def revert(self, i):
        kind, r = self.rows(i)
        T, _ = self.table(kind); key = (kind, r)
        # outside an open entry (direct call) the revert gets its own journal entry (issue #23)
        own = self.journal._cur is None
        if own: self.journal.begin('revert')
        if key in self.snap:
            off = T.rec0 + r * T.rs
            cur = bytes(self.d.db[off:off + T.rs])
            new = self.snap.pop(key)
            if cur != new:
                self.d.db[off:off + T.rs] = new
                # the whole-row restore bypasses DB.put, so it is noted by hand
                self.journal.note(T.tag, r, 'row', cur, new, raw=True, off=0, n=T.rs)
        keep = False
        if i in self.num_snap:
            # his old number back, as the save had it (also when a teammate wore it too), unless a teammate was given
            # that number by an edit since: then it stays and he still counts as edited
            from ops import numbers
            n = self.num_snap[i]
            took = [p for p in numbers.teammates(self, numbers.team_of(self, i), but=i)
                    if self.d.player_get(p, 'sVRt') == n and p in self.num_snap]
            if took: keep = True
            else: self.num_snap.pop(i); numbers.set_number(self, i, n)
        if own: self.journal.commit(label='reverted ' + self._pname(i))
        if not keep: self.edited.discard(i)
        self.log = [l for l in self.log if l[0] != i]
        self.sidx_touch(i)      # issue #34: values (and the edited flag) came back to what the save had

    def ovr_check(self, i, ovr, attrs):
        """Derived overall (our own approximation, tool/ovr_calc.py) and a non-blocking warning when `ovr` is far from it."""
        kind, _ = self.rows(i); pos = POS.get(self.d.player_get(i, 'gkKW'), '?')
        try: return {'derived': ovr_calc.derive_ovr(kind, pos, attrs), 'warning': ovr_calc.check_ovr(kind, pos, ovr, attrs)}
        except ValueError: return {'derived': None, 'warning': None}

    def preview_ovr(self, i, attrs, typed=None):
        """What the overall would be after changing `attrs` (a partial {attribute: value} dict) with the delta rule, plus the warning.
        Nothing is changed. If `typed` is given it is used as the overall instead (and checked)."""
        kind, r = self.rows(i)
        if not kind: raise ValueError('player has no rating row')
        cols = eaattr.GOALIE if kind == 'G' else eaattr.SKATER; pos = POS.get(self.d.player_get(i, 'gkKW'), '?')
        old = {k: self.g(kind, r, c) for k, c in cols.items()}; new = {**old, **{k: int(v) for k, v in attrs.items() if k in cols}}
        cur = self.g(kind, r, 'hFLF'); ovr = int(typed) if typed is not None else ovr_calc.apply_delta(cur, pos, old, new)
        return {'ovr': ovr, **self.ovr_check(i, ovr, new)}

    def edit(self, i, ch):
        kind, r = self.rows(i)
        if not kind: raise ValueError('player has no rating row')
        T, f = self.table(kind); d = self.d
        first, last = self.names[i]; who = f'{first} {last}'
        cat = xf_catalog()['goalie' if kind == 'G' else 'skater']
        cols = eaattr.GOALIE if kind == 'G' else eaattr.SKATER
        hidden = eaattr.GOALIE_HIDDEN if kind == 'G' else eaattr.SKATER_HIDDEN
        silver_cols = GOALIE_SILVER if kind == 'G' else SKATER_SILVER
        # validate everything first, then write
        if 'ovr' in ch:
            v = int(ch['ovr'])
            if not 40 <= v <= 99: raise ValueError('overall must be 40-99')
        if 'attrs' in ch:
            for k, v in ch['attrs'].items():
                if k not in cols: raise ValueError('unknown attribute ' + k)
                if not 1 <= int(v) <= 99: raise ValueError(f'{k} must be 1-99')
        if 'role' in ch and int(ch['role']) not in role_labels(kind, POS.get(d.player_get(i, 'gkKW'), '?')): raise ValueError('that role is not valid for this player type')
        if 'pot' in ch and ch['pot'] not in TAG_VALUE: raise ValueError('potential must be HIGH, MED or LOW')
        if 'xf' in ch:
            xf = ch['xf']; gold = int(xf.get('gold') or 0); sil = [int(c) for c in xf.get('silver', []) if int(c)]
            for c in ([gold] if gold else []) + sil:
                if c not in cat: raise ValueError(f'ability code {c} is not allowed (not a known {"goalie" if kind == "G" else "skater"} ability)')
            allc = ([gold] if gold else []) + sil
            if len(set(allc)) != len(allc): raise ValueError('an ability appears twice')
            if len(sil) > len(silver_cols): raise ValueError(f'at most {len(silver_cols)} silver abilities for this player type')
        if 'number' in ch:
            from ops import numbers
            num_new = numbers.check(self, i, ch['number'])     # 1-99 and not worn by a teammate
        self._snapshot(kind, r)
        changes = []
        old_attrs = {k: d.get(T, f, r, c) for k, c in cols.items()}
        if 'attrs' in ch:
            deltas = []
            for k, v in ch['attrs'].items():
                c = cols[k]; old = d.get(T, f, r, c); v = int(v)
                if old != v:
                    deltas.append(v - old); d.put(T, f, r, c, v); changes.append(f'{k} {old}->{v}')
            if deltas:                                         # hidden (not on card) ratings follow the average change
                dm = sum(deltas) / len(deltas)
                for c in hidden:
                    if c in f: d.put(T, f, r, c, eaattr._clamp(d.get(T, f, r, c) + dm))
        if 'ovr' not in ch and 'attrs' in ch and kind:
            # Delta rule: an existing player keeps his stored overall; an attribute edit moves it by the change in our derived value,
            # so the stored number does not go stale. Only edited players are touched. Falls back to leaving it alone if unknown.
            try:
                pos = POS.get(d.player_get(i, 'gkKW'), '?'); new_attrs = {k: d.get(T, f, r, c) for k, c in cols.items()}
                ch = {**ch, 'ovr': ovr_calc.apply_delta(d.get(T, f, r, 'hFLF'), pos, old_attrs, new_attrs)}
            except ValueError: pass
        if 'ovr' in ch:
            old = d.get(T, f, r, 'hFLF')
            if old != int(ch['ovr']): d.put(T, f, r, 'hFLF', int(ch['ovr'])); changes.append(f'overall {old}->{int(ch["ovr"])}')
        if 'role' in ch:
            old = d.get(T, f, r, 'QoMA')
            if old != int(ch['role']): d.put(T, f, r, 'QoMA', int(ch['role'])); changes.append(f'role {old}->{int(ch["role"])}')
        if 'pot' in ch:
            old = d.get(T, f, r, 'mBef')
            if pot_tag(old) != ch['pot']: d.put(T, f, r, 'mBef', TAG_VALUE[ch['pot']]); changes.append(f'potential {pot_tag(old)}->{ch["pot"]}')
        if 'xf' in ch:
            oldg = d.get(T, f, r, 'JGFa'); olds = [d.get(T, f, r, c) for c in silver_cols]
            d.put(T, f, r, 'JGFa', gold)
            for c, v in zip(silver_cols, sil + [0] * len(silver_cols)): d.put(T, f, r, c, v)
            if (oldg, [x for x in olds if x]) != (gold, sil): changes.append('X-Factors changed')
        if 'number' in ch:
            old = d.player_get(i, 'sVRt')
            if old != num_new:
                self.num_snap.setdefault(i, old)
                numbers.set_number(self, i, num_new); changes.append(f'number #{old}->#{num_new}')
        if changes:
            self.edited.add(i); self.log.append((i, who, '; '.join(changes)))
            self.sidx_touch(i)      # issue #34: the search row of this player is now out of date
        return changes

    # ---- save
    def save(self, target):
        if target not in WRITABLE: raise ValueError(f'{target} is protected; the GUI can only write to {", ".join(WRITABLE)}')
        dest = os.path.join(SAVES, target); backup = None
        if os.path.isdir(dest):
            os.makedirs(BACKUPS, exist_ok=True)
            backup = os.path.join(BACKUPS, 'before_gui_%s_%s' % (target, time.strftime('%Y%m%d_%H%M%S')))
            shutil.copytree(dest, backup)
            os.utime(backup, None)   # copytree keeps the slot's old mtime; stamp it so backups sort newest-first by when they were made (issue #30)
        self.r.save(dest, slot=target, title=None, update_table_crcs=True, update_crc_value=True)
        bad = verify_crc.check(bytes(nhlsave.Roster(dest).db))
        if not verify_crc.check_index(dest): bad = bad + ['INDEX']
        # issue #23: keep the change journal of what was just saved, then start the
        # next session's bookkeeping from the state that is now on disk
        if self.journal.entries:
            os.makedirs(BACKUPS, exist_ok=True)
            jpath = os.path.join(BACKUPS, '%s_%s.journal.json' % (target, time.strftime('%Y%m%d_%H%M%S')))
            json.dump(self.journal.to_file_dict(), open(jpath, 'w', encoding='utf8'), ensure_ascii=False)
        self.journal.clear(); self.journal.reset_baseline()
        self._loaded_P = self.d.P.rec_cnt
        self._capture_baseline()
        n = len(self.edited); self.snap = {}; self.edited = set(); self.num_snap = {}
        self.log = []     # the footer's "Unsaved changes" list: what was just written is no longer unsaved
        try: ph = ensure_portrait_placeholders(self.d)
        except Exception: ph = 0
        return {'target': target, 'saved_label': slot_label(target), 'backup': os.path.basename(backup) if backup else None, 'crc_bad': bad, 'players_edited': n, 'placeholders': ph}


# ---- copy a roster / restore from a backup
def list_backups():
    """Every backup folder in RosterBackups, newest first.
    'slot' is the raw slot the backup was taken from ('' if unknown); 'old' marks backups
    beyond the BACKUP_KEEP generations kept for that slot (issue #30)."""
    out = []
    if not os.path.isdir(BACKUPS): return out
    for n in os.listdir(BACKUPS):
        d = os.path.join(BACKUPS, n)
        if all(os.path.isfile(os.path.join(d, f)) for f in ('DATA', 'INDEX', 'NAME')):
            try: slot = open(os.path.join(d, 'NAME'), 'rb').read().decode()
            except Exception: slot = ''
            size = 0
            for f in ('DATA', 'INDEX', 'NAME'):
                try: size += os.path.getsize(os.path.join(d, f))
                except OSError: pass
            out.append({'name': n,
                        'from': slot_label(slot) if slot.startswith('RosterCustom') else '',
                        'slot': slot if slot.startswith('RosterCustom') else '',
                        'kind': ('before_gui' if n.startswith('before_gui')
                                 else 'before_copy' if n.startswith('before_copy') else ''),
                        'size': size, 'mtime': os.path.getmtime(d)})
    out.sort(key=lambda b: -b['mtime'])
    for b in out: b['when'] = time.strftime('%Y-%m-%d %H:%M', time.localtime(b['mtime']))
    per = {}
    for b in out:
        b['old'] = False
        if b['slot']: per.setdefault(b['slot'], []).append(b)   # unknown slot: never auto-old
    for slot, bs in per.items():
        for i, b in enumerate(bs): b['old'] = i >= BACKUP_KEEP
    return out

def main_slot():
    """The user's main roster slot (issue #30), if this save folder has one.
    Overwriting it (Save or Copy/restore) always needs an explicit second confirmation."""
    return MAIN_SLOT if os.path.isdir(SAVES) and os.path.isfile(os.path.join(SAVES, MAIN_SLOT, 'DATA')) else None

def set_backup_keep(n):
    """How many generations of backups to keep per slot before they count as "old" (1..1000)."""
    try: n = int(n)
    except (TypeError, ValueError): raise ValueError('how many backups to keep must be a whole number')
    if not 1 <= n <= 1000: raise ValueError('pick a number between 1 and 1000')
    cfg = _read_config(); cfg['backup_keep'] = n
    tmp = CONFIG + '.tmp'; json.dump(cfg, open(tmp, 'w', encoding='utf8'), indent=1); os.replace(tmp, CONFIG)
    global BACKUP_KEEP; BACKUP_KEEP = n
    return n

def update_notice():
    """Whether the editor may look for a newer release when it starts (config.json "update_notice", default on)."""
    return _read_config().get('update_notice', True) is not False

def set_update_notice(on):
    if not isinstance(on, bool): raise ValueError('update notice must be true or false')
    cfg = _read_config(); cfg['update_notice'] = on
    tmp = CONFIG + '.tmp'; json.dump(cfg, open(tmp, 'w', encoding='utf8'), indent=1); os.replace(tmp, CONFIG)
    return on

def trash_name():
    """What the trash is called on this computer, for the messages the page shows."""
    return 'Recycle Bin' if os.name == 'nt' else 'trash'

def _posix_trash_cmds(paths):
    """The trash helpers a Linux desktop may have, in the order tried: gio (GNOME, Cinnamon, XFCE...), trash-put (the
    trash-cli package), kioclient (KDE). Each one moves to the freedesktop trash, so a backup can be put back from the file manager."""
    return [['gio', 'trash', '--'] + paths,
            ['trash-put', '--'] + paths,
            ['kioclient6', 'move'] + paths + ['trash:/'],
            ['kioclient5', 'move'] + paths + ['trash:/']]

# macOS: Foundation's own "move to Trash", run through osascript's JavaScript. Unlike asking Finder it needs no Automation permission.
# Every path is tried on its own; the first refusal stops the run and is reported.
_MAC_TRASH = '''ObjC.import('Foundation');
function run(argv) {
  for (const p of argv) {
    const err = Ref();
    if (!$.NSFileManager.defaultManager.trashItemAtURLResultingItemURLError($.NSURL.fileURLWithPath(p), null, err))
      throw new Error(ObjC.unwrap(err[0].localizedDescription) || 'macOS refused');
  }
}'''

def _mac_trash(paths):
    paths = [str(p) for p in paths]
    try:
        r = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e', _MAC_TRASH] + paths, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise OSError('could not move the backup to the Trash (%s); nothing was permanently deleted' % e)
    if r.returncode != 0 or any(os.path.exists(p) for p in paths):
        why = (r.stderr or b'').decode('utf-8', 'replace').strip().splitlines()
        raise OSError('macOS did not move the backup to the Trash (%s); nothing was permanently deleted' % (why[-1] if why else 'code %s' % r.returncode))

def _posix_trash(paths):
    paths = [str(p) for p in paths]
    for cmd in _posix_trash_cmds(paths):
        exe = shutil.which(cmd[0])
        if not exe: continue
        # the first helper that exists is the one used: if it fails, say so rather than trying another over a half-done move
        try:
            r = subprocess.run([exe] + cmd[1:], capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as e:
            raise OSError('%s could not move the backup to the trash (%s); nothing was deleted' % (cmd[0], e))
        if r.returncode != 0 or any(os.path.exists(p) for p in paths):
            why = (r.stderr or b'').decode('utf-8', 'replace').strip().splitlines()
            raise OSError('%s refused to move the backup to the trash (%s); nothing was deleted' % (cmd[0], why[-1] if why else 'code %s' % r.returncode))
        return
    raise ValueError('moving backups to the trash needs one of gio, trash-put (the trash-cli package) or kioclient, and none was found; '
                     'install one, or delete the folder from the backups directory yourself')

def _os_trash(paths):
    """Send folders to the operating system's trash (the Recycle Bin on Windows, the Trash on macOS, the freedesktop trash on Linux).
    If there is no trash to use it refuses: this tool never permanently deletes anything on the user's behalf."""
    if _IS_MAC: return _mac_trash(paths)
    if os.name != 'nt':
        return _posix_trash(paths)
    import ctypes
    from ctypes import wintypes
    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [('hwnd', wintypes.HWND), ('wFunc', wintypes.UINT),
                    ('pFrom', wintypes.LPCWSTR), ('pTo', wintypes.LPCWSTR),
                    ('fFlags', ctypes.c_uint16), ('hResultPending', ctypes.c_ulong),
                    ('szFileName', wintypes.LPCWSTR)]
    FO_DELETE = 3
    FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT = 0x40, 0x10, 0x4
    pfrom = '\0'.join(str(p) for p in paths) + '\0\0'     # SHFileOperationW wants a double-null-terminated list
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE; op.pFrom = pfrom
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.hResultPending:
        raise OSError('the OS trash refused the request (code %s); nothing was deleted' % (rc or op.hResultPending))

def trash_backups(names):
    """Move backup folders into the OS trash. Only folders actually inside RosterBackups are
    accepted, so the API can never be pointed at a live slot. If the OS trash refuses,
    nothing is deleted - this tool has no permanent-delete path (issue #30)."""
    if not os.path.isdir(BACKUPS):
        raise ValueError('there is no backups folder here; is the game folder set?')
    paths = []
    for n in names:
        n = os.path.basename(str(n))
        # '', '.', '..' (what '../../..' reduces to) would resolve to the backups folder itself or its
        # parent, so the whole RosterBackups folder could be trashed; only a real child folder is a backup
        if n in ('', '.', '..'):
            raise ValueError('not a backup folder name: %r' % n)
        d = os.path.join(BACKUPS, n)
        if os.path.dirname(os.path.realpath(d)) != os.path.realpath(BACKUPS):
            raise ValueError('not a backup folder: ' + n)
        if not os.path.isdir(d):
            raise ValueError('no such backup: ' + n)
        paths.append(d)
    _os_trash(paths)
    return paths

def copy_roster(source, target):
    """source: a slot name (RosterCustomN) or 'backup:<folder name>'. Copies it into a writable slot, backing the target up first."""
    if target not in WRITABLE: raise ValueError(f'{target} is protected; the GUI can only write to {", ".join(WRITABLE)}')
    if source.startswith('backup:'):
        src = os.path.join(BACKUPS, os.path.basename(source[7:]))
    else:
        src = os.path.join(SAVES, os.path.basename(source))
    if not os.path.isfile(os.path.join(src, 'DATA')): raise ValueError('source roster not found')
    if os.path.abspath(src) == os.path.abspath(os.path.join(SAVES, target)): raise ValueError('source and target are the same roster')
    r = nhlsave.Roster(src)
    dest = os.path.join(SAVES, target); backup = None
    if os.path.isdir(dest):
        os.makedirs(BACKUPS, exist_ok=True)
        backup = os.path.join(BACKUPS, 'before_copy_%s_%s' % (target, time.strftime('%Y%m%d_%H%M%S')))
        shutil.copytree(dest, backup)
        os.utime(backup, None)   # copytree keeps the slot's old mtime; stamp it so backups sort newest-first by when they were made (issue #30)
    r.save(dest, slot=target, title=None, update_table_crcs=True, update_crc_value=True)
    bad = verify_crc.check(bytes(nhlsave.Roster(dest).db))
    if not verify_crc.check_index(dest): bad = bad + ['INDEX']
    try: ph = ensure_portrait_placeholders(DB(nhlsave.Roster(dest).db))
    except Exception: ph = 0
    return {'target': target, 'saved_label': slot_label(target), 'backup': os.path.basename(backup) if backup else None, 'crc_bad': bad, 'placeholders': ph}

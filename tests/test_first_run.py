"""First-run help: telling "wrong folder" from "right folder, no Custom Roster saved yet", the Windows folder picker
(the release's embedded Python has no tkinter), and the page wiring of the two first-run dialogs.
Everything runs on dummy trees under tmp_path; the real config.json and saves are never read or written."""
import os
import subprocess

import pytest

import model

_MISSING = object()
GLOBALS = ("SAVES", "BACKUPS", "PORT_DIR", "WRITABLE", "PROTECTED", "PATH_INFO", "CONFIG", "GAME_DIR", "_IS_WINDOWS", "_IS_MAC")
HERE = os.path.dirname(os.path.abspath(__file__))
GUI = os.path.join(os.path.dirname(HERE), "tool", "gui")


@pytest.fixture
def model_state():
    saved = {n: getattr(model, n, _MISSING) for n in GLOBALS}
    yield
    for n, v in saved.items():
        if v is _MISSING:
            if hasattr(model, n):
                delattr(model, n)
        else:
            setattr(model, n, v)


def _game_tree(tmp_path, slots=()):
    saves = tmp_path / "game" / "user" / "home" / "1000" / "savedata" / model.TITLE_ID
    saves.mkdir(parents=True)
    for n in slots:
        (saves / n).mkdir()
        (saves / n / "DATA").write_bytes(b"")
    return tmp_path / "game", saves


def _read(*parts):
    return open(os.path.join(GUI, *parts), encoding="utf8").read()


# ---------------------------------------------------------------- empty game folder

def test_game_folder_without_rosters_is_recognised(model_state, tmp_path):
    game, saves = _game_tree(tmp_path)
    assert model.find_saves(str(game)) is None
    assert os.path.abspath(model.find_empty_saves(str(game))) == os.path.abspath(str(saves))


def test_empty_saves_is_none_when_a_roster_exists_or_folder_is_unrelated(model_state, tmp_path):
    game, _ = _game_tree(tmp_path, slots=("RosterCustom5",))
    assert model.find_empty_saves(str(game)) is None
    other = tmp_path / "Downloads"
    other.mkdir()
    assert model.find_empty_saves(str(other)) is None
    assert model.find_empty_saves(str(tmp_path / "missing")) is None
    assert model.find_empty_saves("") is None


def test_set_saves_folder_explains_a_missing_roster_and_keeps_config(model_state, tmp_path):
    game, _ = _game_tree(tmp_path)
    model.CONFIG = str(tmp_path / "config.json")
    with pytest.raises(model.NoRostersError) as e:
        model.set_saves_folder(str(game))
    assert e.value.code == "no_rosters"
    assert "Custom Roster" in str(e.value)
    assert not os.path.exists(model.CONFIG), "nothing may be remembered for a folder that has no roster"


def test_set_saves_folder_wrong_folder_is_a_plain_error(model_state, tmp_path):
    other = tmp_path / "Downloads"
    other.mkdir()
    model.CONFIG = str(tmp_path / "config.json")
    with pytest.raises(ValueError) as e:
        model.set_saves_folder(str(other))
    assert not isinstance(e.value, model.NoRostersError)


def test_configure_reports_which_problem(model_state, tmp_path):
    game, saves = _game_tree(tmp_path)
    model.CONFIG = str(tmp_path / "config.json")
    info = model.configure(str(game))
    assert info["ok"] is False and info["problem"] == "no_rosters"
    assert os.path.abspath(info["empty_saves"]) == os.path.abspath(str(saves))
    other = tmp_path / "Downloads"
    other.mkdir()
    info = model.configure(str(other))
    assert info["ok"] is False and info["problem"] == "no_folder" and info["empty_saves"] == ""


# ---------------------------------------------------------------- folder picker

class _Run:
    """Stands in for subprocess.run; replies are consumed in order."""
    def __init__(self, *replies):
        self.replies, self.cmds = list(replies), []

    def __call__(self, cmd, **kw):
        self.cmds.append(cmd)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return subprocess.CompletedProcess(cmd, r[0], stdout=r[1], stderr=b"")


def test_picker_uses_powershell_on_windows_and_reads_utf8(model_state, monkeypatch):
    model._IS_WINDOWS, model._IS_MAC = True, False
    run = _Run((0, "D:\\Spiele\\NHL 24 \u00e4".encode("utf-8")))
    monkeypatch.setattr(model.subprocess, "run", run)
    assert model.browse_folder() == "D:\\Spiele\\NHL 24 \u00e4"
    assert run.cmds[0][0] == "powershell.exe" and "-STA" in run.cmds[0]
    assert "FolderBrowserDialog" in run.cmds[0][-1]


def test_picker_cancel_is_an_empty_path_not_an_error(model_state, monkeypatch):
    model._IS_WINDOWS, model._IS_MAC = True, False
    run = _Run((0, b""))
    monkeypatch.setattr(model.subprocess, "run", run)
    assert model.browse_folder() == ""
    assert len(run.cmds) == 1, "a cancelled dialog must not open a second one"


def test_picker_falls_back_to_tkinter_when_powershell_fails(model_state, monkeypatch):
    model._IS_WINDOWS, model._IS_MAC = True, False
    run = _Run(FileNotFoundError("no powershell"), (0, b"C:\\Games\\NHL 24\r\n"))
    monkeypatch.setattr(model.subprocess, "run", run)
    assert model.browse_folder() == "C:\\Games\\NHL 24"
    assert run.cmds[1][1] == "-c" and "tkinter" in run.cmds[1][2]


def test_picker_reports_when_nothing_can_open(model_state, monkeypatch):
    model._IS_WINDOWS, model._IS_MAC = True, False
    monkeypatch.setattr(model.subprocess, "run", _Run((1, b""), (1, b"")))
    with pytest.raises(ValueError) as e:
        model.browse_folder()
    assert "paste" in str(e.value)


def test_picker_skips_powershell_off_windows(model_state, monkeypatch):
    model._IS_WINDOWS, model._IS_MAC = False, False
    run = _Run((0, b"/home/me/NHL 24\n"))
    monkeypatch.setattr(model.subprocess, "run", run)
    assert model.browse_folder() == "/home/me/NHL 24"
    assert "powershell.exe" not in run.cmds[0][0]


# ---------------------------------------------------------------- page wiring

def test_page_has_both_first_run_dialogs():
    html = _read("index.html")
    for ident in ("setupBrowse", "setupNone", "setupStep", "welcome", "welcomeSlot", "welcomeLoad", "welcomeNo", "openWelcome"):
        assert 'id="%s"' % ident in html, ident
    assert "Step 1 of 2" in html and "Step 2 of 2" in html
    assert "Check again" in html


def test_first_run_flow_is_wired():
    ui = _read("static", "js", "ui.js")
    assert "showWelcome()" in ui
    # init: no folder -> step 1 (with the problem), folder but nothing loaded -> step 2
    init = ui[ui.index("async function init()"):ui.index("// Step 2 of the first run")]
    assert "showSetup(true,''" in init and "showWelcome()" in init
    # a folder with no roster keeps the dialog open and says why
    assert "e.code==='no_rosters'" in ui
    # the dialog and the header Load button open a roster through the same function
    assert "async function loadSlot(" in ui and ui.count("loadSlot(") >= 3
    # the error code reaches the page
    assert "e.code=j.code" in _read("static", "js", "api.js")
    assert "'code': getattr(e, 'code', '')" in _read("server.py")


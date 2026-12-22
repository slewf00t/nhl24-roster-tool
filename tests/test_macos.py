"""The native Mac app's parts of the editor: PS4Recomp's (24mac) save folder layout, the macOS folder window and Trash,
and the server ending when the app that started it goes away. The app itself is built and smoke-tested by
packaging/build_macos.sh on an Apple silicon runner."""
import os
import re
import subprocess
import sys

import pytest

import model
from test_first_run import _Run, model_state  # noqa: F401  (fixture)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TITLE_DIR = "NHL\u2122 24 [CUSA37933]"


def _recomp_tree(tmp_path, slots=("RosterCustom4",)):
    """<24mac folder>/data/saves/<title> [CUSA37933]/user_00000001/RosterCustomN/DATA"""
    saves = tmp_path / "24mac" / "data" / "saves" / TITLE_DIR / "user_00000001"
    saves.mkdir(parents=True)
    for n in slots:
        (saves / n).mkdir()
        (saves / n / "DATA").write_bytes(b"")
    return tmp_path / "24mac", saves


@pytest.mark.parametrize("pick", ["..", ".", "data", "data/saves", "data/saves/" + TITLE_DIR, "data/saves/" + TITLE_DIR + "/user_00000001"])
def test_find_saves_in_a_24mac_folder(model_state, tmp_path, pick):
    root, saves = _recomp_tree(tmp_path)
    assert model.find_saves(str(root / pick)) == str(saves)


def test_24mac_backups_stay_out_of_the_saves_folder(model_state, tmp_path, monkeypatch):
    root, saves = _recomp_tree(tmp_path)
    monkeypatch.setattr(model, "CONFIG", str(tmp_path / "config.json"))
    info = model.set_saves_folder(str(root))
    assert info["game"] == str(root / "data") and info["backups"] == str(root / "data" / "RosterBackups")
    assert info["writable"] == ["RosterCustom4"]


def test_24mac_folder_without_a_roster_is_recognised(model_state, tmp_path):
    root, saves = _recomp_tree(tmp_path, slots=())
    assert model.find_saves(str(root)) is None
    assert model.find_empty_saves(str(root)) == str(saves)


def test_another_games_saves_are_not_picked(model_state, tmp_path):
    slot = tmp_path / "data" / "saves" / "Other Game [CUSA00001]" / "user_00000001" / "RosterCustom4"
    slot.mkdir(parents=True)
    (slot / "DATA").write_bytes(b"")
    assert model.find_saves(str(tmp_path)) is None


def test_mac_picker_uses_the_system_window(model_state, monkeypatch):
    model._IS_WINDOWS, model._IS_MAC = False, True
    run = _Run((0, "/Volumes/Games/NHL 24 \u00e4/\n".encode("utf8")))
    monkeypatch.setattr(model.subprocess, "run", run)
    assert model.browse_folder() == "/Volumes/Games/NHL 24 \u00e4/"
    assert run.cmds[0][0] == "/usr/bin/osascript" and "choose folder" in run.cmds[0][-1]


def test_mac_picker_cancel_opens_no_second_window(model_state, monkeypatch):
    model._IS_WINDOWS, model._IS_MAC = False, True
    run = _Run((0, b"\n"))
    monkeypatch.setattr(model.subprocess, "run", run)
    assert model.browse_folder() == "" and len(run.cmds) == 1


def test_mac_trash_reports_a_refusal(tmp_path, monkeypatch):
    d = tmp_path / "bk"; d.mkdir()
    monkeypatch.setattr(model, "_IS_MAC", True)
    monkeypatch.setattr(model.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, b"", b"Error: no trash here\n"))
    with pytest.raises(OSError, match="no trash here.*nothing was permanently deleted"):
        model._os_trash([str(d)])
    assert d.is_dir()


@pytest.mark.skipif(sys.platform != "darwin", reason="uses the real macOS Trash")
def test_mac_trash_really_moves_to_the_trash():
    import tempfile
    d = tempfile.mkdtemp(prefix="nhl24 trash 'test' ", dir=os.path.expanduser("~"))
    open(os.path.join(d, "DATA"), "wb").close()
    model._os_trash([d])
    assert not os.path.exists(d)
    with pytest.raises(OSError, match="nothing was permanently deleted"):
        model._os_trash([d])                  # already gone: macOS refuses, and that is reported


def test_server_ends_when_the_app_goes_away():
    code = ("import sys; sys.path.insert(0, %r); import server; print('up', flush=True); server._exit_with_parent()"
            % os.path.join(REPO, "tool", "gui"))
    p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert p.stdout.readline().strip() == b"up"
        assert p.poll() is None
        p.stdin.close()
        assert p.wait(timeout=20) == 0
    finally:
        p.kill(); p.stdout.close()


def test_build_script_pins_an_arm64_python():
    s = open(os.path.join(REPO, "packaging", "build_macos.sh"), encoding="utf8").read()
    assert re.search(r"^PBS_SHA256=[0-9a-f]{64}$", s, re.M) and "aarch64-apple-darwin" in s
    assert "check_stage.py" in s and 'lipo -archs' in s

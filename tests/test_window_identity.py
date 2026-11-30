"""A launcher must be able to own the window SysTerm opens for it.

Reported on Sysible Workstation: clicking "Install Sysible Software" showed
SysTerm's icon in the dock and the app switcher, not the installer's. The icon
files were present at every size and the icon cache was refreshed at build
time -- nothing was missing. A Terminal=true .desktop simply does not own its
window: the terminal does, so every such launcher wears the terminal's identity.

SysTerm is ours, so it can be asked to wear somebody else's. --app-id sets the
program name and program class, which is what WM_CLASS on X11 and the
xdg-shell app_id on Wayland are built from, and what StartupWMClass matches --
GApplication's application_id alone does NOT drive either, which is the trap
this would otherwise fall into.
"""
import sys
import types

import pytest


def _install_gi_stub():
    """SysTerm is a GTK app and the build host has no gi. Everything tested here
    is plain Python around it, so stand gi up well enough to import."""
    if "gi" in sys.modules:
        return

    class _Meta(type):
        def __getattr__(cls, name):
            v = _make(name)
            setattr(cls, name, v)      # MEMOISE, or every access is a new class
            return v

    def _make(name):
        return _Meta(name, (object,), {
            "__init__": lambda self, *a, **k: None,
            "__getattr__": lambda self, n: (lambda *a, **k: None),
        })

    gi = types.ModuleType("gi")
    gi.require_version = lambda *a, **k: None
    repo = types.ModuleType("gi.repository")
    def _repo_attr(name):             # PEP 562 module-level __getattr__
        v = _make(name)
        setattr(repo, name, v)        # memoised for the same reason
        return v
    repo.__getattr__ = _repo_attr
    gi.repository = repo
    sys.modules["gi"] = gi
    sys.modules["gi.repository"] = repo


_install_gi_stub()
from systerm import app as sysapp  # noqa: E402

parse = sysapp.parse_terminal_args


# --- 1. the options are taken off the command line ----------------------------

def test_app_id_is_extracted_and_never_reaches_gapplication():
    """GApplication aborts on an option it does not know, so anything SysTerm
    invents has to be consumed here -- the same reason -e is."""
    argv, cmd, cwd, app_id, icon = parse(["systerm", "--app-id", "io.x.Y"])
    assert app_id == "io.x.Y"
    assert argv == ["systerm"], argv


def test_the_single_token_form_works():
    assert parse(["systerm", "--app-id=io.x.Y"])[3] == "io.x.Y"


def test_class_is_accepted_as_an_alias():
    """xterm and friends spell it --class, and that is what somebody will try."""
    assert parse(["systerm", "--class", "io.x.Y"])[3] == "io.x.Y"
    assert parse(["systerm", "--class=io.x.Y"])[3] == "io.x.Y"


@pytest.mark.parametrize("argv", (["systerm", "--icon", "sysible-logo"],
                                  ["systerm", "--icon=sysible-logo"]))
def test_the_icon_name_is_extracted(argv):
    out = parse(argv)
    assert out[4] == "sysible-logo"
    assert out[0] == ["systerm"], out[0]


def test_nothing_is_invented_when_nothing_is_passed():
    argv, cmd, cwd, app_id, icon = parse(["systerm"])
    assert (app_id, icon, cmd, cwd) == (None, None, None, None)
    assert argv == ["systerm"]


# --- 2. they have to coexist with the terminal options ------------------------

def test_they_survive_alongside_a_command():
    argv, cmd, cwd, app_id, icon = parse(
        ["systerm", "--app-id", "io.x.Y", "--icon", "sysible-logo", "-e", "install-sysible"])
    assert (app_id, icon) == ("io.x.Y", "sysible-logo")
    assert cmd == ["install-sysible"], cmd


def test_after_dash_e_they_belong_to_the_command():
    """-e takes everything after it. That is the documented contract and the
    reason the launcher puts these options first; pin it so it stays true."""
    argv, cmd, cwd, app_id, icon = parse(["systerm", "-e", "sh", "--app-id", "io.x.Y"])
    assert cmd == ["sh", "--app-id", "io.x.Y"]
    assert app_id is None


def test_a_working_directory_still_parses_beside_them():
    out = parse(["systerm", "--app-id", "io.x.Y", "--working-directory", "/tmp", "-e", "sh"])
    assert out[2] == "/tmp" and out[3] == "io.x.Y" and out[1] == ["sh"]


# --- 3. the terminal must open even when handed nonsense ----------------------

def test_an_invalid_app_id_falls_back_instead_of_aborting(monkeypatch):
    """GApplication aborts the process on a malformed application_id. This is
    the system terminal -- it has to open anyway."""
    monkeypatch.setattr(sysapp.Gio.Application, "id_is_valid",
                        staticmethod(lambda i: False), raising=False)
    captured = {}
    monkeypatch.setattr(sysapp.Gtk.Application, "__init__",
                        lambda self, **kw: captured.update(kw), raising=False)
    sysapp.SysTermApp(app_id="not a valid id")
    assert captured.get("application_id") == sysapp.APP_ID, captured


def test_a_valid_app_id_is_used(monkeypatch):
    monkeypatch.setattr(sysapp.Gio.Application, "id_is_valid",
                        staticmethod(lambda i: True), raising=False)
    captured = {}
    monkeypatch.setattr(sysapp.Gtk.Application, "__init__",
                        lambda self, **kw: captured.update(kw), raising=False)
    sysapp.SysTermApp(app_id="io.sysible.InstallSysible")
    assert captured.get("application_id") == "io.sysible.InstallSysible"


def test_the_icon_defaults_to_systerms_own(monkeypatch):
    monkeypatch.setattr(sysapp.Gtk.Application, "__init__",
                        lambda self, **kw: None, raising=False)
    assert sysapp.SysTermApp()._icon_name == sysapp.APP_ID
    assert sysapp.SysTermApp(icon_name="sysible-logo")._icon_name == "sysible-logo"


# --- 4. the part that actually drives WM_CLASS --------------------------------

def test_main_sets_the_program_name_and_class(monkeypatch):
    """application_id does NOT set WM_CLASS or the Wayland app_id -- the program
    name and class do, and they must be set before any window exists. main()
    does it before the display check, so this can be observed without a display."""
    seen = {}
    monkeypatch.setattr(sysapp.GLib, "set_prgname",
                        lambda n: seen.__setitem__("prgname", n), raising=False)
    monkeypatch.setattr(sysapp.Gdk, "set_program_class",
                        lambda n: seen.__setitem__("class", n), raising=False)
    monkeypatch.setattr(sysapp, "_has_display", lambda argv: False)
    rc = sysapp.main(["systerm", "--app-id", "io.sysible.InstallSysible", "-e", "true"])
    assert rc == 1, "the display check should have stopped it"
    assert seen == {"prgname": "io.sysible.InstallSysible",
                    "class": "io.sysible.InstallSysible"}, seen


def test_an_ordinary_terminal_window_is_left_alone(monkeypatch):
    seen = {}
    monkeypatch.setattr(sysapp.GLib, "set_prgname",
                        lambda n: seen.__setitem__("prgname", n), raising=False)
    monkeypatch.setattr(sysapp.Gdk, "set_program_class",
                        lambda n: seen.__setitem__("class", n), raising=False)
    monkeypatch.setattr(sysapp, "_has_display", lambda argv: False)
    sysapp.main(["systerm"])
    assert seen == {}, "it renamed a plain terminal window"

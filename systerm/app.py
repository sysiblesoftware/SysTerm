"""SysTerm application: a Gtk.Application that owns the shared config, applies a
little CSS (the broadcast-mode window tint), and opens windows. Multiple windows
share one process."""

import os

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, Gio, GLib  # noqa: E402

from .config import Config, ensure_default_config
from .window import SysTermWindow

APP_ID = "io.systerm.SysTerm"

_CSS = b"""
/* A clear amber frame while broadcast is armed, so you never type to the whole
   fleet by accident. */
.systerm-broadcast { border: 2px solid #d0a060; }

"""

class SysTermApp(Gtk.Application):
    def __init__(self, app_id=None, icon_name=None):
        # A caller may ask for a DIFFERENT identity than SysTerm's own. A
        # Terminal=true .desktop launcher does not own the window it opens --
        # the terminal does -- so "Install Sysible Software" showed SysTerm's
        # icon in the dock and the app switcher, with no way for the desktop to
        # tell the two apart. Given an id here, the window announces itself as
        # that application instead, and a StartupWMClass in the launcher matches
        # it. Ordinary terminal windows pass nothing and are unaffected.
        #
        # An invalid id would make GApplication abort at construction, and this
        # is the system terminal: it must open even when it is handed nonsense.
        # Checked, and fall back to our own rather than refuse to start.
        if app_id and not Gio.Application.id_is_valid(app_id):
            app_id = None
        super().__init__(application_id=app_id or APP_ID,
                         flags=Gio.ApplicationFlags.NON_UNIQUE)
        self._icon_name = icon_name or APP_ID
        self.config = Config()
        # First-window command/cwd parsed from `-e` / `--working-directory`.
        self._initial_command = None
        self._initial_cwd = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        ensure_default_config()
        self.config.load()
        Gtk.Window.set_default_icon_name(self._icon_name)   # themed icon for the window/dock
        self._install_css()

    def do_activate(self):
        # The first window honors any `-e`/`--working-directory`; consume them so
        # a second window (Ctrl+Shift+N / "Open Window") gets a plain shell.
        command, cwd = self._initial_command, self._initial_cwd
        self._initial_command = self._initial_cwd = None
        self.new_window(command=command, cwd=cwd)

    def new_window(self, command=None, cwd=None):
        try:
            win = SysTermWindow(self, self.config, command=command, cwd=cwd)
        except Exception:
            # A window must open even if something in its construction (a bad
            # config value, a GI hiccup) throws — otherwise the whole app
            # registers, then dies with no window and the user is locked out of
            # their terminal. Log it and fall back to a minimal window.
            import traceback
            traceback.print_exc()
            win = self._fallback_window(command=command, cwd=cwd)
        win.show_all()
        win.present()
        return win

    def _fallback_window(self, command=None, cwd=None):
        """Last-ditch window if the real one can't be built. A plain window with a
        single VTE shell, so the user still has a terminal."""
        from gi.repository import Vte, GLib
        win = Gtk.Window(title="SysTerm")
        win.set_default_size(900, 560)
        win.set_application(self)
        term = Vte.Terminal()
        argv = command or [os.environ.get("SHELL") or "/bin/bash"]
        term.spawn_async(
            Vte.PtyFlags.DEFAULT, cwd or os.environ.get("HOME") or "/",
            argv, None, GLib.SpawnFlags.SEARCH_PATH, None, None, -1, None, None, None)
        term.connect("child-exited", lambda *_a: win.close())
        win.add(term)
        return win

    def _install_css(self):
        try:
            provider = Gtk.CssProvider()
            provider.load_from_data(_CSS)
            screen = Gdk.Screen.get_default()
            if screen is not None:
                Gtk.StyleContext.add_provider_for_screen(
                    screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        except Exception:
            # A CSS parse error must never take the app down before any window
            # opens — the tint is cosmetic. Log and carry on.
            import traceback
            traceback.print_exc()

_NO_DISPLAY = """\
SysTerm is a graphical terminal — it needs a desktop session (X11 or Wayland),
but no display was found.

  • On a desktop machine, launch it from your application menu, or run `systerm`
    inside that graphical session.
  • Over SSH, forward X first:   ssh -X user@host    then run `systerm`.

(No $DISPLAY or $WAYLAND_DISPLAY, or the display could not be opened.)
"""

def parse_terminal_args(argv):
    """Split off the x-terminal-emulator-style options so GApplication never sees
    them (it would abort on the unknown `-e`). Recognizes:

        -e / -x / --command CMD [ARGS…]   run CMD instead of a login shell
        --command=CMD                     (single-token form)
        --                                everything after is the command
        --working-directory[=]DIR         open in DIR (also --workdir)
        --app-id[=]ID                     announce the window as application ID
        --icon[=]NAME                     use NAME as the themed window icon

    --app-id and --icon exist so a .desktop launcher can own the window it
    opens. A Terminal=true launcher cannot: the terminal owns it, so every such
    launcher shows SysTerm's icon and identity. Pass them BEFORE -e, since -e
    takes everything after it as the command.

    Returns (clean_argv_for_gapp, command_tokens_or_None, cwd_or_None,
             app_id_or_None, icon_name_or_None)."""
    prog, rest = argv[:1], list(argv[1:])
    command = None
    cwd = None
    app_id = None
    icon = None
    passthrough = []
    i = 0
    while i < len(rest):
        a = rest[i]
        if a in ("-e", "-x", "--command", "--"):
            command = rest[i + 1:]
            break
        if a.startswith("--command="):
            command = [a.split("=", 1)[1]]
        elif a in ("--working-directory", "--workdir"):
            if i + 1 < len(rest):
                cwd = rest[i + 1]
                i += 2
                continue
        elif a.startswith("--working-directory=") or a.startswith("--workdir="):
            cwd = a.split("=", 1)[1]
        elif a in ("--app-id", "--class"):
            if i + 1 < len(rest):
                app_id = rest[i + 1]
                i += 2
                continue
        elif a.startswith("--app-id=") or a.startswith("--class="):
            app_id = a.split("=", 1)[1]
        elif a == "--icon":
            if i + 1 < len(rest):
                icon = rest[i + 1]
                i += 2
                continue
        elif a.startswith("--icon="):
            icon = a.split("=", 1)[1]
        else:
            passthrough.append(a)
        i += 1
    if command is not None and len(command) == 0:
        command = None   # a bare `-e` with no command → just open a shell
    return prog + passthrough, command, cwd, app_id, icon

def _has_display(argv):
    """True if a usable display is reachable. Uses Gtk.init_check so a set-but-
    dead $DISPLAY (e.g. broken SSH forwarding) is caught, not just an unset one."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        ok, _ = Gtk.init_check(argv)
        return bool(ok)
    except Exception:
        return False

def main(argv=None):
    import sys
    argv = argv if argv is not None else sys.argv
    # `--version` is a cheap liveness probe (used by the sysible-term fallback
    # shim to check SysTerm can import before handing it the session). It must
    # print and exit without a display or a window.
    if any(a in ("--version", "-V") for a in argv[1:]):
        from . import __version__
        sys.stdout.write("SysTerm %s\n" % __version__)
        return 0
    clean_argv, command, cwd, app_id, icon = parse_terminal_args(argv)
    # WM_CLASS on X11 comes from the program name and the program class, and the
    # xdg-shell app_id on Wayland comes from the program name -- not from
    # GApplication's application_id. StartupWMClass in a .desktop matches those,
    # so both have to be set, and set BEFORE any window is created.
    if app_id:
        try:
            GLib.set_prgname(app_id)
            Gdk.set_program_class(app_id)
        except Exception:
            pass   # a window that opens with the wrong icon beats no window
    if not _has_display(clean_argv):
        sys.stderr.write(_NO_DISPLAY)
        return 1
    app = SysTermApp(app_id=app_id, icon_name=icon)
    app._initial_command = command
    app._initial_cwd = cwd
    return app.run(clean_argv)

"""BMO's file chooser for Open file: run with the desktop's own Python (it has GTK), prints the chosen files separated
by \\x1f. Usage: pick_files.py START_FOLDER TITLE. Exit 0 when files were chosen, 1 when cancelled.

Zenity's chooser opens with its first row picked, often a folder; Ctrl-clicking two files then kept the folder in the
choice, and OK silently did nothing (live 2026-12-12). This one starts with nothing picked, and only files count.
"""
import os
import sys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

start, title = sys.argv[1], sys.argv[2]
dialog = Gtk.FileChooserDialog(title=title, action=Gtk.FileChooserAction.OPEN)
dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Attach", Gtk.ResponseType.ACCEPT)
dialog.set_select_multiple(True)
dialog.set_default_response(Gtk.ResponseType.ACCEPT)
dialog.set_keep_above(True)
if os.path.isdir(start):
    dialog.set_current_folder(start)
touched = []
dialog.connect("button-press-event", lambda *_: touched.append(1) and False)
dialog.connect("key-press-event", lambda *_: touched.append(1) and False)


def clear(ticks=[0]):
    """The folder loads a moment after the window shows, and picks its first row: unpick it until the owner acts."""
    if not touched:
        dialog.unselect_all()
    ticks[0] += 1
    return not touched and ticks[0] < 20


GLib.timeout_add(100, clear)
answer = dialog.run()
files = [name for name in dialog.get_filenames() if os.path.isfile(name)] if answer == Gtk.ResponseType.ACCEPT else []
dialog.destroy()
print("\x1f".join(files))
sys.exit(0 if files else 1)

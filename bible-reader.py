#!/usr/bin/env python3
"""
Minimal GTK3 Bible reader.

Reads a folder laid out like:
    bible/
    ├── 01_Genesis/Chapter_01.md ...
    └── 66_Revelation_of_John/Chapter_22.md

Usage:
    python3 bible_reader.py              # finds the bible folder by itself
    python3 bible_reader.py /path/to/bible

Without a path it uses the first of these that exists:
    ./bible                  (the folder you run it from)
    bible next to this script
    ~/bible

Ctrl + scroll wheel over the text changes the text size.
The last chapter, scroll position, text size and window size are remembered
in ~/.config/bible-reader/state.json.
"""
import json
import os
import re
import sys

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib, Pango

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
DEFAULT_DIRS = [
    os.path.join(os.getcwd(), "bible"),      # ./bible
    os.path.join(SCRIPT_DIR, "bible"),       # next to this script
    os.path.expanduser("~/bible"),
]
FONT_FAMILY = "Serif"
DEFAULT_FONT_SIZE = 13
MIN_FONT_SIZE, MAX_FONT_SIZE = 8, 40
SIDEBAR_WIDTH = 155
STATE_FILE = os.path.join(GLib.get_user_config_dir(), "bible-reader", "state.json")
TEXT_COLOR = "#93a1a1"
BACKGROUND_COLOR = "#002b36"
#TEXT_COLOR = "#586e75"
#BACKGROUND_COLOR = "#fdf6e3"

CSS = f"""
#reader, #reader text {{
    background-color: {BACKGROUND_COLOR};
    color: {TEXT_COLOR};
}}
""".encode()


def leading_number(name):
    """'09_I_Samuel' -> 9, 'Chapter_100.md' -> 100 (so Psalms sort correctly)."""
    m = re.search(r"\d+", name)
    return int(m.group()) if m else 0


def book_title(dirname):
    """'09_I_Samuel' -> 'I Samuel'."""
    return re.sub(r"^\d+_", "", dirname).replace("_", " ")


def scan_bible(root):
    """Return [(book_title, [(chapter_number, file_path), ...]), ...] in order."""
    books = []
    for d in sorted(os.listdir(root), key=leading_number):
        book_dir = os.path.join(root, d)
        if not os.path.isdir(book_dir):
            continue
        chapters = [f for f in os.listdir(book_dir) if f.lower().endswith(".md")]
        chapters.sort(key=leading_number)
        if chapters:
            books.append((book_title(d),
                          [(leading_number(f), os.path.join(book_dir, f)) for f in chapters]))
    return books


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state):
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp, STATE_FILE)
    except OSError:
        pass


def clamp_font(size):
    try:
        size = int(size)
    except (TypeError, ValueError):
        size = DEFAULT_FONT_SIZE
    return max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, size))


class BibleReader(Gtk.Window):
    def __init__(self, root):
        super().__init__(title="Bible")
        self.root = root
        state = load_state()
        self.font_size = clamp_font(state.get("font_size", DEFAULT_FONT_SIZE))
        self.current_file = None
        self._scroll_acc = 0.0      # accumulates smooth (touchpad) scroll deltas
        self._save_id = None
        self._zoom_anchor = None
        self._zoom_time = 0
        self._rescroll_id = None

        size = state.get("window") or [1000, 700]
        try:
            self.set_default_size(int(size[0]), int(size[1]))
        except (TypeError, ValueError, IndexError):
            self.set_default_size(1000, 700)
        if state.get("maximized"):
            self.maximize()
        self.connect("delete-event", self.on_close)
        self.connect("destroy", Gtk.main_quit)

        # Force white background / black text on the reader regardless of theme
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_position(SIDEBAR_WIDTH)
        self.add(paned)

        # ---- Browser pane (left) ----
        # columns: label, file path ("" for book rows)
        self.store = Gtk.TreeStore(str, str)
        for title, chapters in scan_bible(root):
            book_iter = self.store.append(None, [title, ""])
            for num, path in chapters:
                self.store.append(book_iter, [f"Chapter {num}", path])

        self.tree = Gtk.TreeView(model=self.store)
        self.tree.set_headers_visible(False)
        self.tree.set_enable_tree_lines(True)       # draws the ├── / └── guide lines
        self.tree.set_activate_on_single_click(True)
        self.tree.append_column(
            Gtk.TreeViewColumn("Books", Gtk.CellRendererText(), text=0))
        self.tree.connect("row-activated", self.on_row_activated)

        side_scroll = Gtk.ScrolledWindow()
        side_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        side_scroll.add(self.tree)
        paned.pack1(side_scroll, resize=False, shrink=False)

        # ---- Reader pane (right) ----
        self.view = Gtk.TextView()
        self.view.set_name("reader")
        self.view.set_editable(False)
        self.view.set_cursor_visible(False)
        self.view.set_wrap_mode(Gtk.WrapMode.WORD)
        self.view.set_left_margin(48)
        self.view.set_right_margin(48)
        self.view.set_top_margin(32)
        self.view.set_bottom_margin(32)
        self.view.add_events(Gdk.EventMask.SCROLL_MASK |
                             Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.view.connect("scroll-event", self.on_scroll)

        self.buf = self.view.get_buffer()
        self.buf.create_tag("heading", weight=Pango.Weight.BOLD,
                            scale=1.6, pixels_below_lines=18)
        self.vnum_tag = self.buf.create_tag("vnum", weight=Pango.Weight.BOLD,
                                            scale=0.75)
        self.buf.create_tag("verse", pixels_below_lines=8)
        self.anchor = self.buf.create_mark("anchor", self.buf.get_start_iter(), True)
        self.apply_font_size()

        self.reader_scroll = Gtk.ScrolledWindow()
        self.reader_scroll.add(self.view)
        self.reader_scroll.get_vadjustment().connect("value-changed", self.queue_save)
        paned.pack2(self.reader_scroll, resize=True, shrink=False)

        # Reopen where the reader left off, otherwise Genesis 1
        it = self.find_chapter(state.get("chapter"))
        offset = state.get("offset", 0) if it else 0
        if it is None:
            first_book = self.store.get_iter_first()
            if first_book and self.store.iter_has_child(first_book):
                it = self.store.iter_children(first_book)
        if it is not None:
            self.select_in_tree(it)
            self.open_chapter(it)
            # wait until the window is laid out before restoring the scroll spot
            GLib.idle_add(self.scroll_to_offset, offset if isinstance(offset, int) else 0)

    # ---------- browser pane ----------

    def find_chapter(self, rel_path):
        if not rel_path:
            return None
        target = os.path.normpath(os.path.join(self.root, rel_path))
        for book in self.store:
            for ch in book.iterchildren():
                if os.path.normpath(ch[1]) == target:
                    return ch.iter
        return None

    def select_in_tree(self, it):
        parent = self.store.iter_parent(it)
        self.tree.expand_row(self.store.get_path(parent), False)
        path = self.store.get_path(it)
        self.tree.get_selection().select_path(path)
        self.tree.scroll_to_cell(path, None, True, 0.3, 0.0)

    def on_row_activated(self, tree, path, column):
        it = self.store.get_iter(path)
        if self.store[it][1]:                       # chapter row
            self.open_chapter(it)
            self.scroll_to_offset(0)
            self.queue_save()
        elif tree.row_expanded(path):               # book row: toggle open/closed
            tree.collapse_row(path)
        else:
            tree.expand_row(path, False)

    # ---------- reader pane ----------

    def open_chapter(self, it):
        file_path = self.store[it][1]
        book = self.store[self.store.iter_parent(it)][0]
        try:
            with open(file_path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError as e:
            text = f"# Could not open file\n\n{e}"
        self.current_file = file_path
        self.render(text)
        self.set_title(f"{book} {self.store[it][0].split()[-1]} — Bible")

    def render(self, text):
        buf = self.buf
        buf.set_text("")
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            end = buf.get_end_iter
            m = re.match(r"^#{1,6}\s+(.*)", line)
            if m:
                buf.insert_with_tags_by_name(end(), m.group(1) + "\n", "heading")
                continue
            m = re.match(r"^(\d+)\.\s+(.*)", line)
            if m:
                buf.insert_with_tags_by_name(end(), m.group(1) + "  ", "verse", "vnum")
                buf.insert_with_tags_by_name(end(), m.group(2) + "\n", "verse")
            else:
                buf.insert_with_tags_by_name(end(), line + "\n", "verse")
        buf.place_cursor(buf.get_start_iter())

    def top_offset(self):
        """Character offset of the text at the top of the reader pane."""
        rect = self.view.get_visible_rect()
        res = self.view.get_iter_at_location(rect.x, rect.y)
        it = res[1] if isinstance(res, tuple) else res
        return it.get_offset() if it else 0

    def scroll_to_offset(self, offset):
        offset = max(0, min(offset, self.buf.get_char_count()))
        self.buf.move_mark(self.anchor, self.buf.get_iter_at_offset(offset))
        self._rescroll()
        # the layout may still be settling (new text size, window just opened),
        # so scroll to the same spot again once it has
        if self._rescroll_id:
            GLib.source_remove(self._rescroll_id)
        self._rescroll_id = GLib.timeout_add(150, self._rescroll)
        return False

    def _rescroll(self):
        self._rescroll_id = None
        if self.buf.get_iter_at_mark(self.anchor).get_offset() == 0:
            # very top of the chapter: keep the top margin visible
            self.reader_scroll.get_vadjustment().set_value(0)
        else:
            self.view.scroll_to_mark(self.anchor, 0.0, True, 0.0, 0.0)
        return False

    # ---------- text size (Ctrl + scroll) ----------

    def apply_font_size(self):
        self.view.override_font(
            Pango.FontDescription(f"{FONT_FAMILY} {self.font_size}"))
        self.vnum_tag.set_property("rise", int(self.font_size * 0.3 * Pango.SCALE))

    def on_scroll(self, widget, event):
        if not event.state & Gdk.ModifierType.CONTROL_MASK:
            return False                            # normal scrolling
        if event.direction == Gdk.ScrollDirection.UP:
            step = 1
        elif event.direction == Gdk.ScrollDirection.DOWN:
            step = -1
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            dy = event.get_scroll_deltas()[-1]
            self._scroll_acc -= dy
            step = int(self._scroll_acc)
            self._scroll_acc -= step
        else:
            return True
        new_size = clamp_font(self.font_size + step)
        if new_size != self.font_size:
            # stay on the same verse; quick successive ticks reuse the same
            # anchor because the view may not have finished re-scrolling yet
            now = GLib.get_monotonic_time()
            if self._zoom_anchor is None or now - self._zoom_time > 500_000:
                self._zoom_anchor = self.top_offset()
            self._zoom_time = now
            keep = self._zoom_anchor
            self.font_size = new_size
            self.apply_font_size()
            self.scroll_to_offset(keep)
            self.queue_save()
        return True

    # ---------- remembering where you left off ----------

    def queue_save(self, *args):
        if self._save_id:
            GLib.source_remove(self._save_id)
        self._save_id = GLib.timeout_add(1000, self.save)

    def save(self):
        self._save_id = None
        if self.current_file:
            w, h = self.get_size()
            save_state({
                "chapter": os.path.relpath(self.current_file, self.root),
                "offset": self.top_offset(),
                "font_size": self.font_size,
                "window": [w, h],
                "maximized": self.is_maximized(),
            })
        return False

    def on_close(self, *args):
        if self._save_id:
            GLib.source_remove(self._save_id)
        self.save()
        return False


def find_bible_dir():
    if len(sys.argv) > 1:
        root = os.path.abspath(os.path.expanduser(sys.argv[1]))
        return root if os.path.isdir(root) else None, [root]
    seen = []
    for d in DEFAULT_DIRS:
        if d not in seen:
            seen.append(d)
            if os.path.isdir(d):
                return d, seen
    return None, seen


def main():
    root, tried = find_bible_dir()
    if root is None:
        dlg = Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR,
                                buttons=Gtk.ButtonsType.OK,
                                text="Bible folder not found")
        dlg.format_secondary_text("Looked in:\n" + "\n".join(tried) +
                                  "\n\nPut the bible folder in one of these places, "
                                  "or pass its path as an argument.")
        dlg.run()
        sys.exit(1)
    win = BibleReader(root)
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()

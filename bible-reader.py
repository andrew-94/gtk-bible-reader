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
The sun/moon switch in the title bar slides between light and dark mode.
Double-click a word, then right-click it, to search Google (in Firefox) for
"meaning of word <word> in <Book Chapter:Verse>".
The last chapter, scroll position, text size and window size are remembered
in ~/.config/bible-reader/state.json.
"""
import json
import math
import os
import re
import subprocess
import sys
import urllib.parse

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
HEADING_SCALES = [1.8, 1.5, 1.3, 1.15, 1.05, 1.0]   # text size of h1 ... h6
HEADING_GAP = 12             # px between a heading and a heading right under it
SIDEBAR_WIDTH = 155
STATE_FILE = os.path.join(GLib.get_user_config_dir(), "bible-reader", "state.json")
BROWSER = "firefox"          # used for the right-click "Look up" search
TITLEBAR_HEIGHT = 32         # px; raise or lower to match your other windows
THEMES = {
    "light": {"TEXT_COLOR": "#586e75", "BACKGROUND_COLOR": "#fdf6e3"},
    "dark":  {"TEXT_COLOR": "#93a1a1", "BACKGROUND_COLOR": "#002b36"},
}
SWITCH_TRACK_COLOR = "#a3a3a3"     # the empty half of the light/dark switch
SWITCH_IDLE_ICON = "#666666"       # icon on the empty half


def theme_css(name):
    t = THEMES[name]
    return f"""
#reader, #reader text {{
    background-color: {t["BACKGROUND_COLOR"]};
    color: {t["TEXT_COLOR"]};
}}
{COMPACT_TITLEBAR_CSS}
""".encode()


# Keep the title bar as thin as a normal window title bar
COMPACT_TITLEBAR_CSS = f"""
headerbar.compact {{
    min-height: {TITLEBAR_HEIGHT}px;
    padding-top: 0;
    padding-bottom: 0;
}}
headerbar.compact .title {{
    font-weight: normal;
}}
headerbar.compact button.titlebutton {{
    min-height: 0;
    min-width: 0;
    padding: 3px;
    margin-top: 0;
    margin-bottom: 0;
}}
"""


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def mix(a, b, p):
    return tuple(x + (y - x) * p for x, y in zip(a, b))


class ThemeSwitch(Gtk.DrawingArea):
    """Sliding two-half switch: sun (light) on the left, moon (dark) on the right."""

    WIDTH, HEIGHT, PAD = 46, 20, 2
    DURATION = 0.18                     # seconds for the knob to slide

    def __init__(self, dark, on_change):
        super().__init__()
        self.dark = dark
        self.pos = 1.0 if dark else 0.0     # 0 = knob on sun side, 1 = moon side
        self.on_change = on_change
        self._anim = None
        self.set_size_request(self.WIDTH, self.HEIGHT)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK |
                        Gdk.EventMask.ENTER_NOTIFY_MASK)
        self.connect("draw", self.on_draw)
        self.connect("button-press-event", self.on_click)
        self.connect("realize", lambda w: w.get_window().set_cursor(
            Gdk.Cursor.new_from_name(w.get_display(), "pointer")))
        self.update_tooltip()

    def update_tooltip(self):
        self.set_tooltip_text("Switch to light mode" if self.dark else "Switch to dark mode")

    def on_click(self, widget, event):
        if event.button != 1 or event.type != Gdk.EventType.BUTTON_PRESS:
            return False
        self.dark = not self.dark
        self.update_tooltip()
        start, target = self.pos, (1.0 if self.dark else 0.0)
        t0 = None

        def tick(widget, clock):
            nonlocal t0
            now = clock.get_frame_time() / 1e6
            if t0 is None:
                t0 = now
            k = min(1.0, (now - t0) / self.DURATION)
            k = 1 - (1 - k) ** 3                    # ease-out
            self.pos = start + (target - start) * k
            self.queue_draw()
            if k >= 1.0:
                self._anim = None
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        if self._anim:
            self.remove_tick_callback(self._anim)
        self._anim = self.add_tick_callback(tick)
        self.on_change(self.dark)
        return True

    @staticmethod
    def rounded(cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

    def on_draw(self, widget, cr):
        W, H, P = self.WIDTH, self.HEIGHT, self.PAD
        light, dark = THEMES["light"], THEMES["dark"]
        p = self.pos

        # track
        cr.set_source_rgb(*hex_rgb(SWITCH_TRACK_COLOR))
        self.rounded(cr, 0, 0, W, H, H / 2)
        cr.fill()

        # knob: covers one half, colored like the mode it sits on
        kw, kh = W / 2 - P, H - 2 * P
        kx = P + (W / 2 - P) * p
        cr.set_source_rgb(*mix(hex_rgb(light["BACKGROUND_COLOR"]),
                               hex_rgb(dark["BACKGROUND_COLOR"]), p))
        self.rounded(cr, kx, P, kw, kh, kh / 2)
        cr.fill()

        idle = hex_rgb(SWITCH_IDLE_ICON)
        cy = H / 2
        s = H / 28                              # icons were designed at 28 px tall

        # sun (left half)
        cx = W / 4 + P / 2
        cr.set_source_rgb(*mix(hex_rgb(light["TEXT_COLOR"]), idle, p))
        cr.arc(cx, cy, 3.6 * s, 0, 2 * math.pi)
        cr.fill()
        cr.set_line_width(1.5 * s)
        cr.set_line_cap(1)                      # round line caps
        for i in range(8):
            a = i * math.pi / 4
            cr.move_to(cx + 5.6 * s * math.cos(a), cy + 5.6 * s * math.sin(a))
            cr.line_to(cx + 7.6 * s * math.cos(a), cy + 7.6 * s * math.sin(a))
        cr.stroke()

        # moon (right half): a circle with an offset circle cut out
        cx = 3 * W / 4 - P / 2
        cr.push_group()
        cr.set_source_rgb(*mix(idle, hex_rgb(dark["TEXT_COLOR"]), p))
        cr.arc(cx, cy, 6.5 * s, 0, 2 * math.pi)
        cr.fill()
        cr.set_operator(0)                      # clear: cut the moon shape
        cr.arc(cx + 3.6 * s, cy - 2.6 * s, 5.4 * s, 0, 2 * math.pi)
        cr.fill()
        cr.pop_group_to_source()
        cr.paint()
        return True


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
        self.current_ref = ""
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

        # Reader colors (light/dark), applied regardless of the system theme
        self.theme = state.get("theme") if state.get("theme") in THEMES else "light"
        self.css_provider = Gtk.CssProvider()
        self.css_provider.load_from_data(theme_css(self.theme))
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), self.css_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        # Title bar with the light/dark switch built in (like browser tabs)
        header = Gtk.HeaderBar()
        header.set_show_close_button(True)       # keeps minimize/maximize/close
        # use the theme's thin title-bar style, not the tall toolbar style
        header.get_style_context().add_class("default-decoration")
        header.get_style_context().add_class("compact")
        header.set_has_subtitle(False)           # don't reserve a 2nd line of height
        header.set_title("Bible")
        self.theme_switch = ThemeSwitch(self.theme == "dark", self.on_theme_changed)
        self.theme_switch.set_valign(Gtk.Align.CENTER)
        header.pack_start(self.theme_switch)
        self.set_titlebar(header)
        self.header = header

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
        self.view.connect("populate-popup", self.on_populate_popup)

        self.buf = self.view.get_buffer()
        # one tag per markdown heading level: h1 (#) ... h6 (######)
        for level, scale in enumerate(HEADING_SCALES, start=1):
            self.buf.create_tag(f"h{level}", weight=Pango.Weight.BOLD, scale=scale,
                                pixels_above_lines=0 if level == 1 else 12,
                                pixels_below_lines=18 if level <= 2 else 10)
        # used when one heading sits directly under another (created after the
        # h-tags so they take priority over the h-tags' spacing)
        self.buf.create_tag("tight_below", pixels_below_lines=HEADING_GAP)
        self.buf.create_tag("tight_above", pixels_above_lines=0)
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
        self.current_ref = f"{book} {self.store[it][0].split()[-1]}"   # e.g. "John 3"
        self.render(text)
        self.set_title(f"{self.current_ref} — Bible")    # GTK copies this into the title bar

    def render(self, text):
        buf = self.buf
        buf.set_text("")
        prev_heading = None             # start offset of the line just added, if a heading
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            end = buf.get_end_iter
            m = re.match(r"^(#{1,6})\s+(.*)", line)
            if m:
                level = len(m.group(1))             # number of #'s = heading level
                start = buf.get_char_count()
                tags = [f"h{level}"]
                if prev_heading is not None:
                    # heading right under a heading: close up the gap between them
                    buf.apply_tag_by_name("tight_below",
                                          buf.get_iter_at_offset(prev_heading),
                                          buf.get_iter_at_offset(start))
                    tags.append("tight_above")
                buf.insert_with_tags_by_name(end(), m.group(2) + "\n", *tags)
                prev_heading = start
                continue
            prev_heading = None
            m = re.match(r"^(\d+)\.\s+(.*)", line)
            if m:
                buf.insert_with_tags_by_name(end(), m.group(1) + "  ", "verse", "vnum")
                buf.insert_with_tags_by_name(end(), m.group(2) + "\n", "verse")
            else:
                buf.insert_with_tags_by_name(end(), line + "\n", "verse")
        buf.place_cursor(buf.get_start_iter())

    # ---------- light / dark mode ----------

    def on_theme_changed(self, dark):
        self.theme = "dark" if dark else "light"
        self.css_provider.load_from_data(theme_css(self.theme))
        self.queue_save()

    # ---------- right-click "look up meaning" ----------

    def verse_at(self, it):
        """Verse number of the line containing iter `it`, or None (e.g. heading)."""
        start = it.copy()
        start.set_line_offset(0)
        end = start.copy()
        end.forward_to_line_end()
        m = re.match(r"^(\d+)\s", self.buf.get_text(start, end, False))
        return m.group(1) if m else None

    def on_populate_popup(self, view, popup):
        if not isinstance(popup, Gtk.Menu):
            return
        bounds = self.buf.get_selection_bounds()
        if not bounds:
            return
        start, end = bounds
        word = " ".join(self.buf.get_text(start, end, False).split())
        word = word.strip(".,;:!?\"'()[]—–-‘’“”")
        if not word or len(word) > 60:
            return
        ref = self.current_ref
        verse = self.verse_at(start)
        if verse:
            ref = f"{ref}:{verse}"                 # e.g. "John 3:16"
        query = f"meaning of word {word} in {ref}"

        item = Gtk.MenuItem(label=f'Look up "{word}" in {ref}')
        item.connect("activate", lambda _i: self.search_web(query))
        popup.prepend(Gtk.SeparatorMenuItem())
        popup.prepend(item)
        popup.show_all()

    def search_web(self, query):
        url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)
        try:
            subprocess.Popen([BROWSER, url], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            # Firefox not found: fall back to the default browser
            Gtk.show_uri_on_window(self, url, Gdk.CURRENT_TIME)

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
                "theme": self.theme,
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

"""Bulle flottante de la dictée : fenêtre éphémère, sans jamais voler le focus.

Sous GNOME/Wayland, une notification est invisible dès que « Ne pas déranger »
est actif (`org.gnome.desktop.notifications show-banners = false`). Cette
fenêtre passe par XWayland en type `POPUP` : le compositeur ne la gère pas,
elle ne reçoit donc ni le focus clavier ni l'activation, et l'insertion du
texte dicté dans le champ visé reste intacte.

Protocole : une ligne JSON par mise à jour sur l'entrée standard.
    {"title": "🎤 Dictée en cours", "body": "Parlez…", "timeout_ms": 12000}
    {"close": true}
Fermer l'entrée standard ferme la fenêtre.
"""

from __future__ import annotations

import json
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

#: Marge par rapport au bord choisi (barre du haut GNOME comprise en mode haut).
TOP_MARGIN = 56
BOTTOM_MARGIN = 72
#: Largeur maximale avant retour à la ligne.
MAX_WIDTH = 460
#: Durée d'affichage par défaut.
DEFAULT_TIMEOUT_MS = 20000

CSS = b"""
.bubble {
    background-color: rgba(22, 23, 28, 0.95);
    border-radius: 18px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    padding: 12px 20px;
}
.title { color: #ffffff; font-size: 15px; font-weight: 600; }
.body { color: rgba(255, 255, 255, 0.80); font-size: 13px; }
"""


class BubbleWindow(Gtk.Window):
    """Fenêtre POPUP non décorée, positionnée en haut de l'écran actif."""

    def __init__(self, anchor: str = "bottom", screen: str = "primary") -> None:
        super().__init__(type=Gtk.WindowType.POPUP)
        self.anchor = anchor
        self.screen = screen
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)
        self.set_app_paintable(True)

        screen = self.get_screen()
        if screen is not None:
            visual = screen.get_rgba_visual()
            if visual is not None:
                self.set_visual(visual)

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        frame = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        frame.get_style_context().add_class("bubble")

        self.icon = Gtk.Image.new_from_icon_name("audio-input-microphone-symbolic", Gtk.IconSize.DIALOG)
        self.icon.set_pixel_size(30)
        frame.pack_start(self.icon, False, False, 0)

        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.title_label = Gtk.Label(label="🎤 Dictée en cours")
        self.title_label.get_style_context().add_class("title")
        self.title_label.set_xalign(0.0)
        self.title_label.set_ellipsize(3)  # Pango.EllipsizeMode.END
        self.title_label.set_max_width_chars(46)
        self.body_label = Gtk.Label(label="")
        self.body_label.get_style_context().add_class("body")
        self.body_label.set_xalign(0.0)
        self.body_label.set_line_wrap(True)
        self.body_label.set_max_width_chars(52)
        column.pack_start(self.title_label, False, False, 0)
        column.pack_start(self.body_label, False, False, 0)
        frame.pack_start(column, True, True, 0)

        self.add(frame)
        self._timeout_id = 0
        self._position: tuple[int, int] | None = None
        self.connect("size-allocate", self._on_size_allocate)
        self.show_all()

    # --- positionnement ---------------------------------------------------
    def _monitor(self):
        """Écran cible : le principal par défaut, sinon celui de la souris."""
        display = Gdk.Display.get_default()
        if display is None:
            return None
        if self.screen == "pointer":
            pointer = display.get_default_seat().get_pointer()
            _screen, x, y = pointer.get_position()
            return display.get_monitor_at_point(x, y)
        primary = display.get_primary_monitor()
        return primary if primary is not None else display.get_monitor(0)

    def _on_size_allocate(self, _window, allocation) -> None:
        """Recentrage à chaque changement de taille (le texte évolue en direct)."""
        monitor = self._monitor()
        if monitor is not None:
            area = monitor.get_workarea()
            origin_x, origin_y, width, height = area.x, area.y, area.width, area.height
        else:
            origin_x, origin_y, width, height = 0, 0, 1920, 1080
        target_x = origin_x + max(0, (width - allocation.width) // 2)
        if self.anchor == "top":
            target_y = origin_y + TOP_MARGIN
        else:  # bas de l'écran, au-dessus de la zone des notifications
            target_y = origin_y + max(0, height - allocation.height - BOTTOM_MARGIN)
        if self._position != (target_x, target_y):
            self._position = (target_x, target_y)
            self.move(target_x, target_y)

    # --- mise à jour ------------------------------------------------------
    def apply(self, title: str = "", body: str = "", timeout_ms: int = DEFAULT_TIMEOUT_MS) -> None:
        if title:
            self.title_label.set_text(title)
        if body is not None:
            self.body_label.set_text(body)
            self.body_label.set_visible(bool(body))
        if self._timeout_id:
            GLib.source_remove(self._timeout_id)
            self._timeout_id = 0
        if timeout_ms > 0:
            self._timeout_id = GLib.timeout_add(timeout_ms, self._expire)

    def _expire(self) -> bool:
        self._timeout_id = 0
        Gtk.main_quit()
        return False


def _on_stdin(_channel, _condition, window: BubbleWindow) -> bool:
    line = sys.stdin.readline()
    if not line:
        Gtk.main_quit()
        return False
    try:
        message = json.loads(line)
    except json.JSONDecodeError:
        return True
    if message.get("close"):
        Gtk.main_quit()
        return False
    window.apply(
        title=str(message.get("title", "")),
        body=str(message.get("body", "")),
        timeout_ms=int(message.get("timeout_ms", DEFAULT_TIMEOUT_MS)),
    )
    return True


def main(argv: list[str] | None = None) -> int:
    arguments = list(argv if argv is not None else sys.argv[1:])
    anchor = "bottom"
    screen = "primary"
    for index, argument in enumerate(arguments):
        if argument == "--anchor" and index + 1 < len(arguments):
            anchor = "top" if arguments[index + 1].lower() == "top" else "bottom"
        if argument == "--screen" and index + 1 < len(arguments):
            screen = "pointer" if arguments[index + 1].lower() == "pointer" else "primary"
    window = BubbleWindow(anchor=anchor, screen=screen)
    channel = GLib.IOChannel.unix_new(sys.stdin.fileno())
    GLib.io_add_watch(
        channel,
        GLib.PRIORITY_DEFAULT,
        GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
        _on_stdin,
        window,
    )
    Gtk.main()
    window.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Playful 60fps Cairo fireworks overlay for the About dialog easter egg."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("GLib", "2.0")
    from gi.repository import GLib, Gtk
except (ImportError, ValueError):  # pragma: no cover - headless CI without GTK
    GLib = None  # type: ignore[assignment]
    Gtk = None  # type: ignore[assignment]

EASTER_EGG_CLICKS = 5

EASTER_EGG_MESSAGE = "All Glory to the Hypnotoad"
EASTER_EGG_MESSAGES: tuple[str, ...] = (EASTER_EGG_MESSAGE,)

_PALETTE: tuple[tuple[float, float, float], ...] = (
    (1.00, 0.84, 0.24),  # gold
    (0.22, 0.78, 1.00),  # sky cyan
    (1.00, 0.36, 0.56),  # coral pink
    (0.45, 0.94, 0.56),  # mint green
    (0.76, 0.48, 1.00),  # violet
    (1.00, 0.58, 0.20),  # tangerine
)


@dataclass
class FireworkParticle:
    """Single animated spark inside a firework burst."""

    x: float
    y: float
    vx: float
    vy: float
    r: float
    g: float
    b: float
    life: float
    max_life: float
    size: float
    trail: list[tuple[float, float]] = field(default_factory=list)

    def step(self, dt: float) -> bool:
        """Advance physics by dt seconds; returns True while alive."""
        self.trail.append((self.x, self.y))
        if len(self.trail) > 5:
            self.trail.pop(0)

        drag = 0.965 ** (dt * 60.0)
        self.vx *= drag
        self.vy = self.vy * drag + 260.0 * dt
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.life -= dt
        return self.life > 0.0


def spawn_burst_particles(
    cx: float,
    cy: float,
    count: int = 38,
    rng: random.Random | None = None,
) -> list[FireworkParticle]:
    """Create a radial firework burst of particles centered at (cx, cy)."""
    rand = rng or random
    base_color = rand.choice(_PALETTE)
    accent_color = rand.choice(_PALETTE)
    particles: list[FireworkParticle] = []

    for idx in range(count):
        angle = (2.0 * math.pi * idx / count) + rand.uniform(-0.14, 0.14)
        speed = rand.uniform(95.0, 265.0)
        r, g, b = base_color if idx % 3 else accent_color
        max_life = rand.uniform(0.75, 1.35)
        particles.append(
            FireworkParticle(
                x=cx,
                y=cy,
                vx=math.cos(angle) * speed,
                vy=math.sin(angle) * speed - 45.0,
                r=r,
                g=g,
                b=b,
                life=max_life,
                max_life=max_life,
                size=rand.uniform(2.2, 4.2),
            )
        )
    return particles


class ClickEasterEggCounter:
    """Tracks repeated clicks and returns a funny message on every Nth click."""

    def __init__(self, threshold: int = EASTER_EGG_CLICKS) -> None:
        self.threshold = max(1, threshold)
        self._clicks = 0
        self._triggers = 0

    def record_click(self) -> str | None:
        self._clicks += 1
        if self._clicks >= self.threshold:
            self._clicks = 0
            msg = EASTER_EGG_MESSAGES[self._triggers % len(EASTER_EGG_MESSAGES)]
            self._triggers += 1
            return msg
        return None


_DrawingAreaBase = Gtk.DrawingArea if Gtk is not None else object


class FireworksOverlay(_DrawingAreaBase):
    """Click-through GTK 4 DrawingArea that renders animated firework bursts."""

    def __init__(self) -> None:
        super().__init__()
        self.set_can_target(False)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_draw_func(self._on_draw)

        self._particles: list[FireworkParticle] = []
        self._tick_source_id: int | None = None
        self._pending_burst_ids: list[int] = []
        self._stopped = False

    def launch_show(self) -> None:
        """Launch a multi-burst firework show across the overlay."""
        if self._stopped:
            return

        width = max(self.get_width(), 360)
        height = max(self.get_height(), 420)

        # First burst directly around the app icon near the top-center
        self._add_burst(width * 0.50, min(115.0, height * 0.25), count=44)

        # Staggered celebratory bursts
        staggered = (
            (220, width * 0.26, height * 0.34, 34),
            (460, width * 0.74, height * 0.30, 34),
            (720, width * 0.52, height * 0.48, 40),
        )
        for delay_ms, bx, by, count in staggered:
            src_id = GLib.timeout_add(
                delay_ms,
                self._fire_scheduled_burst,
                bx,
                by,
                count,
            )
            self._pending_burst_ids.append(src_id)

    def _fire_scheduled_burst(self, x: float, y: float, count: int) -> bool:
        if not self._stopped:
            self._add_burst(x, y, count=count)
        return False

    def _add_burst(self, cx: float, cy: float, count: int = 38) -> None:
        self._particles.extend(spawn_burst_particles(cx, cy, count=count))
        self._ensure_ticking()
        self.queue_draw()

    def _ensure_ticking(self) -> None:
        if self._tick_source_id is None and not self._stopped:
            self._tick_source_id = GLib.timeout_add(16, self._on_tick)

    def _on_tick(self) -> bool:
        if self._stopped:
            self._tick_source_id = None
            return False

        dt = 1.0 / 60.0
        self._particles = [p for p in self._particles if p.step(dt)]
        self.queue_draw()

        if not self._particles:
            self._tick_source_id = None
            return False
        return True

    def _on_draw(
        self,
        _area: Gtk.DrawingArea,
        cr: object,
        _width: int,
        _height: int,
    ) -> None:
        if not self._particles:
            return

        for p in self._particles:
            alpha = max(0.0, min(1.0, p.life / p.max_life))

            # Glowing spark trail
            if len(p.trail) >= 2:
                cr.set_line_width(max(1.0, p.size * 0.55))
                for idx in range(1, len(p.trail)):
                    t_alpha = alpha * (idx / len(p.trail)) * 0.45
                    cr.set_source_rgba(p.r, p.g, p.b, t_alpha)
                    x0, y0 = p.trail[idx - 1]
                    x1, y1 = p.trail[idx]
                    cr.move_to(x0, y0)
                    cr.line_to(x1, y1)
                    cr.stroke()

            # Soft outer halo
            cr.set_source_rgba(p.r, p.g, p.b, alpha * 0.30)
            cr.arc(p.x, p.y, p.size * 2.1, 0.0, 2.0 * math.pi)
            cr.fill()

            # Bright inner core
            cr.set_source_rgba(p.r, p.g, p.b, alpha)
            cr.arc(p.x, p.y, p.size, 0.0, 2.0 * math.pi)
            cr.fill()

            # Hot white center twinkle
            if alpha > 0.45:
                cr.set_source_rgba(1.0, 1.0, 1.0, alpha * 0.85)
                cr.arc(p.x, p.y, p.size * 0.45, 0.0, 2.0 * math.pi)
                cr.fill()

    def stop(self) -> None:
        """Stop animation timers cleanly when the dialog closes."""
        self._stopped = True
        if self._tick_source_id is not None:
            GLib.source_remove(self._tick_source_id)
            self._tick_source_id = None
        for src_id in self._pending_burst_ids:
            try:
                GLib.source_remove(src_id)
            except Exception:
                pass
        self._pending_burst_ids.clear()
        self._particles.clear()

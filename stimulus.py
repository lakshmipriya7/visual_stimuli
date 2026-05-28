#!/usr/bin/env python3
"""
stimulus.py — Visual Stimulus: Three Vertical Stripes
======================================================

Displays a psychophysics stimulus consisting of three monochrome vertical
stripes on a configurable monitor:

    [S1] ---- d1 ---- [S2] ---- d2 ---- [S3]
    left               centre            right

- S2 (centre) flickers at a configurable temporal frequency.
- S1 and S3 (flankers) are static stripes with configurable contrast and width.
- All spatial parameters are in degrees of visual angle.
- An optional sweep mode animates d1 and d2 over time.
- A sync square on the stimulus monitor flickers with S2 for camera-based
  frame timing verification.

Timing model
------------
The display renders at display_hz (e.g. 60 Hz) but the stimulus state
updates at stimulus_hz (e.g. 10 Hz). Each stimulus tick is held for
display_hz / stimulus_hz consecutive frames (sample-and-hold).
Maximum representable flicker = stimulus_hz / 2 (Nyquist).

Keyboard controls (stimulus window)
------------------------------------
    SPACE     Toggle S2 flickering on / off (sync square follows)
    TAB       Switch flicker mode: square <-> sine
    UP / DOWN Increase / decrease flicker frequency by 0.5 Hz
    ESC       Quit

Usage
-----
    python stimulus.py [path/to/config.yaml]
    python stimulus.py --list-monitors
"""

import csv
import math
import os
import sys
import time
import tkinter as tk
from datetime import datetime

import pygame
import yaml


# ─────────────────────────────────────────────────────────────────
# Spatial utilities
# ─────────────────────────────────────────────────────────────────

def deg_to_px(deg: float, dist_cm: float,
              screen_w_cm: float, screen_w_px: int) -> int:
    """Convert a width in degrees of visual angle to pixels.

    Uses the exact trigonometric formula (no small-angle approximation):

        size_cm = 2 * dist_cm * tan(|deg| / 2)

    The sign of deg is preserved so that negative values (overlap)
    propagate correctly through geometry calculations.

    Parameters
    ----------
    deg : float
        Width in degrees of visual angle. Positive = gap / width;
        negative = overlap (flanker extends into S2).
    dist_cm : float
        Eye-to-screen viewing distance in centimetres.
    screen_w_cm : float
        Physical width of the active screen area in centimetres.
    screen_w_px : int
        Horizontal resolution of the screen in pixels.

    Returns
    -------
    int
        Signed pixel count corresponding to deg.
    """
    size_cm = 2.0 * dist_cm * math.tan(math.radians(abs(deg) / 2.0))
    px_per_cm = screen_w_px / screen_w_cm
    signed = math.copysign(max(0, round(size_cm * px_per_cm)), deg)
    return int(signed)


def clamp01(x: float) -> float:
    """Clamp a float to the closed interval [0, 1].

    Parameters
    ----------
    x : float
        Input value.

    Returns
    -------
    float
        x clamped to [0, 1].
    """
    return max(0.0, min(1.0, x))


def lum_to_u8(lum: float, gamma: float = 1.0) -> int:
    """Convert a linear luminance value to an 8-bit integer with optional
    gamma correction.

    Transfer function: out = in ^ (1 / gamma).
    Set gamma=1.0 to skip correction (linear passthrough).

    Parameters
    ----------
    lum : float
        Linear luminance in [0, 1]. Values outside this range are clamped.
    gamma : float, optional
        Display gamma. Typical values: 1.0 (no correction), 2.2 (sRGB).

    Returns
    -------
    int
        Integer in [0, 255].
    """
    lum = clamp01(lum)
    corrected = lum ** (1.0 / gamma) if gamma != 1.0 else lum
    return int(round(corrected * 255))


def gray(lum: float, gamma: float = 1.0) -> tuple:
    """Return a monochrome (R, G, B) tuple for a given luminance.

    Parameters
    ----------
    lum : float
        Linear luminance in [0, 1].
    gamma : float, optional
        Display gamma passed to lum_to_u8. Default 1.0.

    Returns
    -------
    tuple[int, int, int]
        (R, G, B) with R == G == B in [0, 255].
    """
    v = lum_to_u8(lum, gamma)
    return (v, v, v)


# ─────────────────────────────────────────────────────────────────
# Luminance models
# ─────────────────────────────────────────────────────────────────

def s2_luminance(tick_time_s: float, bg: float, contrast: float,
                 mode: str, hz: float) -> float:
    """Compute S2 luminance at a given tick time using Michelson contrast.

    Oscillates around bg with half-amplitude = min(C*bg, 1-bg, bg),
    ensuring the result stays in [0, 1] without clipping.

    Parameters
    ----------
    tick_time_s : float
        Seconds since stimulus start at the tick boundary.
    bg : float
        Background luminance [0, 1] — used as the oscillation mean.
    contrast : float
        Michelson contrast [0, 1].
    mode : str
        "square" — hard on/off alternation. "sine" — smooth modulation.
    hz : float
        Temporal frequency in Hz. Must be <= stimulus_hz / 2 (Nyquist).

    Returns
    -------
    float
        Luminance value in [0, 1] for this tick.
    """
    half_amp = min(contrast * bg, 1.0 - bg, bg)
    if mode == "square":
        return bg + half_amp if (tick_time_s * hz) % 1.0 < 0.5 else bg - half_amp
    elif mode == "sine":
        return bg + half_amp * math.sin(2.0 * math.pi * hz * tick_time_s)
    return bg


def flanker_luminance(bg: float, contrast: float, polarity: str) -> float:
    """Compute the fixed luminance of a static flanker stripe (S1 or S3).

    Parameters
    ----------
    bg : float
        Background luminance [0, 1].
    contrast : float
        Michelson contrast [0, 1].
    polarity : str
        "bright" — stripe lighter than background.
        "dark"   — stripe darker than background.

    Returns
    -------
    float
        Fixed luminance in [0, 1].
    """
    half_amp = min(contrast * bg, 1.0 - bg, bg)
    if polarity == "bright":
        return bg + half_amp
    elif polarity == "dark":
        return bg - half_amp
    return bg


def overlap_luminance(l_s2: float, l_flanker: float, bg: float) -> float:
    """Compute luminance in the overlap region (additive superposition).

    Formula: L_overlap = L_S2 + (L_flanker - bg), clamped to [0, 1].
    Preserves S2 flicker in the overlap zone with a DC offset from flanker.

    Parameters
    ----------
    l_s2 : float
        Current S2 luminance [0, 1].
    l_flanker : float
        Fixed flanker luminance [0, 1].
    bg : float
        Background luminance [0, 1].

    Returns
    -------
    float
        Overlap luminance in [0, 1].
    """
    return clamp01(l_s2 + (l_flanker - bg))


# ─────────────────────────────────────────────────────────────────
# Sync square
# ─────────────────────────────────────────────────────────────────

def sync_brightness(tick_time_s: float, mode: str, hz: float) -> float:
    """Compute the sync square brightness at a given tick time.

    Unlike S2, the sync square always swings over the full [0, 1] range
    to maximise the contrast seen by the camera. It uses the same waveform
    and frequency as S2, computed from the same tick_time_s, so they are
    automatically in phase.

    Parameters
    ----------
    tick_time_s : float
        Seconds since stimulus start at the tick boundary.
    mode : str
        "square" — hard 0/1 alternation.
        "sine"   — sinusoidal modulation normalised to [0, 1]:
                   (1 + sin(2pi * hz * t)) / 2.
    hz : float
        Flicker frequency in Hz.

    Returns
    -------
    float
        Brightness in [0, 1]. Multiply by 255 to get the red channel value.

    Notes
    -----
    When S2 flickering is toggled off (SPACE), the caller sets
    sync_bright=0.0 so the square goes dark — this function is only
    called when flickering is active.
    """
    if mode == "square":
        return 1.0 if (tick_time_s * hz) % 1.0 < 0.5 else 0.0
    elif mode == "sine":
        return (1.0 + math.sin(2.0 * math.pi * hz * tick_time_s)) / 2.0
    return 0.0


def build_sync_rect(W: int, H: int, size_px: int,
                    anchor: str, margin_px: int) -> pygame.Rect:
    """Compute the pygame Rect for the sync square.

    The square is placed at a named anchor point on the screen, offset
    inward by margin_px pixels from the nearest edges.

    Parameters
    ----------
    W : int
        Screen width in pixels.
    H : int
        Screen height in pixels.
    size_px : int
        Side length of the square in pixels.
    anchor : str
        Named position. One of:
            "top_left",    "top_center",    "top_right",
            "bottom_left", "bottom_center", "bottom_right",
            "center_left", "center_right".
        Unrecognised values default to "top_center".
    margin_px : int
        Gap in pixels between the square and the nearest screen edges.

    Returns
    -------
    pygame.Rect
        Rect with the correct position and size_px x size_px dimensions.
    """
    s = size_px
    m = margin_px
    positions = {
        # American and British spellings both accepted
        "top_left":       (m,                m),
        "top_center":     (W // 2 - s // 2,  m),
        "top_centre":     (W // 2 - s // 2,  m),
        "top_right":      (W - s - m,        m),
        "bottom_left":    (m,                H - s - m),
        "bottom_center":  (W // 2 - s // 2,  H - s - m),
        "bottom_centre":  (W // 2 - s // 2,  H - s - m),
        "bottom_right":   (W - s - m,        H - s - m),
        "center_left":    (m,                H // 2 - s // 2),
        "centre_left":    (m,                H // 2 - s // 2),
        "center_right":   (W - s - m,        H // 2 - s // 2),
        "centre_right":   (W - s - m,        H // 2 - s // 2),
    }
    if anchor not in positions:
        valid = list(positions.keys())
        print(f"\n  WARNING: sync_square anchor '{anchor}' not recognised.")
        print(f"  Valid options: {valid}")
        print(f"  Defaulting to 'top_center'.\n")
    x, y = positions.get(anchor, positions["top_center"])
    return pygame.Rect(x, y, s, s)


# ─────────────────────────────────────────────────────────────────
# Soft-edge stripe rendering
# ─────────────────────────────────────────────────────────────────

def draw_soft_stripe(surface: "pygame.Surface", rect: "pygame.Rect",
                     stripe_color: tuple, bg_color: tuple,
                     edge_px: int, H: int) -> None:
    """Draw a vertical stripe with linearly blurred edges.

    When edge_px == 0 the stripe is drawn as a hard-edged rectangle
    (equivalent to pygame.draw.rect). When edge_px > 0, the left and
    right edges are replaced with a linear gradient that fades from
    bg_color to stripe_color (and back), giving a soft appearance.

    The gradient is computed by linearly interpolating each RGB channel:

        t = i / edge_px          (0 at the outer edge, 1 at the centre)
        color(t) = bg + t * (stripe - bg)

    The centre of the stripe (between the two gradient zones) is filled
    with a solid rect, so only O(2 * edge_px) line draws are needed
    regardless of stripe width.

    Overlap regions are always rendered with hard edges — the soft-edge
    logic only applies to the main stripe body.

    Parameters
    ----------
    surface : pygame.Surface
        The target display surface.
    rect : pygame.Rect
        Full bounding box of the stripe (including the edge zones).
    stripe_color : tuple[int, int, int]
        RGB colour of the stripe centre.
    bg_color : tuple[int, int, int]
        RGB colour of the background (gradient target).
    edge_px : int
        Width in pixels of each gradient zone. 0 = hard edge.
        Clamped to at most rect.width // 2 so the two edges never overlap.
    H : int
        Screen height in pixels (stripes span the full height).

    Notes
    -----
    For a Gaussian profile instead of linear, replace the interpolation
    with: t = 1 - exp(-0.5 * ((edge_px - i) / (edge_px / 3)) ** 2)
    """
    if edge_px <= 0:
        pygame.draw.rect(surface, stripe_color, rect)
        return

    x0 = rect.left
    w  = rect.width
    # Clamp so left and right gradient zones never overlap
    edge_px = min(edge_px, w // 2)

    sr, sg, sb = stripe_color
    br, bg_, bb = bg_color

    for i in range(edge_px):
        t = i / edge_px                       # 0 = background side, 1 = centre
        r = int(br + t * (sr - br))
        g = int(bg_ + t * (sg - bg_))
        b = int(bb + t * (sb - bb))
        col = (r, g, b)
        pygame.draw.line(surface, col, (x0 + i,         0), (x0 + i,         H - 1))
        pygame.draw.line(surface, col, (x0 + w - 1 - i, 0), (x0 + w - 1 - i, H - 1))

    # Solid centre
    centre_w = w - 2 * edge_px
    if centre_w > 0:
        pygame.draw.rect(surface, stripe_color,
                         pygame.Rect(x0 + edge_px, 0, centre_w, H))


# ─────────────────────────────────────────────────────────────────
# Sweep
# ─────────────────────────────────────────────────────────────────

def sweep_value(t: float, start: float, end: float,
                period_s: float, mode: str = "cosine") -> float:
    """Animate a scalar value between start and end over time.

    One full in-out cycle of duration period_s: start → end (first half),
    end → start (second half).

    Parameters
    ----------
    t : float
        Current time in seconds.
    start : float
        Value at the beginning and end of each cycle.
    end : float
        Value at the midpoint of each cycle.
    period_s : float
        Duration of one complete in-out cycle in seconds.
    mode : str, optional
        "cosine"   — smooth sinusoidal easing (default).
        "triangle" — linear, constant speed.

    Returns
    -------
    float
        Interpolated value at time t.
    """
    phase = (t % period_s) / period_s
    if mode == "cosine":
        return ((start + end) / 2.0
                + (start - end) / 2.0 * math.cos(2.0 * math.pi * phase))
    elif mode == "triangle":
        if phase < 0.5:
            return start + (end - start) * (phase * 2.0)
        else:
            return end + (start - end) * ((phase - 0.5) * 2.0)
    return start


# ─────────────────────────────────────────────────────────────────
# Logger
# ─────────────────────────────────────────────────────────────────

LOG_COLUMNS = [
    "tick_index", "display_frame",
    "timestamp_s", "wall_clock",
    "event",
    # S2 live state
    "s2_lum", "s2_mode", "s2_hz", "s2_flickering",
    # Sync square
    "sync_bright",
    # Geometry
    "d1_deg", "d2_deg",
    # Fixed S1
    "s1_width_deg", "s1_contrast", "s1_polarity", "s1_lum",
    # Fixed S2
    "s2_width_deg", "s2_contrast", "s2_static_lum",
    # Fixed S3
    "s3_width_deg", "s3_contrast", "s3_polarity", "s3_lum",
    # Session
    "bg_lum", "gamma", "stimulus_hz", "display_hz",
    "monitor_index", "run_duration_s",
]


class StimulusLogger:
    """CSV logger: one row per stimulus tick, flushed immediately on every write.

    Attributes
    ----------
    path : str
        Full path to the log file that was created.

    Parameters
    ----------
    log_dir : str, optional
        Directory for the log file. Created automatically if missing.
    """

    def __init__(self, log_dir: str = "logs"):
        os.makedirs(log_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.path = os.path.join(log_dir, f"stimulus_{stamp}.csv")
        self._fh = open(self.path, "w", newline="")
        self._writer = csv.DictWriter(self._fh, fieldnames=LOG_COLUMNS,
                                      extrasaction="ignore")
        self._writer.writeheader()
        self._fh.flush()
        print(f"  Log → {self.path}")

    def write(self, row: dict):
        """Write one row. Missing columns become empty strings.

        Parameters
        ----------
        row : dict
            Column name → value pairs.
        """
        full = {c: "" for c in LOG_COLUMNS}
        full.update(row)
        self._writer.writerow(full)
        self._fh.flush()

    def close(self):
        """Close the underlying file handle."""
        self._fh.close()


# ─────────────────────────────────────────────────────────────────
# Geometry
# ─────────────────────────────────────────────────────────────────

def build_rects(W: int, H: int,
                s2_w_px: int, s1_w_px: int, s3_w_px: int,
                d1_px: int, d2_px: int):
    """Compute pygame Rects for all stripe regions.

    S2 is centred horizontally. S1 is placed to the left and S3 to the
    right, separated by d1_px and d2_px respectively.

    Positive d → blank gap between stripes.
    Negative d → flanker overlaps S2 by |d| pixels.

    Parameters
    ----------
    W, H : int
        Screen dimensions in pixels.
    s2_w_px, s1_w_px, s3_w_px : int
        Stripe widths in pixels.
    d1_px : int
        Left inter-stripe distance (positive=gap, negative=overlap).
    d2_px : int
        Right inter-stripe distance (positive=gap, negative=overlap).

    Returns
    -------
    tuple
        (s1_rect, s2_rect, s3_rect,
         left_overlap_rect, right_overlap_rect,
         overlap_left_px, overlap_right_px)
    """
    cx      = W // 2
    s2_rect = pygame.Rect(cx - s2_w_px // 2, 0, s2_w_px, H)

    overlap_left  = max(0, -d1_px)
    overlap_right = max(0, -d2_px)

    # Positive d → S1/S3 move away from S2; negative → into S2.
    s1_right = s2_rect.left  - d1_px
    s1_rect  = pygame.Rect(s1_right - s1_w_px, 0, s1_w_px, H)

    s3_left  = s2_rect.right + d2_px
    s3_rect  = pygame.Rect(s3_left, 0, s3_w_px, H)

    lo_rect = pygame.Rect(s2_rect.left, 0, overlap_left, H)
    ro_rect = pygame.Rect(s2_rect.right - overlap_right, 0, overlap_right, H)

    return s1_rect, s2_rect, s3_rect, lo_rect, ro_rect, overlap_left, overlap_right


# ─────────────────────────────────────────────────────────────────
# HUD — tkinter control panel on the primary monitor
# ─────────────────────────────────────────────────────────────────

class HUDWindow:
    """Experimenter control panel in a separate tkinter window on the
    primary monitor. The stimulus pygame window stays completely clean.

    Call update() once per stimulus tick and pump() every display frame.

    Parameters
    ----------
    fixed : dict
        Parameters that do not change during the run.
    log_path : str
        Full path to the current log file, shown in the panel.

    Attributes
    ----------
    closed : bool
        True when the window has been destroyed.
    """

    BG        = "#1e1e1e"
    FG        = "#f0f0f0"
    ACC       = "#ffd700"
    FONT      = ("Consolas", 11)
    FONT_BOLD = ("Consolas", 11, "bold")

    def __init__(self, fixed: dict, log_path: str):
        self.root = tk.Tk()
        self.root.title("Stimulus Control Panel")
        self.root.configure(bg=self.BG)
        self.root.resizable(False, False)
        self.root.geometry("+40+40")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.closed = False

        pad = dict(padx=8, pady=2, sticky="w")

        def section(text, row):
            """Add a gold section-header label spanning both columns."""
            tk.Label(self.root, text=text, bg=self.BG, fg=self.ACC,
                     font=self.FONT_BOLD).grid(
                     row=row, column=0, columnspan=2,
                     padx=8, pady=(8, 2), sticky="w")

        def row_label(label, row):
            """Add a static label + a live StringVar label; return the var."""
            tk.Label(self.root, text=label, bg=self.BG, fg=self.FG,
                     font=self.FONT).grid(row=row, column=0, **pad)
            var = tk.StringVar()
            tk.Label(self.root, textvariable=var, bg=self.BG, fg=self.ACC,
                     font=self.FONT_BOLD, width=28, anchor="w").grid(
                     row=row, column=1, **pad)
            return var

        # ── Session ──────────────────────────────
        section("── Session ──────────────────────────", 0)
        self._elapsed = row_label("Elapsed / Remaining", 1)
        self._tick    = row_label("Tick index", 2)
        self._log     = row_label("Log file", 3)

        # ── S2 ───────────────────────────────────
        section("── S2 (centre, flickering) ──────────", 4)
        self._flicker = row_label("Flickering   [SPACE]", 5)
        self._mode    = row_label("Mode         [TAB]", 6)
        self._hz      = row_label("Frequency    [↑ / ↓]", 7)
        self._s2lum   = row_label("Current luminance", 8)

        # ── Geometry ─────────────────────────────
        section("── Geometry ─────────────────────────", 9)
        self._d1   = row_label("d1 (left gap)", 10)
        self._d2   = row_label("d2 (right gap)", 11)
        self._sync = row_label("Sync square", 12)

        # ── Fixed parameters ─────────────────────
        section("── Fixed Parameters ─────────────────", 13)
        self._bg     = row_label("Background lum", 14)
        self._rates  = row_label("Stim Hz / Display Hz", 15)
        self._mon    = row_label("Stimulus monitor", 16)
        self._s1info = row_label("S1  width / contrast", 17)
        self._s2info = row_label("S2  width / contrast", 18)
        self._s3info = row_label("S3  width / contrast", 19)

        # ── Keyboard reminder ─────────────────────
        section("── Keyboard (stimulus window) ───────", 20)
        for i, txt in enumerate([
            "SPACE  toggle flicker + sync square",
            "TAB    square ↔ sine",
            "↑ / ↓  frequency ±0.5 Hz",
            "ESC    quit",
        ]):
            tk.Label(self.root, text=f"  {txt}", bg=self.BG, fg="#888888",
                     font=self.FONT).grid(
                     row=21 + i, column=0, columnspan=2,
                     padx=8, pady=1, sticky="w")

        tk.Label(self.root, text="", bg=self.BG).grid(row=26, column=0)

        # Populate fixed fields
        self._bg.set(f"{fixed['bg_lum']:.3f}")
        self._rates.set(
            f"{fixed['stimulus_hz']} Hz  /  {fixed['display_hz']} Hz")
        self._mon.set(f"index {fixed['monitor_index']}")
        self._s1info.set(
            f"{fixed['s1_width_deg']}°   contrast {fixed['s1_contrast']}")
        self._s2info.set(
            f"{fixed['s2_width_deg']}°   contrast {fixed['s2_contrast']}")
        self._s3info.set(
            f"{fixed['s3_width_deg']}°   contrast {fixed['s3_contrast']}")
        self._log.set(os.path.basename(log_path))

    def update(self, state: dict, elapsed: float,
               tick_index: int, run_dur_s: float):
        """Refresh all live-value labels. Call once per stimulus tick.

        Parameters
        ----------
        state : dict
            Runtime state: "flickering", "mode", "hz", "s2_lum",
            "d1_deg", "d2_deg", "sync_bright".
        elapsed : float
            Seconds elapsed since stimulus started.
        tick_index : int
            Current tick counter.
        run_dur_s : float
            Total run duration in seconds (0 = infinite).
        """
        if self.closed:
            return
        rem = run_dur_s - elapsed if run_dur_s > 0 else None
        rem_str = f"{rem:.0f}s left" if rem is not None else "∞"
        self._elapsed.set(f"{elapsed:.1f}s  /  {rem_str}")
        self._tick.set(str(tick_index))
        self._flicker.set("ON" if state["flickering"] else "OFF")
        self._mode.set(state["mode"].upper())
        self._hz.set(f"{state['hz']:.1f} Hz")
        self._s2lum.set(f"{state['s2_lum']:.4f}")
        ov1 = "  ← OVERLAP" if state["d1_deg"] < 0 else ""
        self._d1.set(f"{state['d1_deg']:.3f}°{ov1}")
        ov2 = "  ← OVERLAP" if state["d2_deg"] < 0 else ""
        self._d2.set(f"{state['d2_deg']:.3f}°{ov2}")
        bright_pct = int(state["sync_bright"] * 100)
        self._sync.set(
            f"{bright_pct}%  ({'flickering' if state['flickering'] else 'OFF — dark'})")

    def pump(self):
        """Process pending tkinter events without blocking.

        Must be called every display frame to keep the panel responsive.
        """
        if not self.closed:
            try:
                self.root.update()
            except tk.TclError:
                self.closed = True

    def _on_close(self):
        """User clicked the window × button."""
        self.closed = True
        self.root.destroy()

    def close(self):
        """Destroy the window programmatically (called on quit)."""
        if not self.closed:
            self.closed = True
            self.root.destroy()


# ─────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────

def main(config_path: str = "config.yaml") -> None:
    """Load configuration and run the stimulus.

    Validates timing constraints, initialises pygame on the configured
    monitor, opens the tkinter HUD on the primary monitor, and enters
    the render loop. Writes a CSV log row at every stimulus tick and on
    every keyboard event.

    Parameters
    ----------
    config_path : str, optional
        Path to the YAML config file. Default "config.yaml".

    Raises
    ------
    ValueError
        If stimulus_hz does not evenly divide display_hz.
    """
    with open(config_path, "r") as f:
        cfg = yaml.safe_load(f)

    # ── Monitor / timing ─────────────────────
    mon          = cfg["monitor"]
    W            = mon["resolution_x"]
    H            = mon["resolution_y"]
    w_cm         = mon["width_cm"]
    dist_cm      = mon["viewing_distance_cm"]
    fullscreen   = mon.get("fullscreen", False)
    display_hz   = int(mon.get("display_hz", 60))
    stimulus_hz  = int(mon.get("stimulus_hz", 10))
    monitor_idx  = int(mon.get("monitor_index", 0))

    if display_hz % stimulus_hz != 0:
        valid = [display_hz // n for n in range(1, display_hz + 1)
                 if display_hz % n == 0]
        raise ValueError(
            f"stimulus_hz ({stimulus_hz}) must evenly divide "
            f"display_hz ({display_hz}). Valid values: {valid}"
        )
    frames_per_tick = display_hz // stimulus_hz
    tick_duration_s = 1.0 / stimulus_hz

    gamma     = cfg.get("display", {}).get("gamma", 1.0)
    bg_lum    = float(cfg["background"]["luminance"])
    run_dur_s = float(cfg.get("run", {}).get("duration_s", 300))

    # ── S2 ───────────────────────────────────
    s2_cfg        = cfg["s2"]
    s2_w_deg      = float(s2_cfg["width_deg"])
    s2_contrast   = float(s2_cfg["contrast"])
    s2_mode       = str(s2_cfg.get("flicker_mode", "sine"))
    s2_hz         = float(s2_cfg["flicker_hz"])
    s2_flickering = bool(s2_cfg.get("flicker_on_start", True))
    s2_static_lum = float(s2_cfg.get("static_luminance", bg_lum))

    # ── Edge blur ────────────────────────────
    # edge_blur_deg for S2 and flankers: how many degrees wide each
    # gradient zone is. 0.0 = hard edge (default).
    s2_edge_deg = float(s2_cfg.get("edge_blur_deg", 0.0))

    # ── Nyquist check ────────────────────────
    nyquist_hz = stimulus_hz / 2.0
    if s2_hz > nyquist_hz:
        print(
            f"\n  WARNING: flicker_hz ({s2_hz:.2f} Hz) exceeds Nyquist "
            f"({nyquist_hz:.2f} Hz) for stimulus_hz={stimulus_hz} Hz.\n"
            f"  Aliasing would occur — defaulting to {nyquist_hz:.2f} Hz.\n"
            f"  To use a higher rate, increase stimulus_hz "
            f"(must divide {display_hz} evenly).\n"
        )
        s2_hz = nyquist_hz

    # ── Flankers ─────────────────────────────
    fl        = cfg["flankers"]
    symmetric = fl.get("symmetric", True)
    if symmetric:
        s1_w_deg    = float(fl["width_deg"])
        s3_w_deg    = float(fl["width_deg"])
        s1_contrast = float(fl["contrast"])
        s3_contrast = float(fl["contrast"])
        s1_polarity = str(fl.get("polarity", "bright"))
        s3_polarity = str(fl.get("polarity", "bright"))
        d1_deg_base = float(fl["inter_stripe_distance_deg"])
        d2_deg_base = float(fl["inter_stripe_distance_deg"])
    else:
        s1_w_deg    = float(fl["s1"]["width_deg"])
        s3_w_deg    = float(fl["s3"]["width_deg"])
        s1_contrast = float(fl["s1"]["contrast"])
        s3_contrast = float(fl["s3"]["contrast"])
        s1_polarity = str(fl["s1"].get("polarity", "bright"))
        s3_polarity = str(fl["s3"].get("polarity", "bright"))
        d1_deg_base = float(fl["s1"]["distance_deg"])
        d2_deg_base = float(fl["s3"]["distance_deg"])

    s1_lum = flanker_luminance(bg_lum, s1_contrast, s1_polarity)
    s3_lum = flanker_luminance(bg_lum, s3_contrast, s3_polarity)

    if symmetric:
        s1_edge_deg = float(fl.get("edge_blur_deg", 0.0))
        s3_edge_deg = float(fl.get("edge_blur_deg", 0.0))
    else:
        s1_edge_deg = float(fl["s1"].get("edge_blur_deg", 0.0))
        s3_edge_deg = float(fl["s3"].get("edge_blur_deg", 0.0))

    def d2p(deg: float) -> int:
        """Shorthand: convert degrees to pixels for this session's geometry."""
        return deg_to_px(deg, dist_cm, w_cm, W)

    s2_w_px = d2p(s2_w_deg)
    s1_w_px = d2p(s1_w_deg)
    s3_w_px = d2p(s3_w_deg)

    # Convert edge blur from degrees to pixels (always >= 0)
    s2_edge_px = max(0, d2p(s2_edge_deg))  if s2_edge_deg > 0 else 0
    s1_edge_px = max(0, d2p(s1_edge_deg))  if s1_edge_deg > 0 else 0
    s3_edge_px = max(0, d2p(s3_edge_deg))  if s3_edge_deg > 0 else 0

    # ── Sweep ─────────────────────────────────
    sw_cfg       = cfg.get("sweep", {})
    sweep_on     = bool(sw_cfg.get("enabled", False))
    sweep_start  = float(sw_cfg.get("start_deg",  d1_deg_base))
    sweep_end    = float(sw_cfg.get("end_deg",    -1.0))
    sweep_period = float(sw_cfg.get("period_s",   20.0))
    sweep_shape  = str(sw_cfg.get("shape",        "cosine"))

    # ── Sync square ───────────────────────────
    sq_cfg     = cfg.get("sync_square", {})
    sq_enabled = bool(sq_cfg.get("enabled", False))  # default OFF if sync_square section missing
    sq_size_px = int(sq_cfg.get("size_px", 60))
    sq_anchor  = str(sq_cfg.get("anchor", "top_center"))
    sq_margin  = int(sq_cfg.get("margin_px", 10))

    # ── Fixed parameter bundle for logger ─────
    fixed = {
        "s1_width_deg":  s1_w_deg,   "s1_contrast": s1_contrast,
        "s1_polarity":   s1_polarity, "s1_lum": f"{s1_lum:.4f}",
        "s2_width_deg":  s2_w_deg,   "s2_contrast": s2_contrast,
        "s2_static_lum": s2_static_lum,
        "s3_width_deg":  s3_w_deg,   "s3_contrast": s3_contrast,
        "s3_polarity":   s3_polarity, "s3_lum": f"{s3_lum:.4f}",
        "bg_lum": bg_lum,   "gamma": gamma,
        "stimulus_hz":   stimulus_hz, "display_hz": display_hz,
        "monitor_index": monitor_idx,
        "run_duration_s": run_dur_s if run_dur_s > 0 else "infinite",
    }

    # ── Console summary ───────────────────────
    print(f"\n{'─'*55}")
    print(f"  Monitor  : index={monitor_idx} | {W}×{H} | "
          f"{w_cm}cm | {dist_cm}cm dist")
    print(f"  Timing   : display={display_hz}Hz | stimulus={stimulus_hz}Hz "
          f"| {frames_per_tick} frames/tick")
    print(f"  Run      : {run_dur_s:.0f}s" if run_dur_s > 0
          else "  Run      : infinite")
    print(f"  Flicker  : {s2_mode} @ {s2_hz}Hz  (Nyquist max={nyquist_hz}Hz)")
    print(f"  Sweep    : {'ON' if sweep_on else 'OFF'}"
          + (f" | {sweep_start:.1f}° → {sweep_end:.1f}° "
             f"over {sweep_period:.0f}s ({sweep_shape})" if sweep_on else ""))
    print(f"  Sync sq  : {'ON' if sq_enabled else 'OFF'}"
          + (f" | {sq_anchor} | {sq_size_px}px | margin {sq_margin}px"
             if sq_enabled else ""))
    print(f"  1 deg    ≈ {d2p(1.0)} px")
    if sq_enabled:
        _sr = build_sync_rect(W, H, sq_size_px, sq_anchor, sq_margin)
        print(f"  Sync sq  : ON | anchor='{sq_anchor}' | "
              f"rect=({_sr.x}, {_sr.y}, {_sr.w}x{_sr.h}px) | "
              f"window={W}x{H}px")
    any_blur = s2_edge_deg > 0 or s1_edge_deg > 0 or s3_edge_deg > 0
    if any_blur:
        print(f"  Soft edges: S1={s1_edge_px}px  S2={s2_edge_px}px  S3={s3_edge_px}px")
    print(f"{'─'*55}\n")

    # ── Logger ────────────────────────────────
    log_dir = cfg.get("logging", {}).get("log_dir", "logs")
    logger  = StimulusLogger(log_dir=log_dir)

    # ── Pygame ────────────────────────────────
    pygame.init()

    # ── Monitor count check ───────────────────
    n_displays = pygame.display.get_num_displays()
    if monitor_idx >= n_displays:
        print(
            f"\n  WARNING: monitor_index={monitor_idx} requested but only "
            f"{n_displays} display(s) detected.\n"
            f"  Falling back to monitor_index=0 (primary display).\n"
            f"  Connect your secondary monitor and restart, or set\n"
            f"  monitor_index: 0 in your config to suppress this warning.\n"
        )
        monitor_idx = 0

    flags  = pygame.FULLSCREEN if fullscreen else 0
    screen = pygame.display.set_mode((W, H), flags, display=monitor_idx)
    pygame.display.set_caption("Visual Stimulus")
    clock  = pygame.time.Clock()

    bg_color = gray(bg_lum,  gamma)
    s1_color = gray(s1_lum,  gamma)
    s3_color = gray(s3_lum,  gamma)

    # Build sync square rect (static — position doesn't change)
    sq_rect = build_sync_rect(W, H, sq_size_px, sq_anchor, sq_margin)

    # ── Runtime state ─────────────────────────
    state = {
        "mode":        s2_mode,
        "hz":          s2_hz,
        "flickering":  s2_flickering,
        "d1_deg":      d1_deg_base,
        "d2_deg":      d2_deg_base,
        "s2_lum":      s2_static_lum,
        "sync_bright": 0.0,   # sync square brightness [0,1]; 0 = dark
    }

    t0            = time.perf_counter()
    tick_index    = 0
    display_frame = 0
    frame_in_tick = frames_per_tick   # trigger first tick immediately

    def make_log_row(event: str) -> dict:
        """Build a complete log row from current runtime state."""
        t_now   = time.perf_counter()
        elapsed = t_now - t0
        return {
            **fixed,
            "tick_index":    tick_index,
            "display_frame": display_frame,
            "timestamp_s":   f"{elapsed:.4f}",
            "wall_clock":    datetime.now().strftime("%H:%M:%S.%f")[:-3],
            "event":         event,
            "s2_lum":        f"{state['s2_lum']:.4f}",
            "s2_mode":       state["mode"],
            "s2_hz":         f"{state['hz']:.2f}",
            "s2_flickering": state["flickering"],
            "sync_bright":   f"{state['sync_bright']:.4f}",
            "d1_deg":        f"{state['d1_deg']:.4f}",
            "d2_deg":        f"{state['d2_deg']:.4f}",
        }

    # ── HUD ───────────────────────────────────
    hud = HUDWindow(fixed, logger.path)

    # Log START row
    logger.write(make_log_row("START"))

    # ── Render loop ───────────────────────────
    running = True
    while running:
        t_abs   = time.perf_counter()
        elapsed = t_abs - t0

        # ── Auto-quit on run duration ─────────
        if run_dur_s > 0 and elapsed >= run_dur_s:
            logger.write(make_log_row("RUN_END"))
            print(f"\n  Run complete ({run_dur_s:.0f}s). Exiting.")
            running = False
            break

        # ── Keyboard events ───────────────────
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                logger.write(make_log_row("QUIT"))
                running = False

            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    logger.write(make_log_row("QUIT"))
                    running = False

                elif event.key == pygame.K_SPACE:
                    state["flickering"] = not state["flickering"]
                    # Sync square immediately goes dark when flickering stops
                    if not state["flickering"]:
                        state["sync_bright"] = 0.0
                    logger.write(make_log_row("FLICKER_TOGGLE"))
                    print(f"  [{elapsed:.2f}s] Flickering + sync square: "
                          f"{'ON' if state['flickering'] else 'OFF'}")

                elif event.key == pygame.K_TAB:
                    state["mode"] = ("sine" if state["mode"] == "square"
                                     else "square")
                    logger.write(make_log_row("MODE_CHANGE"))
                    print(f"  [{elapsed:.2f}s] Mode: {state['mode']}")

                elif event.key == pygame.K_UP:
                    new_hz = round(state["hz"] + 0.5, 1)
                    if new_hz > nyquist_hz:
                        print(
                            f"  [{elapsed:.2f}s] WARNING: Cannot exceed "
                            f"Nyquist ({nyquist_hz:.1f} Hz) at "
                            f"stimulus_hz={stimulus_hz} Hz. Clamped."
                        )
                        new_hz = nyquist_hz
                    state["hz"] = new_hz
                    logger.write(make_log_row("FREQ_CHANGE"))
                    print(f"  [{elapsed:.2f}s] Hz: {state['hz']:.1f}")

                elif event.key == pygame.K_DOWN:
                    state["hz"] = max(0.5, round(state["hz"] - 0.5, 1))
                    logger.write(make_log_row("FREQ_CHANGE"))
                    print(f"  [{elapsed:.2f}s] Hz: {state['hz']:.1f}")

        # ── Stimulus tick ─────────────────────
        if frame_in_tick >= frames_per_tick:
            frame_in_tick = 0
            tick_time_s   = tick_index * tick_duration_s

            # Update inter-stripe distances
            if sweep_on:
                d = sweep_value(tick_time_s, sweep_start, sweep_end,
                                sweep_period, sweep_shape)
                state["d1_deg"] = d
                state["d2_deg"] = d
            else:
                state["d1_deg"] = d1_deg_base
                state["d2_deg"] = d2_deg_base

            # Update S2 luminance and sync square brightness
            if state["flickering"]:
                state["s2_lum"] = s2_luminance(
                    tick_time_s, bg_lum, s2_contrast,
                    state["mode"], state["hz"])
                # Sync square: same waveform & phase as S2, full [0,1] swing
                state["sync_bright"] = sync_brightness(
                    tick_time_s, state["mode"], state["hz"])
            else:
                state["s2_lum"]      = s2_static_lum
                state["sync_bright"] = 0.0   # dark when S2 not flickering

            if tick_index > 0:
                logger.write(make_log_row("TICK"))

            hud.update(state, elapsed, tick_index, run_dur_s)
            tick_index += 1

        # ── Build pixel geometry ──────────────
        d1_px = d2p(state["d1_deg"])
        d2_px = d2p(state["d2_deg"])

        (s1_rect, s2_rect, s3_rect,
         lo_rect, ro_rect,
         ov_left, ov_right) = build_rects(
             W, H, s2_w_px, s1_w_px, s3_w_px, d1_px, d2_px)

        s2_color = gray(state["s2_lum"], gamma)

        # ── Draw stripes ─────────────────────
        screen.fill(bg_color)
        draw_soft_stripe(screen, s1_rect, s1_color, bg_color, s1_edge_px, H)
        draw_soft_stripe(screen, s3_rect, s3_color, bg_color, s3_edge_px, H)
        draw_soft_stripe(screen, s2_rect, s2_color, bg_color, s2_edge_px, H)

        # ── Overlap regions ──────────────────
        # When edge_blur is active the flanker contribution fades
        # proportionally across the overlap zone:
        #
        #   t = 0 at the outer edge  → pure S2 (no flanker contribution)
        #   t = 1 at the inner edge  → full additive mix (as before)
        #
        # L_overlap(x) = L_S2 + t(x) * (L_flanker - bg)
        #
        # When edge_blur = 0, ov_left == s1_edge_px == 0 so the
        # per-pixel loop is skipped and we fall through to the fast
        # single-rect path, preserving original behaviour exactly.
        if ov_left > 0:
            full_mix = overlap_luminance(state["s2_lum"], s1_lum, bg_lum)
            if s1_edge_px > 0 and ov_left <= s1_edge_px:
                # Overlap is entirely within the blur zone — draw per pixel
                for i in range(ov_left):
                    # t: 0 at outer edge of overlap, 1 at inner (S2 centre side)
                    t = i / s1_edge_px
                    lum = clamp01(state["s2_lum"] + t * (s1_lum - bg_lum))
                    x = lo_rect.left + i
                    pygame.draw.line(screen, gray(lum, gamma),
                                     (x, 0), (x, H - 1))
            else:
                # No blur or overlap larger than blur zone — hard mix
                pygame.draw.rect(screen, gray(full_mix, gamma), lo_rect)

        if ov_right > 0:
            full_mix = overlap_luminance(state["s2_lum"], s3_lum, bg_lum)
            if s3_edge_px > 0 and ov_right <= s3_edge_px:
                # Overlap is entirely within the blur zone — draw per pixel
                for i in range(ov_right):
                    # t: 0 at outer edge (right side), 1 at inner (S2 centre side)
                    t = (ov_right - 1 - i) / s3_edge_px
                    lum = clamp01(state["s2_lum"] + t * (s3_lum - bg_lum))
                    x = ro_rect.left + i
                    pygame.draw.line(screen, gray(lum, gamma),
                                     (x, 0), (x, H - 1))
            else:
                pygame.draw.rect(screen, gray(full_mix, gamma), ro_rect)

        # ── Draw sync square ─────────────────
        # Always drawn on top of everything when enabled.
        # A dim red outline is always visible so you can confirm placement,
        # even when sync_bright=0 (flickering off / dark phase).
        # The bright fill tracks sync_bright [0,1] on the red channel.
        if sq_enabled:
            # Dim outline — always visible when square is enabled
            pygame.draw.rect(screen, (60, 0, 0), sq_rect)
            # Bright fill — shrunk by 2px on each side, tracks flicker
            inner = sq_rect.inflate(-4, -4)
            r = int(state["sync_bright"] * 255)
            pygame.draw.rect(screen, (r, 0, 0), inner)

        # ── Keep HUD responsive ───────────────
        hud.pump()

        pygame.display.flip()
        clock.tick_busy_loop(display_hz)

        display_frame += 1
        frame_in_tick += 1

    hud.close()
    logger.close()
    pygame.quit()
    sys.exit()


# ─────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if "--list-monitors" in sys.argv:
        pygame.init()
        n = pygame.display.get_num_displays()
        print(f"\n  {n} display(s) detected:")
        for i in range(n):
            print(f"    monitor_index: {i}"
                  f"{' ← primary' if i == 0 else ''}")
        print(f"\n  Set monitor_index in config.yaml.\n")
        pygame.quit()
        sys.exit()

    config_path = next(
        (a for a in sys.argv[1:] if not a.startswith("--")),
        "config.yaml"
    )
    main(config_path)

#!/usr/bin/env python3
"""
stimulus.py — Acceptance Angle Monitor
=======================================

Three monochrome vertical stripes:

    [S1] ---- d1 ---- [S2] ---- d2 ---- [S3]

S2 (centre) flickers between min_luminance and max_luminance.
S1 / S3 (flankers) are static with configurable luminance.
All spatial parameters in degrees of visual angle.

Flicker is frame-based (no timing drift):
    frames_per_cycle = round(display_hz / flicker_hz)
    frame counter resets to 0 at each condition start

LUT calibration:
    Optional CSV with input/output columns [0,1].
    Applied to every luminance value before sending to screen.
    Linear interpolation between entries.

Weber contrast logged automatically:
    weber = (L_target - L_background) / L_background

Keyboard controls:
    ENTER / right   next condition
    BACKSPACE / left return to steady state
    SPACE           toggle S2 flicker
    TAB             square <-> sine
    up / down       +/- 1 frame per cycle
    ESC             quit (from either window)

Usage:
    python stimulus.py [config.yaml | experiment.yaml]
    python stimulus.py --list-monitors
"""

import bisect
import csv
import math
import os
import queue
import random
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from datetime import datetime

import pygame
import yaml


# ─────────────────────────────────────────────────────────────────
# Spatial utilities
# ─────────────────────────────────────────────────────────────────

def deg_to_px(deg: float, dist_cm: float,
              screen_w_cm: float, screen_w_px: int) -> int:
    """Convert degrees of visual angle to pixels (signed).

    Parameters
    ----------
    deg : float
        Degrees. Negative = overlap.
    dist_cm : float
        Eye-to-screen distance in cm.
    screen_w_cm : float
        Physical screen width in cm.
    screen_w_px : int
        Horizontal resolution in pixels.

    Returns
    -------
    int
        Signed pixel count.
    """
    size_cm = 2.0 * dist_cm * math.tan(math.radians(abs(deg) / 2.0))
    px_per_cm = screen_w_px / screen_w_cm
    signed = math.copysign(max(0, round(size_cm * px_per_cm)), deg)
    return int(signed)


def clamp01(x: float) -> float:
    """Clamp float to [0, 1]."""
    return max(0.0, min(1.0, x))


# ─────────────────────────────────────────────────────────────────
# LUT calibration
# ─────────────────────────────────────────────────────────────────

def load_lut(csv_path: str):
    """Load a monitor calibration LUT from a CSV file.

    The CSV must have two columns with a header row:
        input,output
        0.000,0.000
        0.010,0.009
        ...
        1.000,1.000

    Both columns are in [0, 1]. input is the requested luminance;
    output is the corrected pixel value to send to the display.

    Parameters
    ----------
    csv_path : str
        Path to the calibration CSV file.

    Returns
    -------
    tuple[list, list]
        (lut_in, lut_out) — sorted input and output value lists.

    Raises
    ------
    FileNotFoundError
        If csv_path does not exist.
    ValueError
        If the CSV cannot be parsed.
    """
    lut_in, lut_out = [], []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            lut_in.append(float(row["input"]))
            lut_out.append(float(row["output"]))
    if len(lut_in) < 2:
        raise ValueError(f"LUT must have at least 2 entries: {csv_path}")
    return lut_in, lut_out


def apply_lut(lum: float, lut_in: list, lut_out: list) -> float:
    """Apply calibration LUT with linear interpolation.

    Values outside the LUT range are clamped to the first/last entry.

    Parameters
    ----------
    lum : float
        Requested luminance in [0, 1].
    lut_in : list[float]
        Sorted input values from load_lut().
    lut_out : list[float]
        Corresponding output values from load_lut().

    Returns
    -------
    float
        Corrected luminance in [0, 1].
    """
    if lum <= lut_in[0]:
        return lut_out[0]
    if lum >= lut_in[-1]:
        return lut_out[-1]
    idx = bisect.bisect_right(lut_in, lum) - 1
    t = (lum - lut_in[idx]) / (lut_in[idx + 1] - lut_in[idx])
    return lut_out[idx] + t * (lut_out[idx + 1] - lut_out[idx])


def lum_to_u8(lum: float, gamma: float = 1.0,
              lut_in: list = None, lut_out: list = None) -> int:
    """Convert linear luminance [0,1] to uint8 [0,255].

    Applies LUT correction if provided, otherwise applies gamma.

    Parameters
    ----------
    lum : float
        Linear luminance in [0, 1].
    gamma : float, optional
        Gamma exponent. Used only when no LUT is provided.
    lut_in, lut_out : list, optional
        Calibration LUT from load_lut(). If provided, gamma is ignored.

    Returns
    -------
    int
        Pixel value in [0, 255].
    """
    lum = clamp01(lum)
    if lut_in is not None:
        corrected = apply_lut(lum, lut_in, lut_out)
    elif gamma != 1.0:
        corrected = lum ** (1.0 / gamma)
    else:
        corrected = lum
    return int(round(clamp01(corrected) * 255))


def gray(lum: float, gamma: float = 1.0,
         lut_in: list = None, lut_out: list = None) -> tuple:
    """Return monochrome (R, G, B) tuple for a luminance value.

    Parameters
    ----------
    lum : float
        Linear luminance in [0, 1].
    gamma : float, optional
        Display gamma. Default 1.0.
    lut_in, lut_out : list, optional
        Calibration LUT. If provided, overrides gamma.

    Returns
    -------
    tuple[int, int, int]
        (R, G, B) with R == G == B.
    """
    v = lum_to_u8(lum, gamma, lut_in, lut_out)
    return (v, v, v)


# ─────────────────────────────────────────────────────────────────
# Frame-based flicker
# ─────────────────────────────────────────────────────────────────

def s2_lum_from_frame(frame_in_cycle: int, frames_per_cycle: int,
                      s2_min: float, s2_max: float,
                      mode: str) -> float:
    """Compute S2 luminance from frame position within cycle.

    Frame-based (no timing): luminance is determined purely by
    frame_in_cycle, which resets to 0 at condition start and
    increments every display frame. No drift regardless of monitor
    refresh rate.

    Sine wave formula:
        lum = min + (max - min) * (1 - cos(2pi * frame / fpc)) / 2
        - frame 0:       lum = min   (starts at minimum)
        - frame fpc/2:   lum = max   (peaks at maximum)
        - frame fpc:     lum = min   (returns to minimum)

    Square wave:
        - frames 0 .. fpc//2 - 1:   lum = max
        - frames fpc//2 .. fpc - 1: lum = min

    Parameters
    ----------
    frame_in_cycle : int
        Current frame index within the cycle (0 to frames_per_cycle-1).
    frames_per_cycle : int
        Total frames per complete flicker cycle.
    s2_min : float
        Minimum luminance [0, 1].
    s2_max : float
        Maximum luminance [0, 1].
    mode : str
        "sine" or "square".

    Returns
    -------
    float
        Luminance in [s2_min, s2_max].
    """
    if mode == "sine":
        phase = 2.0 * math.pi * frame_in_cycle / frames_per_cycle
        return s2_min + (s2_max - s2_min) * (1.0 - math.cos(phase)) / 2.0
    else:  # square
        return s2_max if frame_in_cycle < (frames_per_cycle // 2) else s2_min


# ─────────────────────────────────────────────────────────────────
# Contrast metrics (logged, not used for rendering)
# ─────────────────────────────────────────────────────────────────

def weber_contrast(L_target: float, L_bg: float) -> float:
    """Compute Weber contrast: (L_target - L_bg) / L_bg.

    Returns inf if L_bg == 0.

    Parameters
    ----------
    L_target : float
        Target luminance.
    L_bg : float
        Background luminance.

    Returns
    -------
    float
        Weber contrast. Positive = brighter than bg, negative = darker.
    """
    if L_bg == 0:
        return float("inf")
    return (L_target - L_bg) / L_bg


def michelson_contrast(L_max: float, L_min: float) -> float:
    """Compute Michelson contrast: (L_max - L_min) / (L_max + L_min).

    Returns 0 if L_max + L_min == 0.

    Parameters
    ----------
    L_max : float
        Maximum luminance.
    L_min : float
        Minimum luminance.

    Returns
    -------
    float
        Michelson contrast in [0, 1].
    """
    denom = L_max + L_min
    return (L_max - L_min) / denom if denom > 0 else 0.0


# ─────────────────────────────────────────────────────────────────
# Soft-edge stripe rendering
# ─────────────────────────────────────────────────────────────────

def draw_soft_stripe(surface, rect, stripe_color: tuple,
                     bg_color: tuple, edge_px: int, H: int) -> None:
    """Draw a vertical stripe with linearly blurred edges.

    Parameters
    ----------
    surface : pygame.Surface
        Target display surface.
    rect : pygame.Rect
        Full bounding box of the stripe.
    stripe_color : tuple[int, int, int]
        RGB colour of the stripe centre.
    bg_color : tuple[int, int, int]
        RGB colour of the background.
    edge_px : int
        Width of gradient zone in pixels. 0 = hard edge.
    H : int
        Screen height in pixels.
    """
    if edge_px <= 0:
        pygame.draw.rect(surface, stripe_color, rect)
        return

    x0 = rect.left
    w  = rect.width
    edge_px = min(edge_px, w // 2)
    sr, sg, sb  = stripe_color
    br, bg_, bb = bg_color

    for i in range(edge_px):
        t   = i / edge_px
        col = (int(br + t * (sr - br)),
               int(bg_ + t * (sg - bg_)),
               int(bb + t * (sb - bb)))
        pygame.draw.line(surface, col, (x0 + i, 0),         (x0 + i,         H - 1))
        pygame.draw.line(surface, col, (x0 + w - 1 - i, 0), (x0 + w - 1 - i, H - 1))

    centre_w = w - 2 * edge_px
    if centre_w > 0:
        pygame.draw.rect(surface, stripe_color,
                         pygame.Rect(x0 + edge_px, 0, centre_w, H))


# ─────────────────────────────────────────────────────────────────
# Overlap region
# ─────────────────────────────────────────────────────────────────

def overlap_lum(l_s2: float, l_flanker: float, bg: float) -> float:
    """Additive superposition for overlap region.

    L_overlap = L_S2 + (L_flanker - bg), clamped to [0, 1].

    Parameters
    ----------
    l_s2 : float
        Current S2 luminance.
    l_flanker : float
        Flanker luminance.
    bg : float
        Background luminance.

    Returns
    -------
    float
        Overlap luminance in [0, 1].
    """
    return clamp01(l_s2 + (l_flanker - bg))


# ─────────────────────────────────────────────────────────────────
# Sweep
# ─────────────────────────────────────────────────────────────────

def sweep_value(t: float, start: float, end: float,
                period_s: float, mode: str = "cosine") -> float:
    """Animate a value between start and end over time.

    Parameters
    ----------
    t : float
        Current time in seconds.
    start, end : float
        Values at cycle start and midpoint.
    period_s : float
        Full in-out cycle duration in seconds.
    mode : str
        "cosine" (smooth) or "triangle" (linear).

    Returns
    -------
    float
        Interpolated value.
    """
    phase = (t % period_s) / period_s
    if mode == "cosine":
        return (start + end) / 2.0 + (start - end) / 2.0 * math.cos(
            2.0 * math.pi * phase)
    elif mode == "triangle":
        return (start + (end - start) * phase * 2.0 if phase < 0.5
                else end + (start - end) * (phase - 0.5) * 2.0)
    return start


# ─────────────────────────────────────────────────────────────────
# Sync square geometry
# ─────────────────────────────────────────────────────────────────

def build_sync_rect(W: int, H: int, size_px: int,
                    anchor: str, margin_px: int):
    """Compute the pygame Rect for the sync square.

    Parameters
    ----------
    W, H : int
        Screen dimensions in pixels.
    size_px : int
        Side length in pixels.
    anchor : str
        Named position (center/centre spellings both accepted).
    margin_px : int
        Gap from screen edges in pixels.

    Returns
    -------
    pygame.Rect
    """
    s, m = size_px, margin_px
    positions = {
        "top_left":       (m,               m),
        "top_center":     (W//2 - s//2,     m),
        "top_centre":     (W//2 - s//2,     m),
        "top_right":      (W - s - m,       m),
        "bottom_left":    (m,               H - s - m),
        "bottom_center":  (W//2 - s//2,     H - s - m),
        "bottom_centre":  (W//2 - s//2,     H - s - m),
        "bottom_right":   (W - s - m,       H - s - m),
        "center_left":    (m,               H//2 - s//2),
        "centre_left":    (m,               H//2 - s//2),
        "center_right":   (W - s - m,       H//2 - s//2),
        "centre_right":   (W - s - m,       H//2 - s//2),
    }
    if anchor not in positions:
        print(f"\n  WARNING: sync anchor '{anchor}' not recognised. "
              f"Using 'bottom_left'.\n")
    x, y = positions.get(anchor, positions["bottom_left"])
    return pygame.Rect(x, y, s, s)


# ─────────────────────────────────────────────────────────────────
# Geometry
# ─────────────────────────────────────────────────────────────────

def build_rects(W: int, H: int, s2_w_px: int, s1_w_px: int,
                s3_w_px: int, d1_px: int, d2_px: int):
    """Compute pygame Rects for all stripe regions.

    Parameters
    ----------
    W, H : int
        Screen dimensions.
    s2_w_px, s1_w_px, s3_w_px : int
        Stripe widths in pixels.
    d1_px, d2_px : int
        Inter-stripe distances (positive=gap, negative=overlap).

    Returns
    -------
    tuple
        (s1_rect, s2_rect, s3_rect, lo_rect, ro_rect,
         overlap_left_px, overlap_right_px)
    """
    cx      = W // 2
    s2_rect = pygame.Rect(cx - s2_w_px // 2, 0, s2_w_px, H)

    ov_left  = max(0, -d1_px)
    ov_right = max(0, -d2_px)

    s1_rect = pygame.Rect(s2_rect.left - d1_px - s1_w_px, 0, s1_w_px, H)
    s3_rect = pygame.Rect(s2_rect.right + d2_px,           0, s3_w_px, H)

    lo_rect = pygame.Rect(s2_rect.left, 0, ov_left, H)
    ro_rect = pygame.Rect(s2_rect.right - ov_right, 0, ov_right, H)

    return s1_rect, s2_rect, s3_rect, lo_rect, ro_rect, ov_left, ov_right


# ─────────────────────────────────────────────────────────────────
# File watcher
# ─────────────────────────────────────────────────────────────────

import fnmatch

class FileWatcher:
    """Background thread that polls a directory for new condition configs.

    Parameters
    ----------
    watch_dir : str
        Directory to monitor.
    pattern : str
        Glob pattern (e.g. "cond_*.yaml").
    interval_s : float
        Poll interval in seconds.
    found_queue : queue.Queue
        New file paths are put here.

    Attributes
    ----------
    running : bool
        Set False to stop.
    """

    def __init__(self, watch_dir: str, pattern: str,
                 interval_s: float, found_queue: queue.Queue):
        self.watch_dir   = watch_dir
        self.pattern     = pattern
        self.interval_s  = interval_s
        self.found_queue = found_queue
        self.running     = True
        self._seen       = set()
        self._thread     = threading.Thread(
            target=self._loop, daemon=True, name="FileWatcher")

    def start(self):
        """Start the watcher thread."""
        os.makedirs(self.watch_dir, exist_ok=True)
        self._seen = self._current_files()
        print(f"  Watcher: monitoring '{self.watch_dir}' "
              f"for '{self.pattern}' every {self.interval_s}s")
        print(f"  Watcher: {len(self._seen)} existing file(s) ignored.")
        self._thread.start()

    def stop(self):
        """Stop the watcher thread."""
        self.running = False

    def _current_files(self) -> set:
        try:
            return {
                os.path.join(self.watch_dir, f)
                for f in os.listdir(self.watch_dir)
                if fnmatch.fnmatch(f, self.pattern)
                and not os.path.splitext(f)[0].endswith("_done")
            }
        except FileNotFoundError:
            return set()

    def _loop(self):
        while self.running:
            new = sorted(self._current_files() - self._seen)
            for path in new:
                self._seen.add(path)
                self.found_queue.put(path)
                print(f"  Watcher: detected → {os.path.basename(path)}")
            time.sleep(self.interval_s)


# ─────────────────────────────────────────────────────────────────
# Condition parameters
# ─────────────────────────────────────────────────────────────────

@dataclass
class ConditionParams:
    """All render parameters for one condition or steady state.

    Attributes
    ----------
    name : str
        Human-readable label.
    s2_min : float
        S2 minimum luminance [0,1].
    s2_max : float
        S2 maximum luminance [0,1].
    s2_static : float
        S2 luminance when flickering is OFF.
    s2_flickering : bool
        Whether S2 starts flickering.
    flicker_mode : str
        "sine" or "square".
    frames_per_cycle : int
        Display frames per flicker cycle = round(display_hz / flicker_hz).
    flicker_hz : float
        Requested flicker frequency (stored for logging).
    s2_w_px : int
        S2 width in pixels.
    s2_edge_px : int
        S2 soft edge width in pixels.
    s1_lum : float
        S1 luminance [0,1].
    s1_w_px : int
        S1 width in pixels.
    s1_edge_px : int
        S1 soft edge width in pixels.
    s1_d_px : int
        S1 distance from S2 in pixels (signed).
    s3_lum : float
        S3 luminance [0,1].
    s3_w_px : int
        S3 width in pixels.
    s3_edge_px : int
        S3 soft edge width in pixels.
    s3_d_px : int
        S3 distance from S2 in pixels (signed).
    d1_deg : float
        Left inter-stripe distance in degrees.
    d2_deg : float
        Right inter-stripe distance in degrees.
    duration_s : float
        Condition duration (0 = until manually advanced).
    """
    name:          str
    s2_min:        float
    s2_max:        float
    s2_static:     float
    s2_flickering: bool
    flicker_mode:  str
    frames_per_cycle: int
    flicker_hz:    float
    s2_w_px:       int
    s2_edge_px:    int
    s1_lum:        float
    s1_w_px:       int
    s1_edge_px:    int
    s1_d_px:       int
    s3_lum:        float
    s3_w_px:       int
    s3_edge_px:    int
    s3_d_px:       int
    d1_deg:        float
    d2_deg:        float
    duration_s:    float


def load_condition(cfg: dict, name: str, display_hz: int,
                   d2p_fn, duration_s: float = 0.0) -> ConditionParams:
    """Build a ConditionParams from a parsed config dict.

    Parameters
    ----------
    cfg : dict
        Parsed YAML config.
    name : str
        Label for this condition.
    display_hz : int
        Monitor refresh rate.
    d2p_fn : callable
        Degrees-to-pixels conversion.
    duration_s : float, optional
        Condition duration in seconds.

    Returns
    -------
    ConditionParams
    """
    s2   = cfg.get("s2", {})
    fl   = cfg.get("flankers", {})
    sym  = fl.get("symmetric", True)

    s2_min  = float(s2.get("min_luminance", 0.2))
    s2_max  = float(s2.get("max_luminance", 0.8))
    s2_stat = float(s2.get("static_luminance", 0.5))
    s2_flk  = bool(s2.get("flicker_on_start", True))
    f_mode  = str(s2.get("flicker_mode", "sine"))
    f_hz    = float(s2.get("flicker_hz", 3.0))
    fpc     = max(2, round(display_hz / f_hz))
    s2_w    = float(s2.get("width_deg", 2.0))
    s2_e    = float(s2.get("edge_blur_deg", 0.0))

    if sym:
        s1_lum = float(fl.get("luminance", 0.7))
        s3_lum = float(fl.get("luminance", 0.7))
        s1_w   = float(fl.get("width_deg", 2.0))
        s3_w   = float(fl.get("width_deg", 2.0))
        s1_e   = float(fl.get("edge_blur_deg", 0.0))
        s3_e   = float(fl.get("edge_blur_deg", 0.0))
        d1     = float(fl.get("inter_stripe_distance_deg", 3.0))
        d2     = float(fl.get("inter_stripe_distance_deg", 3.0))
    else:
        s1     = fl.get("s1", {})
        s3     = fl.get("s3", {})
        s1_lum = float(s1.get("luminance", 0.7))
        s3_lum = float(s3.get("luminance", 0.7))
        s1_w   = float(s1.get("width_deg", 2.0))
        s3_w   = float(s3.get("width_deg", 2.0))
        s1_e   = float(s1.get("edge_blur_deg", 0.0))
        s3_e   = float(s3.get("edge_blur_deg", 0.0))
        d1     = float(s1.get("distance_deg", 3.0))
        d2     = float(s3.get("distance_deg", 3.0))

    return ConditionParams(
        name          = name,
        s2_min        = clamp01(s2_min),
        s2_max        = clamp01(s2_max),
        s2_static     = clamp01(s2_stat),
        s2_flickering = s2_flk,
        flicker_mode  = f_mode,
        frames_per_cycle = fpc,
        flicker_hz    = f_hz,
        s2_w_px       = d2p_fn(s2_w),
        s2_edge_px    = max(0, d2p_fn(s2_e)) if s2_e > 0 else 0,
        s1_lum        = clamp01(s1_lum),
        s1_w_px       = d2p_fn(s1_w),
        s1_edge_px    = max(0, d2p_fn(s1_e)) if s1_e > 0 else 0,
        s1_d_px       = d2p_fn(d1),
        s3_lum        = clamp01(s3_lum),
        s3_w_px       = d2p_fn(s3_w),
        s3_edge_px    = max(0, d2p_fn(s3_e)) if s3_e > 0 else 0,
        s3_d_px       = d2p_fn(d2),
        d1_deg        = d1,
        d2_deg        = d2,
        duration_s    = duration_s,
    )


def make_steady(ss_cfg: dict, bg_lum: float,
                display_hz: int, d2p_fn) -> ConditionParams:
    """Build a ConditionParams for the steady state.

    Flankers are at background luminance (invisible).

    Parameters
    ----------
    ss_cfg : dict
        steady_state section from experiment config.
    bg_lum : float
        Background luminance.
    display_hz : int
        Monitor refresh rate.
    d2p_fn : callable
        Degrees-to-pixels conversion.

    Returns
    -------
    ConditionParams
    """
    s2_min  = float(ss_cfg.get("s2_min_luminance", bg_lum))
    s2_max  = float(ss_cfg.get("s2_max_luminance", bg_lum))
    s2_stat = float(ss_cfg.get("s2_static_luminance", bg_lum))
    f_hz    = float(ss_cfg.get("s2_hz", 3.0))
    fpc     = max(2, round(display_hz / f_hz))
    fl_w    = float(ss_cfg.get("flanker_width_deg", 2.0))
    d_deg   = float(ss_cfg.get("flanker_distance_deg", 3.0))

    return ConditionParams(
        name          = "STEADY STATE",
        s2_min        = s2_min,
        s2_max        = s2_max,
        s2_static     = s2_stat,
        s2_flickering = bool(ss_cfg.get("s2_flickering", False)),
        flicker_mode  = str(ss_cfg.get("s2_mode", "sine")),
        frames_per_cycle = fpc,
        flicker_hz    = f_hz,
        s2_w_px       = d2p_fn(float(ss_cfg.get("s2_width_deg", 2.0))),
        s2_edge_px    = 0,
        s1_lum        = bg_lum,   # invisible
        s1_w_px       = d2p_fn(fl_w),
        s1_edge_px    = 0,
        s1_d_px       = d2p_fn(d_deg),
        s3_lum        = bg_lum,   # invisible
        s3_w_px       = d2p_fn(fl_w),
        s3_edge_px    = 0,
        s3_d_px       = d2p_fn(d_deg),
        d1_deg        = d_deg,
        d2_deg        = d_deg,
        duration_s    = 0.0,
    )


# ─────────────────────────────────────────────────────────────────
# Logger
# ─────────────────────────────────────────────────────────────────

LOG_COLUMNS = [
    # Timing / frame
    "wall_clock", "timestamp_s",
    "condition_frame", "frame_in_cycle", "frames_per_cycle",
    "event", "experiment_state",
    # Condition identity
    "condition_name", "condition_index", "condition_elapsed_s",
    # S2 live
    "s2_lum", "s2_min", "s2_max", "s2_mode", "flicker_hz",
    "s2_flickering",
    # Geometry
    "d1_deg", "d2_deg",
    # Flanker luminance
    "s1_lum", "s3_lum",
    # Background
    "bg_lum",
    # Contrast metrics (computed)
    "michelson_s2",
    "weber_s2_mean", "weber_s1", "weber_s3",
    # Display
    "display_hz", "monitor_index",
    "lut_enabled",
]


class StimulusLogger:
    """CSV logger — one row per log interval, flushed on every write.

    Parameters
    ----------
    log_dir : str
        Directory for log files.

    Attributes
    ----------
    path : str
        Full path to the created log file.
    """

    def __init__(self, log_dir: str = "logs"):
        os.makedirs(log_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.path = os.path.join(log_dir, f"stimulus_{stamp}.csv")
        self._fh  = open(self.path, "w", newline="", encoding="utf-8")
        self._w   = csv.DictWriter(self._fh, fieldnames=LOG_COLUMNS,
                                   extrasaction="ignore")
        self._w.writeheader()
        self._fh.flush()
        print(f"  Log → {self.path}")

    def write(self, row: dict):
        """Write one row. Missing columns become empty strings."""
        full = {c: "" for c in LOG_COLUMNS}
        full.update(row)
        try:
            self._w.writerow(full)
            self._fh.flush()
        except PermissionError:
            print("  WARNING: log locked (close it in Excel). Row skipped.")

    def close(self):
        """Close the file handle."""
        self._fh.close()


# ─────────────────────────────────────────────────────────────────
# HUD
# ─────────────────────────────────────────────────────────────────

class HUDWindow:
    """Experimenter control panel in a tkinter window on the primary monitor.

    Parameters
    ----------
    display_hz : int
        Monitor refresh rate.
    monitor_idx : int
        Stimulus monitor index.
    log_path : str
        Path to current log file.
    lut_enabled : bool
        Whether LUT calibration is active.

    Attributes
    ----------
    closed : bool
        True when window destroyed.
    quit_requested : bool
        True when ESC pressed in HUD.
    start_now_flag : bool
        True when Start Now button clicked.
    """

    BG        = "#1e1e1e"
    FG        = "#f0f0f0"
    ACC       = "#ffd700"
    GREEN     = "#44ff88"
    DIM       = "#888888"
    FONT      = ("Consolas", 11)
    FONT_BOLD = ("Consolas", 11, "bold")

    def __init__(self, display_hz: int, monitor_idx: int,
                 log_path: str, lut_enabled: bool):
        self.root = tk.Tk()
        self.root.title("Acceptance Angle Monitor — Control")
        self.root.configure(bg=self.BG)
        self.root.resizable(False, False)
        self.root.geometry("+40+40")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.closed         = False
        self.quit_requested = False
        self.start_now_flag = False
        self._ready         = False

        self.root.bind("<Escape>", lambda e: self._on_esc())

        pad = dict(padx=8, pady=2, sticky="w")

        def section(text, row):
            tk.Label(self.root, text=text, bg=self.BG, fg=self.ACC,
                     font=self.FONT_BOLD).grid(
                     row=row, column=0, columnspan=2,
                     padx=8, pady=(8, 2), sticky="w")

        def live(label, row, color=None):
            tk.Label(self.root, text=label, bg=self.BG, fg=self.FG,
                     font=self.FONT).grid(row=row, column=0, **pad)
            var = tk.StringVar()
            tk.Label(self.root, textvariable=var, bg=self.BG,
                     fg=color or self.ACC,
                     font=self.FONT_BOLD, width=45, anchor="w").grid(
                     row=row, column=1, **pad)
            return var

        section("── Experiment ────────────────────────", 0)
        self._state    = live("State", 1, self.GREEN)
        self._cond     = live("Condition", 2)
        self._progress = live("Progress", 3)
        self._cond_t   = live("Condition time", 4)
        self._elapsed  = live("Session", 5)

        section("── S2 (centre stripe) ────────────────", 6)
        self._flicker  = live("Flickering   [SPACE]", 7)
        self._mode     = live("Mode         [TAB]", 8)
        self._fpc      = live("Frames/cycle [up/down]", 9)
        self._s2lum    = live("Current lum", 10)
        self._s2range  = live("Min / Max", 11)
        self._contrast = live("Michelson / Weber", 12)

        section("── Flankers ──────────────────────────", 13)
        self._s1lum    = live("S1 luminance", 14)
        self._s3lum    = live("S3 luminance", 15)
        self._d1       = live("d1 (left gap)", 16)
        self._d2       = live("d2 (right gap)", 17)

        section("── Session ───────────────────────────", 18)
        self._log      = live("Log file", 19)
        lut_str = "ON" if lut_enabled else "OFF (linear)"
        tk.Label(self.root,
                 text=f"  Monitor: {monitor_idx}  |  "
                      f"{display_hz} Hz  |  LUT: {lut_str}",
                 bg=self.BG, fg=self.DIM, font=self.FONT).grid(
                 row=20, column=0, columnspan=2,
                 padx=8, pady=1, sticky="w")

        section("── Incoming condition ────────────────", 21)
        self._pending   = live("Detected file", 22)
        self._countdown = live("Auto-start in", 23, "#ff9900")
        self._start_btn = tk.Button(
            self.root, text="  Start Now  ",
            bg="#444", fg=self.ACC, font=self.FONT_BOLD,
            command=self._on_start_now)
        self._start_btn.grid(row=24, column=0, columnspan=2,
                             padx=8, pady=6, sticky="w")
        self._pending.set("none")
        self._countdown.set("--")

        section("── Keys (stimulus window) ────────────", 25)
        for i, t in enumerate([
            "ENTER / ->   next condition",
            "BACKSPACE    return to steady state",
            "SPACE        toggle flicker",
            "TAB          sine <-> square",
            "up / down    +/- 1 frame per cycle",
            "ESC          quit",
        ]):
            tk.Label(self.root, text=f"  {t}", bg=self.BG, fg=self.DIM,
                     font=self.FONT).grid(row=26+i, column=0, columnspan=2,
                     padx=8, pady=1, sticky="w")

        tk.Label(self.root, text="", bg=self.BG).grid(row=33, column=0)
        self._log.set(os.path.basename(log_path))
        self._ready = True

    def update(self, exp_state: str, cond: ConditionParams,
               cond_idx: int, total: int,
               cond_elapsed: float, session_elapsed: float,
               s2_lum: float, flickering: bool,
               fpc: int, flicker_hz: float, mode: str,
               d1_deg: float, d2_deg: float, bg_lum: float):
        """Refresh all live labels. Call once per log interval.

        Parameters
        ----------
        exp_state : str
            "STEADY", "CONDITION", or "GAP".
        cond : ConditionParams
            Current condition.
        cond_idx : int
            Condition index (-1 = steady).
        total : int
            Total conditions.
        cond_elapsed : float
            Seconds in current condition.
        session_elapsed : float
            Total session seconds.
        s2_lum : float
            Current S2 luminance.
        flickering : bool
            Whether S2 is flickering.
        fpc : int
            Current frames per cycle.
        flicker_hz : float
            Flicker frequency in Hz.
        mode : str
            "sine" or "square".
        d1_deg, d2_deg : float
            Inter-stripe distances.
        bg_lum : float
            Background luminance.
        """
        if self.closed:
            return
        self._state.set(exp_state)
        self._cond.set(cond.name)
        self._progress.set(f"{cond_idx+1}/{total}" if total > 0
                           and cond_idx >= 0 else "--")
        rem = max(0.0, cond.duration_s - cond_elapsed)
        self._cond_t.set(
            f"{cond_elapsed:.1f}s / {cond.duration_s:.0f}s  "
            f"({rem:.0f}s left)" if exp_state == "CONDITION"
            else f"{cond_elapsed:.1f}s")
        self._elapsed.set(f"{session_elapsed:.1f}s")
        self._flicker.set("ON" if flickering else "OFF")
        self._mode.set(mode.upper())
        actual_hz = round(60 / fpc, 2) if fpc > 0 else 0
        self._fpc.set(f"{fpc} frames  ({actual_hz} Hz effective)")
        self._s2lum.set(f"{s2_lum:.4f}")
        self._s2range.set(f"{cond.s2_min:.3f}  /  {cond.s2_max:.3f}")
        mich = michelson_contrast(cond.s2_max, cond.s2_min)
        s2_mean = (cond.s2_min + cond.s2_max) / 2
        web  = weber_contrast(s2_mean, bg_lum)
        self._contrast.set(f"Mich={mich:.3f}  Web={web:.3f}")
        self._s1lum.set(f"{cond.s1_lum:.4f}  "
                        f"(Weber={weber_contrast(cond.s1_lum, bg_lum):.3f})")
        self._s3lum.set(f"{cond.s3_lum:.4f}  "
                        f"(Weber={weber_contrast(cond.s3_lum, bg_lum):.3f})")
        ov1 = "  <- OVERLAP" if d1_deg < 0 else ""
        self._d1.set(f"{d1_deg:.3f} deg{ov1}")
        ov2 = "  <- OVERLAP" if d2_deg < 0 else ""
        self._d2.set(f"{d2_deg:.3f} deg{ov2}")

    def set_pending(self, filename: str, countdown_s: float,
                    elapsed_s: float):
        """Update the pending condition display."""
        if self.closed:
            return
        rem = max(0.0, countdown_s - elapsed_s)
        self._pending.set(filename)
        self._countdown.set(f"{rem:.1f}s  (or click Start Now)")

    def clear_pending(self):
        """Clear pending display after condition starts."""
        if self.closed:
            return
        self._pending.set("none")
        self._countdown.set("--")
        self.start_now_flag = False

    def pump(self):
        """Process tkinter events. Call every display frame."""
        if not self.closed:
            try:
                self.root.update()
            except tk.TclError:
                self.closed = True

    def _on_start_now(self):
        self.start_now_flag = True

    def _on_esc(self):
        if self._ready:
            self.quit_requested = True

    def _on_close(self):
        self.closed = True
        self.root.destroy()

    def close(self):
        """Destroy the window."""
        if not self.closed:
            self.closed = True
            self.root.destroy()


# ─────────────────────────────────────────────────────────────────
# Render loop
# ─────────────────────────────────────────────────────────────────

def run_loop(screen, clock, hud: HUDWindow, logger: StimulusLogger,
             bg_lum: float, gamma: float,
             lut_in: list, lut_out: list, lut_enabled: bool,
             display_hz: int,
             sq_enabled: bool, sq_rect, sq_color: tuple,
             sq_mode: str,
             W: int, H: int,
             conditions: list, steady: ConditionParams,
             auto_advance: bool, gap_s: float,
             monitor_idx: int,
             watcher_queue=None,
             countdown_s: float = 5.0,
             log_every_n_frames: int = 6) -> None:
    """Main render loop.

    All flicker is frame-based: condition_frame_count resets to 0
    at condition start and increments every display frame.
    frame_in_cycle = condition_frame_count % frames_per_cycle.
    No timing system used for flicker — no drift.

    Parameters
    ----------
    screen : pygame.Surface
        Main display surface.
    clock : pygame.time.Clock
        Frame pacer.
    hud : HUDWindow
        Control panel.
    logger : StimulusLogger
        CSV logger.
    bg_lum : float
        Background luminance [0,1].
    gamma : float
        Display gamma (used when lut_enabled is False).
    lut_in, lut_out : list
        Calibration LUT (used when lut_enabled is True).
    lut_enabled : bool
        Whether to apply LUT correction.
    display_hz : int
        Monitor refresh rate.
    sq_enabled : bool
        Whether sync square is shown.
    sq_rect : pygame.Rect
        Sync square position.
    sq_color : tuple
        Sync square ON colour.
    sq_mode : str
        "square_wave" or "pulse".
    W, H : int
        Screen dimensions.
    conditions : list[ConditionParams]
        Ordered condition list.
    steady : ConditionParams
        Steady state parameters.
    auto_advance : bool
        Auto-advance between conditions.
    gap_s : float
        Steady state gap between conditions (auto mode).
    monitor_idx : int
        Stimulus monitor index (for logging).
    watcher_queue : queue.Queue, optional
        File watcher queue.
    countdown_s : float
        Countdown before auto-starting a detected file.
    log_every_n_frames : int
        Log one row every N display frames.
    """
    gk = dict(gamma=gamma,
              lut_in=lut_in if lut_enabled else None,
              lut_out=lut_out if lut_enabled else None)

    bg_color = gray(bg_lum, **gk)

    # ── State machine ─────────────────────────────────────────────
    exp_state          = "STEADY"
    cond_idx           = -1
    cond_start_frame   = 0     # display_frame when current condition started
    gap_start_t        = 0.0
    pending_path       = None
    countdown_start_t  = 0.0
    running_file_path  = None

    cur          = steady
    live_flicker = cur.s2_flickering
    live_mode    = cur.flicker_mode
    live_fpc     = cur.frames_per_cycle

    t0            = time.perf_counter()
    display_frame = 0    # total frames since program start
    condition_frame = 0  # frames since condition start (resets each condition)

    def d_fn(cfg_mon):
        """Build d2p from a config monitor section."""
        return lambda deg: deg_to_px(
            deg,
            float(cfg_mon.get("viewing_distance_cm", 57.0)),
            float(cfg_mon.get("width_cm", 30.99)),
            int(cfg_mon.get("resolution_x", 1920)))

    def make_row(event: str) -> dict:
        t_now   = time.perf_counter()
        elapsed = t_now - t0
        fic     = condition_frame % live_fpc if live_fpc > 0 else 0
        c_el    = (display_frame - cond_start_frame) / display_hz

        s2_lum_now = (s2_lum_from_frame(fic, live_fpc,
                                         cur.s2_min, cur.s2_max, live_mode)
                      if live_flicker else cur.s2_static)
        s2_mean    = (cur.s2_min + cur.s2_max) / 2
        mich       = michelson_contrast(cur.s2_max, cur.s2_min)
        web_s2     = weber_contrast(s2_mean, bg_lum)
        web_s1     = weber_contrast(cur.s1_lum, bg_lum)
        web_s3     = weber_contrast(cur.s3_lum, bg_lum)

        return {
            "wall_clock":         datetime.now().strftime("%H:%M:%S.%f")[:-3],
            "timestamp_s":        f"{elapsed:.4f}",
            "condition_frame":    condition_frame,
            "frame_in_cycle":     fic,
            "frames_per_cycle":   live_fpc,
            "event":              event,
            "experiment_state":   exp_state,
            "condition_name":     cur.name,
            "condition_index":    cond_idx,
            "condition_elapsed_s": f"{c_el:.4f}",
            "s2_lum":             f"{s2_lum_now:.4f}",
            "s2_min":             f"{cur.s2_min:.4f}",
            "s2_max":             f"{cur.s2_max:.4f}",
            "s2_mode":            live_mode,
            "flicker_hz":         f"{cur.flicker_hz:.2f}",
            "s2_flickering":      live_flicker,
            "d1_deg":             f"{cur.d1_deg:.4f}",
            "d2_deg":             f"{cur.d2_deg:.4f}",
            "s1_lum":             f"{cur.s1_lum:.4f}",
            "s3_lum":             f"{cur.s3_lum:.4f}",
            "bg_lum":             f"{bg_lum:.4f}",
            "michelson_s2":       f"{mich:.4f}",
            "weber_s2_mean":      f"{web_s2:.4f}",
            "weber_s1":           f"{web_s1:.4f}",
            "weber_s3":           f"{web_s3:.4f}",
            "display_hz":         display_hz,
            "monitor_index":      monitor_idx,
            "lut_enabled":        lut_enabled,
        }

    def go_steady():
        nonlocal exp_state, cur, live_flicker, live_mode, live_fpc
        nonlocal running_file_path, condition_frame
        exp_state    = "STEADY"
        cur          = steady
        live_flicker = cur.s2_flickering
        live_mode    = cur.flicker_mode
        live_fpc     = cur.frames_per_cycle
        condition_frame = 0
        print("  -> Steady state")
        logger.write(make_row("STEADY_STATE"))
        if running_file_path is not None:
            stem, ext = os.path.splitext(running_file_path)
            done = stem + "_done" + ext
            try:
                os.rename(running_file_path, done)
                print(f"  Renamed: {os.path.basename(done)}")
            except OSError as e:
                print(f"  WARNING: rename failed: {e}")
            running_file_path = None

    def advance_condition():
        nonlocal exp_state, cond_idx, cond_start_frame, cur
        nonlocal live_flicker, live_mode, live_fpc, condition_frame
        if not conditions:
            return
        cond_idx       = (cond_idx + 1) % len(conditions)
        cur            = conditions[cond_idx]
        exp_state      = "CONDITION"
        cond_start_frame = display_frame
        live_flicker   = cur.s2_flickering
        live_mode      = cur.flicker_mode
        live_fpc       = cur.frames_per_cycle
        condition_frame = 0
        print(f"  -> Condition {cond_idx+1}/{len(conditions)}: {cur.name}")
        logger.write(make_row("CONDITION_START"))

    def start_from_file(path: str) -> bool:
        nonlocal exp_state, cond_idx, cond_start_frame, cur
        nonlocal live_flicker, live_mode, live_fpc
        nonlocal pending_path, running_file_path, condition_frame

        if not os.path.exists(path):
            print(f"  WARNING: file gone: {os.path.basename(path)}")
            pending_path = None
            hud.clear_pending()
            return False
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f)
        except Exception as e:
            print(f"  ERROR reading {os.path.basename(path)}: {e}")
            pending_path = None
            hud.clear_pending()
            return False
        try:
            mon  = cfg.get("monitor", {})
            name = os.path.splitext(os.path.basename(path))[0]
            cond = load_condition(cfg, name,
                                  int(mon.get("display_hz", display_hz)),
                                  lambda deg: deg_to_px(
                                      deg,
                                      float(mon.get("viewing_distance_cm", 57)),
                                      float(mon.get("width_cm", 30.99)),
                                      int(mon.get("resolution_x", 1920))),
                                  float(cfg.get("run", {}).get("duration_s", 30)))
        except Exception as e:
            print(f"  ERROR building condition: {e}")
            pending_path = None
            hud.clear_pending()
            return False

        cond_idx        = len(conditions)
        conditions.append(cond)
        cur             = cond
        exp_state       = "CONDITION"
        cond_start_frame = display_frame
        live_flicker    = cur.s2_flickering
        live_mode       = cur.flicker_mode
        live_fpc        = cur.frames_per_cycle
        condition_frame = 0
        pending_path    = None
        running_file_path = path
        print(f"  -> Condition from file: {name}")
        logger.write(make_row("CONDITION_START"))
        hud.clear_pending()
        return True

    logger.write(make_row("START"))
    hud_update_counter = 0

    # ── Main render loop ──────────────────────────────────────────
    running = True
    while running:
        t_abs           = time.perf_counter()
        session_elapsed = t_abs - t0

        # ── HUD ESC check ─────────────────────────────────────────
        if hud.quit_requested:
            logger.write(make_row("QUIT"))
            running = False
            break

        # ── Watcher queue ─────────────────────────────────────────
        if watcher_queue is not None and exp_state == "STEADY" \
                and pending_path is None:
            try:
                new_path = watcher_queue.get_nowait()
                pending_path      = new_path
                countdown_start_t = t_abs
                print(f"  Countdown: {countdown_s}s before "
                      f"{os.path.basename(new_path)}")
            except queue.Empty:
                pass

        # ── Countdown ─────────────────────────────────────────────
        if pending_path is not None and exp_state == "STEADY":
            cd_elapsed = t_abs - countdown_start_t
            hud.set_pending(os.path.basename(pending_path),
                            countdown_s, cd_elapsed)
            if cd_elapsed >= countdown_s or hud.start_now_flag:
                p = pending_path
                pending_path = None
                start_from_file(p)

        # ── Auto-advance ──────────────────────────────────────────
        cond_elapsed = (display_frame - cond_start_frame) / display_hz
        if auto_advance:
            if exp_state == "CONDITION":
                if cur.duration_s > 0 and cond_elapsed >= cur.duration_s:
                    gap_start_t = t_abs
                    exp_state   = "GAP"
                    go_steady()
            elif exp_state == "GAP":
                if t_abs - gap_start_t >= gap_s:
                    if cond_idx + 1 < len(conditions):
                        advance_condition()
                    else:
                        logger.write(make_row("EXPERIMENT_END"))
                        print("\n  All conditions done.")
                        exp_state = "STEADY"

        # ── Keyboard ──────────────────────────────────────────────
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                logger.write(make_row("QUIT"))
                running = False

            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    logger.write(make_row("QUIT"))
                    running = False

                elif event.key in (pygame.K_RETURN, pygame.K_RIGHT):
                    advance_condition()

                elif event.key in (pygame.K_BACKSPACE, pygame.K_LEFT):
                    go_steady()

                elif event.key == pygame.K_SPACE:
                    live_flicker = not live_flicker
                    logger.write(make_row("FLICKER_TOGGLE"))
                    print(f"  [{session_elapsed:.1f}s] Flicker: "
                          f"{'ON' if live_flicker else 'OFF'}")

                elif event.key == pygame.K_TAB:
                    live_mode = "sine" if live_mode == "square" else "square"
                    logger.write(make_row("MODE_CHANGE"))
                    print(f"  [{session_elapsed:.1f}s] Mode: {live_mode}")

                elif event.key == pygame.K_UP:
                    live_fpc = max(2, live_fpc + 1)
                    logger.write(make_row("FPC_CHANGE"))
                    print(f"  [{session_elapsed:.1f}s] "
                          f"frames/cycle: {live_fpc}")

                elif event.key == pygame.K_DOWN:
                    live_fpc = max(2, live_fpc - 1)
                    logger.write(make_row("FPC_CHANGE"))
                    print(f"  [{session_elapsed:.1f}s] "
                          f"frames/cycle: {live_fpc}")

        # ── Compute S2 luminance (frame-based) ────────────────────
        frame_in_cycle = condition_frame % live_fpc
        if live_flicker and exp_state == "CONDITION":
            s2_lum = s2_lum_from_frame(frame_in_cycle, live_fpc,
                                       cur.s2_min, cur.s2_max, live_mode)
        else:
            s2_lum = cur.s2_static

        # ── Build geometry ────────────────────────────────────────
        (s1_rect, s2_rect, s3_rect,
         lo_rect, ro_rect,
         ov_left, ov_right) = build_rects(
             W, H, cur.s2_w_px, cur.s1_w_px, cur.s3_w_px,
             cur.s1_d_px, cur.s3_d_px)

        s2_color = gray(s2_lum, **gk)
        s1_color = gray(cur.s1_lum, **gk)
        s3_color = gray(cur.s3_lum, **gk)

        # ── Draw stripes ──────────────────────────────────────────
        screen.fill(bg_color)
        draw_soft_stripe(screen, s1_rect, s1_color, bg_color,
                         cur.s1_edge_px, H)
        draw_soft_stripe(screen, s3_rect, s3_color, bg_color,
                         cur.s3_edge_px, H)
        draw_soft_stripe(screen, s2_rect, s2_color, bg_color,
                         cur.s2_edge_px, H)

        # ── Overlap regions ───────────────────────────────────────
        if ov_left > 0:
            full = overlap_lum(s2_lum, cur.s1_lum, bg_lum)
            if cur.s1_edge_px > 0 and ov_left <= cur.s1_edge_px:
                for i in range(ov_left):
                    t   = i / cur.s1_edge_px
                    lum = clamp01(s2_lum + t * (cur.s1_lum - bg_lum))
                    pygame.draw.line(screen, gray(lum, **gk),
                                     (lo_rect.left + i, 0),
                                     (lo_rect.left + i, H - 1))
            else:
                pygame.draw.rect(screen, gray(full, **gk), lo_rect)

        if ov_right > 0:
            full = overlap_lum(s2_lum, cur.s3_lum, bg_lum)
            if cur.s3_edge_px > 0 and ov_right <= cur.s3_edge_px:
                for i in range(ov_right):
                    t   = (ov_right - 1 - i) / cur.s3_edge_px
                    lum = clamp01(s2_lum + t * (cur.s3_lum - bg_lum))
                    pygame.draw.line(screen, gray(lum, **gk),
                                     (ro_rect.left + i, 0),
                                     (ro_rect.left + i, H - 1))
            else:
                pygame.draw.rect(screen, gray(full, **gk), ro_rect)

        # ── Sync square ───────────────────────────────────────────
        if sq_enabled:
            if exp_state == "CONDITION":
                if sq_mode == "square_wave":
                    sq_on = frame_in_cycle < (live_fpc // 2)
                else:
                    sq_on = frame_in_cycle < 1  # single pulse at cycle start
                pygame.draw.rect(screen,
                                 sq_color if sq_on else (0, 0, 0),
                                 sq_rect)
            else:
                pygame.draw.rect(screen, (0, 0, 0), sq_rect)

        # ── Logging ───────────────────────────────────────────────
        if display_frame % log_every_n_frames == 0:
            logger.write(make_row("FRAME"))

        # ── HUD update ────────────────────────────────────────────
        hud_update_counter += 1
        if hud_update_counter >= log_every_n_frames:
            hud_update_counter = 0
            hud.update(exp_state, cur, cond_idx, len(conditions),
                       cond_elapsed, session_elapsed,
                       s2_lum, live_flicker, live_fpc,
                       cur.flicker_hz, live_mode,
                       cur.d1_deg, cur.d2_deg, bg_lum)

        hud.pump()
        pygame.display.flip()
        clock.tick_busy_loop(display_hz)

        display_frame   += 1
        condition_frame += 1


# ─────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────

def main(config_path: str = "monitor_config.yaml") -> None:
    """Load config and run the stimulus.

    Auto-detects single vs experiment mode from the config.

    Parameters
    ----------
    config_path : str
        Path to YAML config (single condition or experiment).
    """
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    is_experiment = "conditions" in cfg or "watcher" in cfg

    # ── Monitor ───────────────────────────────────────────────────
    mon          = cfg["monitor"]
    W            = int(mon["resolution_x"])
    H            = int(mon["resolution_y"])
    w_cm         = float(mon["width_cm"])
    dist_cm      = float(mon["viewing_distance_cm"])
    fullscreen   = bool(mon.get("fullscreen", False))
    display_hz   = int(round(float(mon.get("display_hz", 60))))
    monitor_idx  = int(mon.get("monitor_index", 0))

    gamma   = float(cfg.get("display", {}).get("gamma", 1.0))
    bg_lum  = float(cfg["background"]["luminance"])

    def d2p(deg: float) -> int:
        return deg_to_px(deg, dist_cm, w_cm, W)

    # ── LUT calibration ───────────────────────────────────────────
    cal_cfg     = cfg.get("calibration", {})
    lut_enabled = bool(cal_cfg.get("enabled", False))
    lut_in, lut_out = [], []
    if lut_enabled:
        lut_file = cal_cfg.get("lut_file", "")
        if not os.path.isabs(lut_file):
            lut_file = os.path.join(
                os.path.dirname(os.path.abspath(config_path)), lut_file)
        try:
            lut_in, lut_out = load_lut(lut_file)
            print(f"  LUT: loaded {len(lut_in)} entries from "
                  f"{os.path.basename(lut_file)}")
        except Exception as e:
            print(f"\n  WARNING: could not load LUT: {e}\n"
                  f"  Running without LUT correction.\n")
            lut_enabled = False

    # ── Sync square ───────────────────────────────────────────────
    sq_cfg     = cfg.get("sync_square", {})
    sq_enabled = bool(sq_cfg.get("enabled", False))
    sq_size    = int(sq_cfg.get("size_px", 30))
    sq_anchor  = str(sq_cfg.get("anchor", "bottom_left"))
    sq_margin  = int(sq_cfg.get("margin_px", 0))
    sq_color   = tuple(sq_cfg.get("color", [255, 255, 255]))
    sq_mode    = str(sq_cfg.get("mode", "square_wave"))
    sq_rect    = build_sync_rect(W, H, sq_size, sq_anchor, sq_margin)

    # ── Logging ───────────────────────────────────────────────────
    log_dir          = cfg.get("logging", {}).get("log_dir", "logs")
    log_every_n      = int(cfg.get("logging", {}).get(
                           "log_every_n_frames", 6))
    logger           = StimulusLogger(log_dir=log_dir)

    # ── Conditions ────────────────────────────────────────────────
    if is_experiment:
        ss_cfg    = cfg.get("steady_state", {})
        exp_cfg   = cfg.get("experiment", {})
        auto_adv  = bool(exp_cfg.get("auto_advance", True))
        gap_s     = float(exp_cfg.get("gap_s", 2.0))
        order     = str(exp_cfg.get("order", "fixed"))

        steady    = make_steady(ss_cfg, bg_lum, display_hz, d2p)

        cond_list  = cfg.get("conditions", [])
        config_dir = os.path.dirname(os.path.abspath(config_path))
        conditions = []
        for entry in cond_list:
            cpath = os.path.join(config_dir, entry["config"])
            if not os.path.exists(cpath):
                print(f"  WARNING: missing, skipping: {entry['config']}")
                continue
            try:
                with open(cpath, "r", encoding="utf-8") as f:
                    ccfg = yaml.safe_load(f)
                name = entry.get("name",
                                 os.path.splitext(entry["config"])[0])
                dur  = float(entry.get("duration_s", 30.0))
                conditions.append(
                    load_condition(ccfg, name, display_hz, d2p, dur))
            except Exception as e:
                print(f"  WARNING: could not load {entry['config']}: {e}")

        if order == "random":
            random.shuffle(conditions)

        print(f"\n{'─'*55}")
        print(f"  EXPERIMENT MODE: {len(conditions)} condition(s) loaded")
        print(f"  Order: {order}  |  Auto: {auto_adv}  |  Gap: {gap_s}s")
        for i, c in enumerate(conditions):
            print(f"    {i+1}. {c.name}  ({c.duration_s:.0f}s  "
                  f"{c.flicker_hz:.1f}Hz  {c.flicker_mode}  "
                  f"fpc={c.frames_per_cycle})")
        print(f"  LUT: {'ON' if lut_enabled else 'OFF'}")
        print(f"{'─'*55}\n")

    else:
        # Single condition mode
        run_dur    = float(cfg.get("run", {}).get("duration_s", 300))
        cond       = load_condition(cfg, os.path.basename(config_path),
                                    display_hz, d2p, run_dur)
        steady     = make_steady({}, bg_lum, display_hz, d2p)
        conditions = [cond]
        auto_adv   = True
        gap_s      = 0.0

        print(f"\n{'─'*55}")
        print(f"  SINGLE MODE: {cond.name}")
        print(f"  {cond.flicker_hz:.1f} Hz {cond.flicker_mode}  "
              f"fpc={cond.frames_per_cycle}")
        print(f"  S2: [{cond.s2_min:.3f}, {cond.s2_max:.3f}]  "
              f"Mich={michelson_contrast(cond.s2_max,cond.s2_min):.3f}")
        print(f"  S1: {cond.s1_lum:.3f}  S3: {cond.s3_lum:.3f}  "
              f"BG: {bg_lum:.3f}")
        print(f"  LUT: {'ON' if lut_enabled else 'OFF'}")
        print(f"{'─'*55}\n")

    # ── Watcher ───────────────────────────────────────────────────
    watcher      = None
    found_queue  = queue.Queue()
    countdown_s  = 5.0

    if is_experiment:
        w_cfg     = cfg.get("watcher", {})
        if bool(w_cfg.get("enabled", False)):
            watch_dir = str(w_cfg.get("watch_dir", "incoming"))
            watch_pat = str(w_cfg.get("pattern", "cond_*.yaml"))
            watch_int = float(w_cfg.get("watch_interval_s", 0.5))
            countdown_s = float(w_cfg.get("countdown_s", 5.0))
            if not os.path.isabs(watch_dir):
                watch_dir = os.path.join(
                    os.path.dirname(os.path.abspath(config_path)), watch_dir)
            watcher = FileWatcher(watch_dir, watch_pat,
                                  watch_int, found_queue)
            watcher.start()

    # ── Pygame ────────────────────────────────────────────────────
    pygame.init()

    n_disp = pygame.display.get_num_displays()
    if monitor_idx >= n_disp:
        print(f"\n  WARNING: monitor_index={monitor_idx} not available "
              f"({n_disp} display(s)). Using 0.\n")
        monitor_idx = 0

    flags  = pygame.FULLSCREEN if fullscreen else 0
    screen = pygame.display.set_mode((W, H), flags, display=monitor_idx)
    pygame.display.set_caption("Acceptance Angle Monitor")
    clock  = pygame.time.Clock()

    # ── HUD ───────────────────────────────────────────────────────
    hud = HUDWindow(display_hz, monitor_idx, logger.path, lut_enabled)

    # ── Run ───────────────────────────────────────────────────────
    try:
        run_loop(
            screen, clock, hud, logger,
            bg_lum, gamma,
            lut_in, lut_out, lut_enabled,
            display_hz,
            sq_enabled, sq_rect, sq_color, sq_mode,
            W, H,
            conditions, steady,
            auto_adv, gap_s,
            monitor_idx,
            watcher_queue      = found_queue if watcher else None,
            countdown_s        = countdown_s,
            log_every_n_frames = log_every_n,
        )
    finally:
        if watcher:
            watcher.stop()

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
        print(f"\n  {n} display(s):")
        for i in range(n):
            print(f"    {i}{' <- primary' if i == 0 else ''}")
        pygame.quit()
        sys.exit()

    config_path = next(
        (a for a in sys.argv[1:] if not a.startswith("--")),
        "monitor_config.yaml"
    )
    main(config_path)

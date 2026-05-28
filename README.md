# Visual Stimulus — Three Vertical Stripes

A Python psychophysics stimulus that displays three monochrome vertical
stripes on a configurable monitor. Designed for experiments studying
visual perception, contrast sensitivity, and flanker interactions.

```
[S1] ---- d1 ---- [S2] ---- d2 ---- [S3]
left               centre            right
```

- **S2** (centre) flickers at a configurable temporal frequency
- **S1 / S3** (flankers) are static with configurable contrast and width
- All spatial parameters are defined in **degrees of visual angle**
- A **sweep mode** animates d1 and d2 over time (e.g. flankers moving
  from the screen edge in to overlap with S2, then back out)

---

## Requirements

- Python 3.9 or later
- `pygame >= 2.1.0`
- `pyyaml >= 6.0`
- `tkinter` (built into Python — no install needed)

### Installation

```bash
# Create and activate a virtual environment
python -m venv bee_venv
bee_venv\Scripts\activate        # Windows
source bee_venv/bin/activate     # macOS / Linux

# Install dependencies
pip install -r requirements.txt
```

---

## Quick Start

```bash
# Check which monitor indices are available
python stimulus.py --list-monitors

# Run with the default config
python stimulus.py

# Run with a specific config (e.g. the sweep test)
python stimulus.py test_config.yaml
```

Two windows open when the stimulus starts:

| Window | Monitor | Contents |
|--------|---------|----------|
| Stimulus | Secondary (configurable) | Clean grey background + three stripes |
| Control panel | Primary | Live parameter readout (tkinter) |

---

## Keyboard Controls

All keys are captured by the **stimulus window** (click it first if needed).

| Key | Action |
|-----|--------|
| `SPACE` | Toggle S2 flickering on / off |
| `TAB` | Switch flicker mode: square ↔ sine |
| `↑` | Increase flicker frequency by 0.5 Hz (capped at Nyquist) |
| `↓` | Decrease flicker frequency by 0.5 Hz (minimum 0.5 Hz) |
| `ESC` | Quit and save log |

---

## Configuration Reference

All parameters live in a YAML file. The default file is `config.yaml`;
pass a different path as a command-line argument.

### `monitor`

Controls which display is used and its physical geometry.
Pixel-to-degree conversion depends on all three of `width_cm`,
`resolution_x`, and `viewing_distance_cm` being accurate.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `monitor_index` | int | `0` | Which physical display to use. `0` = primary, `1` = first secondary, etc. Run `--list-monitors` to check. |
| `resolution_x` | int | — | Horizontal resolution in pixels. In portrait mode use the **short** side (e.g. `1080`). |
| `resolution_y` | int | — | Vertical resolution in pixels. In portrait mode use the **long** side (e.g. `1920`). |
| `width_cm` | float | — | Physical active-area width of the screen in cm. In portrait mode use the **short** physical side. |
| `viewing_distance_cm` | float | — | Eye-to-screen distance in cm. |
| `fullscreen` | bool | `false` | `true` for experiment (fills the display); `false` for a resizable debug window. |
| `display_hz` | int | `60` | Monitor refresh rate in Hz. Set to match your display's actual rate. |
| `stimulus_hz` | int | `10` | Rate at which the stimulus state updates. **Must evenly divide `display_hz`**.  Valid values for 60 Hz: 1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30, 60. |

**Portrait monitor example (Dell P2725HE):**
```yaml
monitor:
  monitor_index: 1
  resolution_x: 1080
  resolution_y: 1920
  width_cm: 33.631
  viewing_distance_cm: 20.0
  fullscreen: true
  display_hz: 60
  stimulus_hz: 10
```

---

### `display`

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `gamma` | float | `1.0` | Gamma correction exponent. Applied as `output = input ^ (1/gamma)`. Set `1.0` to disable. Use `2.2` for a typical uncalibrated sRGB display. For precise psychophysics, measure with a photometer. |

---

### `background`

| Parameter | Type | Range | Description |
|-----------|------|-------|-------------|
| `luminance` | float | 0.0 – 1.0 | Background grey level. `0.0` = black, `0.5` = mid-grey, `1.0` = white. S2 flickers symmetrically around this value (it is the Michelson mean). |

---

### `run`

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `duration_s` | float | `300` | Run duration in seconds. The stimulus auto-quits and saves the log when this time elapses. Set to `0` to run indefinitely until `ESC`. |

---

### `s2` — Centre stripe

S2 flickers at a temporal frequency using either a square wave or a
sinusoidal waveform. Luminance oscillates around the background level
using Michelson contrast.

| Parameter | Type | Range | Description |
|-----------|------|-------|-------------|
| `width_deg` | float | > 0 | Width of S2 in degrees of visual angle. |
| `contrast` | float | 0.0 – 1.0 | Michelson contrast of the flicker. `0.0` = no modulation (S2 invisible), `1.0` = maximum modulation for the given background. Values that would cause clipping are auto-clamped. |
| `flicker_mode` | str | `"sine"` | `"square"` — hard on/off alternation at `flicker_hz`. `"sine"` — smooth sinusoidal modulation at `flicker_hz`. |
| `flicker_hz` | float | 0.5 – `stimulus_hz/2` | Temporal flicker frequency in Hz. **Must not exceed `stimulus_hz / 2`** (Nyquist limit). If it does, a warning is printed and the value is clamped automatically. |
| `flicker_on_start` | bool | `true` | `true` = S2 flickers immediately on launch. `false` = S2 is static until you press `SPACE`. |
| `static_luminance` | float | 0.0 – 1.0 | Luminance of S2 when flickering is **off**. Set equal to `background.luminance` to make S2 invisible when not flickering. |

**Example — 4 Hz sine flicker:**
```yaml
s2:
  width_deg: 2.0
  contrast: 0.8
  flicker_mode: sine
  flicker_hz: 4.0
  flicker_on_start: true
  static_luminance: 0.5
```

---

### `flankers` — S1 (left) and S3 (right)

The flankers are static stripes. Their luminance is fixed throughout the
run and computed from Michelson contrast around the background.

#### Symmetric mode (`symmetric: true`)

S1 and S3 share the same width, contrast, polarity, and distance from S2.
Only the top-level fields are used; the `s1` / `s3` sub-blocks are ignored.

| Parameter | Type | Range | Description |
|-----------|------|-------|-------------|
| `symmetric` | bool | — | `true` = S1 and S3 are mirror images. `false` = set each independently. |
| `width_deg` | float | > 0 | Stripe width in degrees (applies to both S1 and S3). |
| `contrast` | float | 0.0 – 1.0 | Michelson contrast relative to background. |
| `polarity` | str | — | `"bright"` = stripe is lighter than background. `"dark"` = stripe is darker than background. |
| `inter_stripe_distance_deg` | float | any | Gap between the flanker's inner edge and S2's edge, in degrees. **Positive** = blank gap. **Zero** = stripes touch. **Negative** = flanker overlaps S2 by that many degrees (see Overlap below). |

#### Asymmetric mode (`symmetric: false`)

Each flanker has its own sub-block (`s1`, `s3`) with the same parameters
but using `distance_deg` instead of `inter_stripe_distance_deg`.

| Parameter | Type | Description |
|-----------|------|-------------|
| `s1.width_deg` | float | Width of S1 in degrees. |
| `s1.contrast` | float | Michelson contrast of S1. |
| `s1.polarity` | str | `"bright"` or `"dark"`. |
| `s1.distance_deg` | float | d1: gap from S1's right edge to S2's left edge (negative = overlap). |
| `s3.*` | — | Same fields as `s1` for the right flanker. |

**Example — symmetric, wide gap:**
```yaml
flankers:
  symmetric: true
  width_deg: 2.0
  contrast: 0.9
  polarity: bright
  inter_stripe_distance_deg: 10.0
```

**Example — asymmetric:**
```yaml
flankers:
  symmetric: false
  s1:
    width_deg: 3.0
    contrast: 0.7
    polarity: dark
    distance_deg: 5.0
  s3:
    width_deg: 2.0
    contrast: 0.9
    polarity: bright
    distance_deg: 2.0
```

---

### Overlap simulation

When `inter_stripe_distance_deg` (or `distance_deg`) is **negative**, the
flanker's inner edge crosses into S2. The overlapping pixels are rendered
using **additive superposition**:

```
L_overlap(t) = L_S2(t) + (L_flanker − background_luminance)
```

This preserves S2's flicker in the overlap zone while adding a DC
luminance offset from the flanker. The result is clamped to [0, 1].

**Example — 1° of overlap:**
```yaml
flankers:
  symmetric: true
  inter_stripe_distance_deg: -1.0
```

---

### Contrast definition (Michelson)

All contrast values use the **Michelson definition**:

```
C = (L_max − L_min) / (L_max + L_min)
```

With background luminance as the mean:
```
L_max = bg + C × bg      ← bright phase
L_min = bg − C × bg      ← dark phase
```

This guarantees that neither phase saturates (clips) as long as
`C × bg ≤ 1 − bg`. Values are auto-clamped internally.

**Why Michelson?** It anchors contrast to the mean luminance (background)
rather than absolute brightness. This ensures that both the bright and dark
phases have equal "distance" from the mean, and that adding the flanker's
contrast contribution in the overlap zone does not cause clipping —
provided both sources use the same background as their mean.

---

### `sweep` — animated inter-stripe distance (test mode)

When `enabled: true`, d1 and d2 are animated over time. Stripe widths
remain fixed. The distance travels from `start_deg` to `end_deg` over the
first half of `period_s`, then returns to `start_deg` in the second half.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `enabled` | bool | `false` | Enable the sweep animation. |
| `start_deg` | float | `d1_deg_base` | Starting inter-stripe distance in degrees. Typically a large positive value (wide gap or flankers at screen edge). |
| `end_deg` | float | `-1.0` | Distance at the midpoint of each cycle in degrees. Negative values produce overlap. |
| `period_s` | float | `20.0` | Duration of one complete in-out cycle in seconds. |
| `shape` | str | `"cosine"` | `"cosine"` — smooth sinusoidal acceleration at turning points (recommended). `"triangle"` — linear, constant speed. |

**Computing max distance (flankers at screen edge):**

```python
import math
half_fov = math.degrees(math.atan(width_cm / 2 / viewing_distance_cm))
max_d = half_fov - s2_width_deg / 2 - s1_width_deg
```

**Example sweep — flankers from screen edge to 1° overlap:**
```yaml
sweep:
  enabled: true
  start_deg: 37.06
  end_deg: -1.0
  period_s: 20.0
  shape: cosine
```

---

### `logging`

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `log_dir` | str | `"logs"` | Directory for log files. Created automatically if it does not exist. |

Log files are named `stimulus_YYYYMMDD_HHMMSS.csv` and written to `log_dir`.

---

## Timing model

```
display_hz = 60    ←  pygame renders at this rate
stimulus_hz = 10   ←  stimulus state updates at this rate
frames_per_tick = 60 / 10 = 6
```

Each stimulus "tick" is computed once and held for `frames_per_tick`
consecutive display frames. The sinusoidal S2 flicker is **sampled at
`stimulus_hz`** — this is a sample-and-hold approximation of the
continuous waveform.

**Nyquist limit:** the highest flicker frequency that can be correctly
represented is `stimulus_hz / 2`. Setting `flicker_hz` above this value
will produce aliasing. The code detects this, prints a warning, and
clamps the frequency automatically.

| `stimulus_hz` | `frames_per_tick` (at 60 Hz) | Max flicker |
|---------------|------------------------------|-------------|
| 60 | 1 | 30 Hz |
| 30 | 2 | 15 Hz |
| 20 | 3 | 10 Hz |
| 15 | 4 | 7.5 Hz |
| 12 | 5 | 6 Hz |
| **10** | **6** | **5 Hz** |
| 6 | 10 | 3 Hz |

---

## Log file format

One CSV row is written per stimulus tick plus one row for every keyboard
event. At 10 Hz for a 5-minute run this produces ~3 000 rows.

| Column | Description |
|--------|-------------|
| `tick_index` | Integer tick counter since stimulus start |
| `display_frame` | Integer display frame counter |
| `timestamp_s` | Seconds since stimulus start (float, 4 d.p.) |
| `wall_clock` | Absolute time HH:MM:SS.fff |
| `event` | `START` / `TICK` / `FLICKER_TOGGLE` / `MODE_CHANGE` / `FREQ_CHANGE` / `QUIT` / `RUN_END` |
| `s2_lum` | S2 luminance rendered this tick [0, 1] |
| `s2_mode` | `"square"` or `"sine"` |
| `s2_hz` | Flicker frequency in Hz |
| `s2_flickering` | `True` or `False` |
| `d1_deg` | Current left gap in degrees (negative = overlap) |
| `d2_deg` | Current right gap in degrees |
| `s1_width_deg` … | Fixed S1 parameters |
| `s2_width_deg` … | Fixed S2 parameters |
| `s3_width_deg` … | Fixed S3 parameters |
| `bg_lum` | Background luminance |
| `gamma` | Gamma correction value |
| `stimulus_hz` | Stimulus update rate |
| `display_hz` | Display refresh rate |
| `monitor_index` | Index of stimulus monitor |
| `run_duration_s` | Configured run duration |

**Loading the log in Python:**
```python
import pandas as pd
df = pd.read_csv("logs/stimulus_20250528_143012.csv")

# Plot S2 luminance over time
df.plot(x="timestamp_s", y="s2_lum")

# Find all overlap events
overlapping = df[df["d1_deg"].astype(float) < 0]
```

---

## File overview

```
stimulus.py        Main script — all stimulus logic
config.yaml        Default configuration
test_config.yaml   Test run: flanker sweep + sinusoidal flicker
requirements.txt   Python dependencies
logs/              Auto-created; CSV log files written here
```

---

## Troubleshooting

**Flankers appear at the wrong position**
- Confirm `width_cm` matches the **physical** screen width (not the bezel).
- In portrait mode use the **short** physical side for `width_cm` and the
  **short** pixel dimension for `resolution_x`.
- Make sure you are passing the correct config file:
  `python stimulus.py test_config.yaml`

**Warning: flicker_hz exceeds Nyquist**
- Increase `stimulus_hz` to a value that divides `display_hz` and gives
  a Nyquist limit above your target flicker frequency.
- Example: for 8 Hz flicker at 60 Hz display, use `stimulus_hz: 20`
  (Nyquist = 10 Hz, frames_per_tick = 3).

**Stimulus appears on the wrong monitor**
- Run `python stimulus.py --list-monitors` and set `monitor_index`
  accordingly.
- Set `fullscreen: true` for reliable placement on the target display.

**Control panel window not visible**
- It opens at position `+40+40` on the primary monitor. If it is hidden
  behind another window, click its taskbar entry to bring it forward.

**pygame errors on macOS**
- Test with `python -m pygame.examples.aliens` first to confirm pygame
  can access your display.

**pygame errors on Linux**
- Install SDL dependencies: `sudo apt install python3-dev libsdl2-dev`

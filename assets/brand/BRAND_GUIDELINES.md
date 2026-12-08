# Citta Brand & Motion Guidelines

**Mark Name:** `Sculpted Aperture` (Humanist Lowercase `c` + Thought Core + Recall Beacon)  
**Tagline:** `never forget your mind`  
**License:** `Apache-2.0` (see [`../../LICENSE`](../../LICENSE))

---

## 1. Symbol Anatomy

- **Aperture (`#14181C` Daylight / `#F3F2EC` OLED):** A bespoke, calligraphically modulated lowercase `c` whose open curve acts as a calm memory vessel.
- **Thought Core (`#D71921`, Signature Crimson):** The captured spoken thought resting inside the aperture cavity.
- **Recall Beacon (`#0E7C7B` Daylight / `#5BC0B4` OLED):** The quiet secondary dot at the lower aperture mouth representing active listening and memory recall.

---

## 2. Master Files

| File | Purpose |
|---|---|
| `citta-mark.svg` | Primary full-color standalone symbol (`Paper Light` / Daylight) |
| `citta-mark-dark.svg` | Reversed full-color standalone symbol (`OLED Matte`, optically thinned 4%) |
| `citta-mark-small.svg` | Optical small-size cut (`16–32 px`, weighted +14% with enlarged beacon gap) |
| `citta-mark-mono-black.svg` / `white.svg` | Single-color print, watermark, and high-contrast monochrome uses |
| `citta-wordmark.svg` / `-dark.svg` | Standalone pure-vector geometric-humanist lowercase `citta` wordmark (zero `<text>`) |
| `citta-lockup-horizontal.svg` / `-dark.svg` | Primary horizontal lockup (`symbol` + `citta` wordmark) |
| `citta-hero-banner.svg` | Stacked dark hero banner for README and release pages |
| `../icons/` | Production `citta-app-icon.svg`, `favicon.svg`, `favicon.ico`, `icon-192.png`, `icon-512.png`, `favicon-{16,32,48}.png` |

---

## 3. Adaptive Omarchy Theme Harmony

The static Android launcher icon and external brand assets always use the flagship OLED colorway (`#000000` canvas, `#F3F2EC` aperture, `#D71921` core, `#5BC0B4` beacon). Inside the Android application header, the focal dots harmonize with the owner's active 1dp minimal-border theme:

| Theme | Canvas | Surface | 1dp Border | Primary Ink | Focal Core | Recall Beacon |
|---|---|---|---|---|---|---|
| **OLED Matte** | `#000000` | `#0B0C0E` | `#242730` | `#F3F2EC` | `#D71921` | `#5BC0B4` |
| **Pale Blue** | `#0E141D` | `#131B27` | `#88C0D0` | `#E8F1F8` | `#88C0D0` | `#5E81AC` |
| **Pale Green** | `#141B17` | `#1B241F` | `#A7C080` | `#EBF3EC` | `#A7C080` | `#6B927A` |
| **Gruvbox** | `#1D2021` | `#282828` | `#504945` | `#EBDBB2` | `#FB4934` | `#FABD2F` |
| **Paper Light** | `#F5F4EF` | `#FFFFFF` | `#CFCBC0` | `#14181C` | `#D71921` | `#0E7C7B` |

---

## 4. Clear Space & Motion

- **Clear Space:** Maintain padding at least equal to the diameter of the Thought Core dot (`48` units on the `256×256` grid) on all four sides.
- **Minimum Size:** `16 × 16 px` digital (use `citta-mark-small.svg` below `32 px`).
- **Continuous Loop Motion:** Gentle `3.6 s` breathing cycle on the Thought Core dot (`scale 0.94 ↔ 1.06`, subtle halo `0.10 ↔ 0.34`) counter-phased with a calm luminescence pulse on the Recall Beacon (`alpha 0.55 ↔ 1.0`). When `prefers-reduced-motion` / Android animator scale `0` is active, render the static mark cleanly with zero motion.

# LG 32GS95UE — Full-Width `3840 × 1080 @ 480 Hz` Anamorphic Gaming Playbook

## Why This Works (Live-Verified on DisplayPort `GSM780F`)
In **Dual Mode (480 Hz)** on the tested LG 32GS95UE DisplayPort (`GSM780F`, `v2 Stage A+B`) configuration, macro photography confirmed that the panel drives **all 3,840 physical RGB 4:4:4 columns independently** while pairing rows vertically (`1080` logical rows spanning `2160` physical OLED rows).

- **Logical Pixel Aspect Ratio (PAR):** `0.5` (`1` physical column wide × `2` physical rows tall).
- **Resulting Physical Geometry:**
  - Fullscreen `3840 × 1080` fills the entire **`16:9`** glass (`3840 / (1080 × 2) = 16:9`).
  - Therefore, a standard `32:9` framebuffer appears **2× stretched vertically** unless either:
    1. The game renders directly to `3840 × 1080` with an explicit **`16:9` projection / aspect override**, **OR**
    2. An external shader performs a **vertical-only 2:1 downsample** (`3840 × 2160 → 3840 × 1080`) leaving all `3,840` horizontal columns untouched `1:1`, **OR**
    3. A `2.40:1` or `32:9` framebuffer is vertically squashed 2:1 into centered rows with **true-black OLED bars**.

---

## Method 1: Native `3840 × 1080 @ 480 Hz` (No Extra Shader Pass)

Use this whenever a game allows setting **Aspect Ratio = `16:9`** independently of framebuffer resolution. Because the GPU renders `3840 × 1080` (`4.15 MP`) directly to the display without an extra post-process compositor pass, you keep native DirectFlip / Fullscreen presentation alongside `FBL_FLOCK` and `0-frame` T-CON delay. *(Note: actual end-to-end latency still depends on the game engine, GPU driver queue, and OS presentation mode.)*

### Example Engine / Tool Approaches (Verify Per Game Patch)
| Game / Engine | Typical `16:9` Projection Approach on `3840 × 1080` | Notes |
|---|---|---|
| **Counter-Strike 2 (`Source 2`)** | Video → Display Mode: `Fullscreen` (`3840×1080 @ 480 Hz`) → Aspect Ratio: **`16:9`** | Verify current patch behavior and HUD scaling after updates. |
| **Overwatch 2** | Video → Resolution: `3840×1080 (480)` → Aspect Ratio: **`16:9`** | Verify aspect override remains unlocked in current build. |
| **Source 1 / id Tech / Quake-style engines** | Engine aspect cvars (e.g., custom width/height + `16:9` aspect override where supported) | Verify mouse yaw/pitch scaling in-game. |
| **Single-player DX11/DX12 titles (Special K)** | Set `3840 × 1080`, then test Special K Aspect Ratio Override (`16:9` / `1.7778`) | **Do NOT inject Special K or ReShade into anti-cheat multiplayer games** (Vanguard, Ricochet, EAC, BattlEye). |

### Mouse Sensitivity & Desktop Cursor Note
- **3D First-Person Aim:** Raw-input camera rotation is driven by each game's yaw/pitch factors and FOV; verify that your game's vertical/horizontal sensitivity scaling remains comfortable once projection is set to `16:9`.
- **2D Menus / Desktop Cursor:** Because `1080` logical rows span twice the physical height per logical pixel (`2` physical rows per logical row vs `1` physical column per logical column), a raw 2D Windows cursor travels **2× faster vertically in physical centimeters** than horizontally. Keeping Windows desktop at stock `1920 × 1080 @ 480 Hz` and switching to `3840 × 1080 @ 480 Hz` only for games avoids 2D desktop stretch.

---

## Method 2: External `16:9` Downsample via Magpie (`Anamorphic_V2to1_3840x1080.hlsl`)

Magpie uses Windows Graphics Capture (external capture without injecting DLLs into the game process). *(Note: always verify anti-cheat compatibility and full 480 Hz DirectFlip / tearing behavior on your specific game and Windows version; no external capture tool can guarantee universal anti-cheat policy acceptance.)*

### Step-by-Step Setup
1. **Install Shader:** Copy `Anamorphic_V2to1_3840x1080.hlsl` (in this folder) into Magpie's `effects\` folder. *(Note: verify shader compilation against your installed Magpie v0.11+ release.)*
2. **Create a Magpie Scaling Mode:**
   - Open Magpie → **Scaling modes** → **New scaling mode** → add **`Anamorphic_V2to1_3840x1080`**.
   - Set the effect's scaling preset to **`Fill`** so Magpie targets the full `3840 × 1080` output buffer (verify with the test overlay that `OUTPUT` fills all 3,840 columns and 1,080 logical rows).
   - Recommended parameters:
     - **Vertical Filter:** `0` (`2-Tap Box` — linear-light, zero ringing, recommended default) or `1` (`4-Tap Lanczos2` with **Anti-Ringing Clamp = `1`**).
     - **Color Space (IMPORTANT — match your pipeline!):**
       - `0` = **SDR sRGB** (sRGB decode → linear filter → sRGB encode)
       - `1` = **HDR scRGB (Linear FP16, Unclipped)** — standard Windows HDR desktop / WGC capture; filters linearly with **zero `>1.0` highlight clipping**.
       - `2` = **HDR10 PQ (ST 2084)** — decodes ST 2084 PQ to linear light, filters linearly, and re-encodes ST 2084 PQ (avoids nonlinear PQ highlight darkening).
     - **Aspect Mode:** `0` (`Auto Fill 16:9`) for `3840×2160` / `2560×1440` / `1920×1080` inputs.
3. **Low-Latency Magpie Settings:**
   - **Capture method:** `Graphics Capture` (test independent flip / 480 Hz pacing on Windows 11 22H2+).
   - **3D Game Mode:** **ON**
   - **Allow tearing (Disable V-Sync):** **ON**
   - **Capture title bar:** **OFF**
4. **Window Size Tip:**
   - The `1:1` horizontal integer `Load()` fast path activates when the captured window is exact `3840 × 2160` (or exact `3840 × even_height` in Letterbox mode). Note that Windows often clamps borderless/windowed height to the `1080`-row desktop height unless the game or a window-sizing utility explicitly creates a `3840 × 2160` client surface; for smaller `16:9` windows (e.g. `1920 × 1080`), the shader uses its linear-light fallback path.
   - Toggle `Show Test Overlay = 1` briefly to confirm the cyan circle looks physically round and the top-left patch shows crisp 1-px vertical stripes.

---

## Method 3: True-Black OLED Ultrawide (`2.40:1` & `32:9`) at 480 Hz

Because WOLED pixels emit zero light on black bars, paired-row Dual Mode supports clean centered ultrawide formats:

- **Cinema Ultrawide (`2.40:1`, `3840 × 1600` physical — often marketed as "21:9"):**
  - Run a `3840 × 1600` window → Magpie with `Anamorphic_V2to1_3840x1080.hlsl`, `Fill`, **`Aspect Mode = 1 (True-Black OLED Letterbox)`**.
  - Maps `1600` source rows → `800` centered logical rows = **`1600` physical OLED rows** + `280` physical black rows top & bottom.
- **Super-Ultrawide (`32:9`, `3840 × 1080` physical):**
  - **Option A (Magpie):** Windowed `3840 × 1080` with `Aspect Mode = 1` → `540` centered logical rows = `1080` physical OLED rows.
  - **Option B (ReShade, single-player / non-anti-cheat only):** Native `3840 × 1080 @ 480 Hz` with `Anamorphic_3840x1080_480Hz.fx` (in this folder), `Anamorphic Vertical Mode = True 32:9 Letterbox`, and `Color Space` matched to your swapchain (`SDR sRGB`, `HDR scRGB`, or `HDR10 PQ`).

---

## Quick Timing Reference (CRU & Optional `v3.0-T` Firmware EDID)
| Interface | Active | Refresh | `HT` (`HBlank`, `FP / SW / BP`, `Pol`) | `VT` (`VBlank`, `FP / SW / BP`, `Pol`) | Pixel Clock | `f_H` | Status |
|---|---|---|---|---|---|---|---|
| **DisplayPort (`GSM780F`)** | `3840 × 1080` | `480.00 Hz` | `4000` (`160`, `8 / 32 / 120`, `+`) | `1185` (`105`, `45 / 8 / 52`, `-`) | `2275.20 MHz` | `568.80 kHz` | **Live-Verified via CRU on Tested DP System** |
| **HDMI 2.1 (`GSM780E`)** | `3840 × 1080` | `480.00 Hz` | `4224` (`384`, `8 / 32 / 344`, `+`) | `1185` (`105`, `45 / 8 / 52`, `-`) | `2402.61 MHz` | `568.80 kHz` | **HOLD — Structurally Verified, Untested on Live HDMI/DSC** |

> **Note on EDID Compatibility (`--dp-only` Recommended):**
> Both DP and HDMI EDIDs use DisplayID v1.2 Type I non-preferred timing (`flags = 0x04`, 16:9 image aspect) while keeping the stock `1920 × 1080 @ 480 Hz` preferred timing untouched. Base EDID `0xFD` range limits inherit stock horizontal-frequency caps (`510 kHz` DP / `255 kHz` HDMI) because base EDID 1.3/1.4 cannot represent `568.8 kHz`; modern DisplayID parsers use the DisplayID descriptor, though strict legacy parsers may ignore it. Use `--dp-only` until HDMI 2.1 DSC negotiation is tested live.
>
> **Note on LG OSD `DAS Mode: OFF` vs Isolated `0x46F59C` Fix:**
> On custom `v2` firmware, the shared helper `0x420F71` checks `reg[0x007F] & 0x50 == 0x50`, causing the OSD header to display `DAS Mode: OFF` even while Service Menu reports `FBL_FLOCK` and T-CON bit 6 (`0x40`, 0-frame) is set. Because `0x420F71` is also called by operational panel-control routines (`0x4218E2` and `0x4252DE`), our audited `v3` builders leave `0x420F71` **100% stock** and redirect ONLY the isolated OSD status caller at `0x46F59C` to a helper testing `(reg[0x007F] & 0x40) != 0` (and can be skipped entirely with `--skip-das-osd-fix`).

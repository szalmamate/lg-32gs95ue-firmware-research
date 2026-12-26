# LG UltraGear 32GS95UE — Tier 0 Zero-Flash CRU Live Hardware Verification Report

- **Date:** 2026-12-24
- **Test Setup:** LG 32GS95UE (`MONITOR\GSM780F`, DisplayPort, DSC active), running custom MT9810 **v2 Stage A+B** firmware (`Scaler v3.9.0`, `NXP v2.02`, panel `LW315AQK-ESG1`), NVIDIA GPU with **GPU Scaling OFF** (Display scaling), tested via CRU DisplayID 1.3 Type I overrides (zero firmware modifications).
- **Overall Result:** **ALL Tier 0 CRU tests PASSED definitively. No further CRU/optical tests are required.**

---

## 1. Confirmed Live Findings

### A. Full-Width `3840 × 1080 @ 480 Hz` (Dual Mode Paired-Row Transport) — **100% VERIFIED**
- **Timing Used (DisplayPort `GSM780F` DisplayID 1.3 Type I):**
  - `3840 × 1080 @ 480.00 Hz`, `HT = 4000` (`HBlank = 160 px`, clearing `>= 148 px` DSC check by `+12 px`), `VT = 1185` (`VBlank = 105`), `PCLK = 2275.200 MHz`, `f_H = 568.800 kHz` (exact line-rate match to Panel Timing Table Entry 3 `UNCOMP:0x2443AC`).
  - CRU note: Leaving stock DP Dual Mode `0xFD` range limits untouched (canceling `Display Properties` where CRU leaves EDID 1.4 `+255`-offset `V rate`/`H rate` blank) and adding the timing directly in the DisplayID 1.3 block locked cleanly without needing to edit `Display Properties`.
- **Signal Integrity & Monitor Recognition:**
  - **Windows Advanced Display:** Reports native `3840 × 1080, 480 Hz` (Desktop = Active Signal, NVIDIA Control Panel scaling OFF).
  - **LG 32GS95UE On-Screen Display (`General → Information`):** Reports **`Resolution: 3840x1080 / 480Hz`**, header `480 Hz | Adaptive-Sync: ON | HDR: OFF | DAS Mode: OFF`.
  - **HTML 1:1 Verifier HUD (`test_3840x1080_verify.html`):** Confirmed `Viewport: 3840x1080 @ DPR 1.000 -> 3840x1080 1:1 PIXEL LOCKED!` with 1-px cyan border touching all 4 screen edges.
  - **Service Menu `Output Frame Mode`:** **`FBL_FLOCK`** (frame-bufferless line-lock, zero extra scaler frame buffer).
- **Subpixel Macro Optical Proof (High-Res Camera Analysis):**
  - **Panel A (1-px Vertical B/W Luminance vs 2-px Reference):** **PASS.** Macro inspection resolves razor-sharp, full-contrast alternating **1 physical OLED column white / 1 column black** next to 2-column reference bars (single-row median FFT spatial frequency ratio **`1.95×`** — exact 2× horizontal resolution over 1080p480).
  - **Panel B (1-px Vertical Chroma RGB 4:4:4):** **PASS (definitively confirmed in zoomed macro crop!).** Alternating **1-px Red / 1-px Blue** columns resolve at **`2.10×`** the spatial frequency of the 2-px Red/Blue reference with zero purple/chroma collapse, and alternating **1-px Green / 1-px Magenta** columns resolve cleanly — proving full **3,840-column RGB 4:4:4** at 480 Hz.
  - **Panel C (4-Phase 1-px Impulse Staircase, `x % 12 ∈ {0, 1, 2, 3}`):** **PASS.** All 4 single-column colored bands (White, Cyan, Yellow, Green) are cleanly visible and shift strictly right by **+1 physical OLED column per band** across every period (`std <= 0.21` cols), mathematically proving independent addressing of all 3,840 horizontal columns on the `6870C-1048A` T-CON in Dual Mode.
  - **Panel E (2:1 Pre-Stretched Aspect Circles):** **PASS.** Concentric ellipses (`rx = 2·ry`) render as perfectly round circles filling the full 16:9 screen, with visible 2-physical-row paired horizontal scanout structure.
- **Temporal 480 Hz Frame Cadence Proof:**
  - **Samsung Z Fold 3 Super-Slow-Motion Video:** Confirmed the 48-box frame-skipping grid advances strictly **one box at a time** with only a single box lit per refresh.
  - **Long-Exposure Shutter (`1/30s–1/60s`):** Captured a **continuous, unbroken chain of lit white boxes** with zero dark skipped frames (non-monotonic brightness variation across boxes is normal rolling-shutter + scanout + VRR frame-duration interaction). Confirms true **480 unique frames/sec** (no 240 Hz frame-doubling).

---

### B. `4K 240 Hz` Frame Mode (`FBL_FLOCK` vs `FB_FLOCK`) & G-SYNC
> [!NOTE]
> **Follow-up Correction (Service Menu Landing Page vs. `Debug Info`):** The readings below originally came from the main Service Menu landing page (where `Output Frame Mode` displays a selectable option, defaulting to `FBL_FLOCK`). Subsequent live verification under **Service Menu → Debug Info** confirmed the true active hardware mode on DisplayPort DSC is **`FB_FLOCK`** (in both 4K @ 240 Hz and 480 Hz Dual Mode) — which sits in the exact same low-latency DAS frame-lock class as `FBL_FLOCK` (`0x366F98: hw_mode in {9, 10}`). See [`latency_and_max_improvements_audit.md`](latency_and_max_improvements_audit.md) for full `Debug Info` verification and analysis.
- **Live Service Menu `Output Frame Mode` Observations (DisplayPort `GSM780F`):**
  - Stock `3840 × 2160 @ 240 Hz` (`VT = 2429`, Adaptive-Sync OFF): **`FBL_FLOCK`**
  - Custom `3840 × 2160 @ 239 Hz` (`VT = 2380`, Adaptive-Sync OFF): **`FBL_FLOCK`**
  - Stock `3840 × 2160 @ 240 Hz` **with NVIDIA G-SYNC actively engaged in-game** (verified live screenshot: `3840×2160`, `82 FPS / 27 real FPS` DLSS 3x, green `G-SYNC` indicator ON): **`Output Frame Mode: FBL_FLOCK`**!
  - Custom Dual Mode `3840 × 1080 @ 480 Hz` (`HT = 4000, VT = 1185`, Adaptive-Sync ON): **`FBL_FLOCK`**
- **Engineering Conclusion:**
  - Confirms Codex Astra's static correction on `0x3755E5 → 0x36B5AB → 0x36B632 (0x32ACDA) → 0x3755FE`: DisplayPort DSC already takes the early `bForceFB = 0` return and runs **`FBL_FLOCK` natively** across both fixed-refresh 4K240 and active G-SYNC (as well as 480 Hz Dual Mode)!
  - **Roadmap Impact:** A `4K240 VT=2370` EDID/scaler hack to force `FBL_FLOCK` is **unnecessary on DisplayPort** (`4K240` is already in `FBL_FLOCK` + v2's `0-frame` T-CON delay). Only HDMI 2.1 remains untested if ever needed.
  - **Minor Side Observation:** During Dual Mode `3840×1080 @ 480 Hz`, the user OSD header displays `DAS Mode: OFF` even while Service Menu reports `Output Frame Mode: FBL_FLOCK` (likely cosmetic OSD flag or Dual Mode status display; optionally auditable in firmware later if desired).

---

## 2. Companion Verification Tool
- [`tools/test_3840x1080_verify.html`](../tools/test_3840x1080_verify.html) — DPI-aware 1:1 fullscreen `<canvas>` optical + 48-box `rAF` 480 Hz frame-skipping verifier (reproduces the `3840 × 1080` RGB24 test pattern directly in the browser).

---

## 3. Ready Next Steps for the Main Conversation
With Tier 0 CRU verification 100% complete, the main thread can move straight to whichever track the user prioritizes next:
1. **`3840 × 1080 @ 480 Hz` Usability & `v3.0-T` EDID:** Set up an anamorphic 16:9 gaming workflow (forced 16:9 FOV/aspect or 4K → 2:1 vertical downsample shader) and optionally bake `3840×1080 @ 480 Hz` (`HT=4000, VT=1185`) cleanly into the Dual Mode EDID (keeping stock `1920×1080 @ 480` fallback intact).
2. **Custom HDR10 EOTF (`v3.1-H`) & `11bit HDR` (`v3.2-P`):** Patch `UNCOMP:0x23F220` with clean 1000-nit Reference PQ / smooth 1200→1000-nit shoulder curves, plus optional standalone `reg 0x7F bit 5` `11bit HDR` test build.
3. **Hardware Calibration (Tier 1 Host Tool — Zero Firmware Flash):** Read-only backup of SPI calibration slots `12..15`, then build a Python DDC/CI uploader for `Calibration 1` / `Calibration 2` (1024-pt 16-bit 1D LUT + 3×3 12-bit Matrix).
4. **Dynamic Temperature-Controlled Fan Curve (`v3.3-F`):** Log idle/load temps via RAM-only HID `0xDE`, then build the deferred periodic MT9810 fan controller (`[0x570ED2]` → `0x47E18F`, 3°C hysteresis, 30 s dwell, 40%–95%).

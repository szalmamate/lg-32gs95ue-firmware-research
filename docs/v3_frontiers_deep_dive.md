# LG UltraGear 32GS95UE — Deep-Dive Engineering Blueprint: Full-Width `3840×1080@480Hz` & 4K240 Latency / Custom HDR / Hardware Calibration / Dynamic Fan (`v3_frontiers_deep_dive.md`)

- **Scope:** Strictly static, read-only reverse engineering of stock V3.9.0 (`MT9810` AP + `UNCOMP` flash), NXP LPC11Uxx v2.02 MCU firmware, and `LGProtocolEngine.dll` / `LGMonitorDDCCISDK.dll`, independently cross-checked with an engineering design review.
- **Status:** Historical research blueprint completed prior to live verification and `v5.0`.

> [!NOTE]
> **Live Hardware Follow-Up Summary:** Subsequent live testing and `v5.0` builds resolved every track explored below:
> - **Full-Width `3840×1080 @ 480 Hz`:** 100% live-verified via macro photography & 960 fps slow-mo ([`tier0_cru_live_verification_report.md`](tier0_cru_live_verification_report.md)) and baked into the `v5.0` DP Dual Mode EDID (`VT=1187`) alongside DSC-safe `2560×1440 @ 480 Hz` (`VT=1584`).
> - **`4K240` Latency:** Live Service Menu `Debug Info` confirmed DisplayPort DSC runs **`FB_FLOCK`** (same low-latency DAS class as `FBL_FLOCK`); see [`latency_and_max_improvements_audit.md`](latency_and_max_improvements_audit.md).
> - **HDR10 EOTF:** Live testing confirmed raising the tonemapper ceiling to 1,000 nits made midtones darker overall on this panel, so `v5.0` keeps 100% stock 600-nit 10-bit HDR10.
> - **Dynamic Fan Curve:** Live read-only probing with [`tools/log_thermal_hid.py`](../tools/log_thermal_hid.py) proved the NXP board `I2C 0x48` sensor reads `255 °C` (unpopulated on retail units), so `v5.0` preserves the stock `40%` boot fan duty.

---

## Executive Summary & Prioritized Matrix

Both frontiers share a unifying architectural discovery in the stock V3.9.0 panel timing table (`UNCOMP:0x2442E0`, stride `0x44`):

$$
3840\times2160\text{ @ }240\text{ Hz (Entry 0)} \;\longleftrightarrow\; 3840\times1080\text{ @ }480\text{ Hz (Entry 3)}
$$

$$
H_{\text{Total,panel}} = 4416,\quad f_H = 568.800\text{ kHz},\quad DCLK_{\text{panel}} = 2511.8208\text{ MHz}
$$

Because both modes carry the **exact same active pixel rate (`1.990656 Gpixels/s`)**, line frequency (`568.800 kHz`), and panel V-by-One DCLK (`2511.821 MHz`), and because your v2 macro photography already proved the `6870C-1048A` T-CON preserves independent horizontal pixel samples in Dual Mode (pairing rows vertically, not columns horizontally), **four of the five upgrades can be tested live first with ZERO firmware flashing** via CRU, USB HID (`0xDE`/`0xDF`), and DDC/CI!

| # | Frontier / Upgrade | Zero-Flash Testable First? | Feasibility | Expected Payoff | Risk | Recommended Delivery |
|---:|---|---|---|---|---|---|
| 1 | **`4K240` Matched-Line Timing (`VT=2370`) -> `FBL_FLOCK` Check** | **YES (CRU tonight)** | **High** (timing test); **Medium** (FBL switch) | Up to **~4.1 ms** lower 4K240 lag if `FB_FLOCK -> FBL_FLOCK` triggers | **Very Low** (CRU) | CRU test first -> optional EDID v3.0-T |
| 2 | **Full-Width `3840×1080 @ 480 Hz` (`VT=1185`)** | **YES (CRU tonight)** | **Medium–High** | **2× horizontal sharpness** at 480 Hz, same panel DCLK/line rate | **Low** (CRU) / **Medium** (EDID flash) | CRU test + anamorphic 16:9 game/shader -> optional EDID v3.0-T |
| 3 | **Hardware Calibration (`Calibration 1`/`2`: 1024-pt 16-bit 1D LUT + 3×3 12-bit Matrix)** | **YES (DDC/CI / USB HID)** | **High** (1D LUT + 3×3 Matrix LIVE; **17³ 3D LUT is STUBBED** in HAL) | True monitor-resident sRGB/P3 clamp, D65, Gamma 2.2/2.4 with zero GPU banding | **Low–Medium** (writes calibration SPI slots; backup first!) | **Host-side Python DDC/CI uploader** (no scaler firmware flash needed!) |
| 4 | **Custom HDR10 EOTF (`UNCOMP:0x23F220`) + `11bit HDR` (`reg 0x7F bit 5`)** | Read-only check first | **High** (EOTF) / **Unknown** (11-bit optical effect) | Accurate PQ 1000-nit hard-clip or smooth 1200->1000 nit roll-off without 600-nit clip | **Medium** (requires colorimeter validation) | v3.1-H (HDR EOTF) + v3.2-P (separate `11bit HDR` toggle) |
| 5 | **Dynamic Temperature-Controlled Fan Curve (MT9810 Cave -> NXP `0xF0 0x02`)** | **YES (USB HID `0xDE`/`0xDF` thermal logging tonight)** | **High** (zero NXP MCU flashing!) | Quieter idle / stronger sustained HDR cooling using NXP's `I2C 0x48` sensor | **Medium** (must respect NXP ramp/watchdog quirks!) | v3.3-F (deferred periodic task in MT9810, never inside RX ISR) |

---

## Part 1 — Full-Width `3840 × 1080 @ 480 Hz` (Paired-Row Transport)

### 1.1 Exact Firmware Evidence (`UNCOMP` EDIDs, Dual Mode Switcher, DSC & HSP)
1. **All 13 Stock LG EDIDs Located in `UNCOMP`:**
   - **HDMI 2.1 (`GSM780E`, pointer table `UNCOMP:0x242F40`):**
     - `flash 0x0736BC` (`VA 0x24263C`, 512 B): 4K240 VRR (`HDMI2.1 FRL6, VRR 48–240, DSC 1.2a @ FRL6`, `DID-TI 3840×2160 @ 240.02 Hz, HT=4224, VT=2429, PCLK=2462.66 MHz`, `Pmax=2480 MHz`).
     - `flash 0x073DBC` (`VA 0x242D3C`, 512 B): **Dual Mode** (`HDMI2.1 FRL6, VRR 48–480, DSC 1.2a @ FRL6`, `DID-TI 1920×1080 @ 480.00 Hz, HT=2304, VT=1387, PCLK=1533.91 MHz`, base `Pmax=1400 MHz`).
   - **DisplayPort (`GSM780F`, pointer table `UNCOMP:0x2438F8`):**
     - `flash 0x073FF4` (`VA 0x242F74`, 384 B): 4K240 FreeSync (`DID-TI 3840×2160 @ 240.08 Hz, HT=4000, VT=2429, PCLK=2332.66 MHz`, `Pmax=2350 MHz`).
     - `flash 0x0747F4` (`VA 0x243774`, 384 B): **Dual Mode** (`DID-TI 1920×1080 @ 480.17 Hz, HT=2080, VT=1387, PCLK=1385.27 MHz`, `Pmax=1400 MHz`).
2. **No `1920`-Width Lockout Found in Dual Mode Switcher or DSC Checks:**
   - **Dual Mode T-CON Switcher (`0x423477`):** Checks target `VFreq` against `0x12C0` (`4800` = 480.0 Hz at `0x4234E2`) — it does **not** restrict `HActive` to `1920`.
   - **MT9810 DSC Splitter Blanking Check (`0x3368A0..0x336900`):** Activates when `HActive > 3000` (`bg.sfgtui r3, 0x0BB8` at `0x3368EF`) and enforces `HBlank >= 0x8C (140)` or `0x94 (148)` pixels (`"[DSC ERROR] Blanking is too small"` at `0x3368D6`).
   - **MT9810 DSC PPS HDE Check (`0x34FD60..0x34FDE8`):** Only verifies `PPS HDE == measured RX HDE` (no `1920` cap).
   - **Horizontal Scaler (`SC_BK23`/`SC_BK81` & `PQ_LoadScalingTable` `0x3DA814`):** When `src_width == 3840 == dst_width`, HSP operates 1:1 with zero horizontal upscaling kernel — and **zero conflict** with our v2 Stage B integer-scaling cave (which only triggers on `src == 1920 && dst == 3840`).
   - **T-CON Horizontal Independence Proof:** Your v2 macro photo (`v2_integer_1080p480.jpg`) vs stock bilinear blur proved adjacent odd/even physical columns inside the 3840-pixel Dual Mode transport display independent luminance levels — confirming the `6870C-1048A` T-CON pairs **rows vertically**, not columns horizontally.

### 1.2 Exact Recommended Timings (Unified `568.800 kHz` Clock Family)
Both modes require DSC for full-chroma RGB (`47.78 Gbps` at 8 bpc, `59.72 Gbps` at 10 bpc vs `25.92 Gbps` DP HBR3 / `42.67 Gbps` HDMI FRL6). Notice how `VT=1185` matches Entry 3's panel timing **exactly**:

| Parameter | DP `4K240` (Matched) | HDMI `4K240` (Matched) | DP `Full480` (Primary) | HDMI `Full480` (Primary) | DP `Full480` (Diag Control) |
|---|---:|---:|---:|---:|---:|
| Active | `3840 × 2160` | `3840 × 2160` | **`3840 × 1080`** | **`3840 × 1080`** | `3840 × 1080` |
| HTotal (`HBlank`) | `4000` (`160`) | `4224` (`384`) | **`4000` (`160`)** | **`4224` (`384`)** | `4000` (`160`) |
| VTotal (`VBlank`) | `2370` (`210`) | `2370` (`210`) | **`1185` (`105`)** | **`1185` (`105`)** | `1215` (`135`) |
| H FP / Sync / BP | `48 / 32 / 80` | `88 / 44 / 252` | `48 / 32 / 80` | `88 / 44 / 252` | `48 / 32 / 80` |
| V FP / Sync / BP | `3 / 8 / 199` | `3 / 8 / 199` | `3 / 8 / 94` | `3 / 8 / 94` | `3 / 8 / 124` |
| Input PCLK | `2275.200 MHz` | `2402.611 MHz` | **`2275.200 MHz`** | **`2402.611 MHz`** | `2332.800 MHz` |
| Input `f_H` | `568.800 kHz` | `568.800 kHz` | **`568.800 kHz`** | **`568.800 kHz`** | `583.200 kHz` |
| Panel `DCLK` | `2511.821 MHz` | `2511.821 MHz` | **`2511.821 MHz`** | **`2511.821 MHz`** | clamped (`~26` lines skew) |
| Margin over `148` px DSC check | `+12 px` | `+236 px` | `+12 px` | `+236 px` | `+12 px` |

- **Critical DSC & Usability Caveats (from Astra review):**
  1. **Test via CRU FIRST (zero flashing):** Enter Dual Mode, add the `3840×1080 @ 480 Hz` timing inside the **DisplayID Type I** block (10 kHz clock resolution — standard EDID DTDs cannot encode `> 655.35 MHz`), raise base Range `Pmax` to `2350 MHz` (DP) / `2480 MHz` (HDMI), keep stock `1920×1080 @ 480` as fallback. Note: HDMI gives `+236 px` DSC blanking margin (vs only `+12 px` on DP) and `42.67 Gbps` FRL6 headroom, making HDMI the cleanest first test if DP rejects it.
  2. **DSC Slice Height Trap:** A `16`-line DSC slice divides `2160` evenly (`135` slices) but leaves a remainder at `1080` (`67.5`); an `8`-line slice divides both cleanly (`270` and `135`). GPU drivers auto-negotiate slices via DPCD/HF-VSDB — never advertise fake DSC capabilities above silicon specs.
  3. **Non-Square Pixel Aspect Ratio (`PAR = 0.5`):** Because `3840×1080` (32:9 logical) stretches onto 16:9 physical glass (each logical row occupies 2 physical rows), standard Windows desktop text will look horizontally squeezed by 2×. For gaming, either:
     - Render at native `3840×1080` with **forced 16:9 camera FOV/projection** (best FPS + sharpness), OR
     - Render `3840×2160` -> **vertical-only 2:1 downsample shader** -> `3840×1080 @ 480` swapchain (universal 16:9 geometry + UI, zero horizontal aliasing; benchmark shader latency!).
  4. **Mandatory Verification Tests:** Confirm (a) Windows Active Signal = `3840×1080 @ 480 Hz` RGB 4:4:4, (b) alternating 1-px vertical B/W and R/B columns resolve cleanly on macro photo with zero horizontal pairing/chroma collapse, and (c) unique 480-frame counter / photodiode shows `2.083 ms` cadence (not 240 Hz frame-doubled).

---

## Part 2A — `4K240 FB_FLOCK` vs `FBL_FLOCK` Latency Elimination

### 2A.1 Exact Firmware Control Flow & Critical Polarity Check
- **Frame-Mode Enum Table (`0x552448`, `0x46F6CA`):**
  `0=NO_LOCK`, `1=FAST_LOCK`, `2=FB_FLOCK`, `3=FBL_FLOCK`, `4=FB_VTT_VAR`, `5=NO_LOCK_BW`, `6=LINEBUFFER`, `7=SYNC_MEMORY`, `8=FREERUN_MEM`, `9=MN_MEMORY`.
- **Frame-Mode Selector (`0x3C342C..0x3C37FD`):**
  - Initializes `r14 = 10` (FBL internal state), reads `bForceFB = 0x0C(xc_ctx)` (written by `0x37472B` from `0x3754F2`):
    - If `bForceFB != 0`: branches to `0x3C374B` -> sets `r14 = 11` (`FB_FLOCK`) or `9` (`FB_VTT_VAR`).
    - If `bForceFB == 0`: continues to `0x3C3435`, which calls `0x3FA045()` (`[0x24F95C]`) — note Astra verified a downstream branch at `0x3C36EF` can still assign `r14 = 11` depending on `0x3FA045` (`== 2`), so `bForceFB == 0` is necessary but must be live-verified in Service Menu!
- **FBL FIFO & DCLK Solver (`0x3754F2`, `0x36B5AB`, `0x372887`):**
  - `0x375586..0x3755E1`: If `Input_H != Panel_H` or `Input_V != Panel_V` (like `1920×1080` Dual Mode), returns `0` (`FBL_FLOCK`) immediately at `0x375597`!
  - If `Input_H == Panel_H && Input_V == Panel_V` (`3840×2160` 4K240, or `3840×1080` Full480): calls `0x36B5AB` (`0x3755E5`).
    - **Key subtlety Astra caught:** At `0x3755E9` (`bn.beqi r3, 0, 0x375602`), if `0x36B5AB` returns `0`, it enters the full line-buffer FIFO & DCLK solver (`0x375602..0x375B03`); if `0x36B5AB` returns `1` (e.g. qualifying DSC via `0x32ACDA` at `0x36B632`), it takes an early `return 0` path at `0x3755FE`!
  - Inside `0x375602..0x375B03`, the solver computes `DCLK_req = f_H_in × 4416`, clamps to `[2510.761, 2512.881] MHz`, and checks accumulated active-line skew against internal SRAM (`0x19000 * 97 / 100` at `0x37599F`, `0xC800 * 97 / 100` in `0x372887`):
    - **Stock 4K240 (`VT_in = 2429`):** `f_H_in = 582.96 kHz` -> `DCLK_req = 2574.35 MHz > 2512.88 MHz` -> clamps `DCLK` -> **`91.9 µs` (`~52.3` active output lines)** of mid-frame FIFO drift -> exceeds SRAM -> `FB_FLOCK`!
    - **Matched 4K240 (`VT_in = 2370`, Adaptive-Sync OFF):** `f_H_in = 568.800 kHz == f_H_out` -> `DCLK_req = 2511.8208 MHz` (dead center of `[2510.761, 2512.881]`) -> **`~0` lines drift**!

### 2A.2 Expected Latency Savings & Safe Validation Plan
- **Upper Bound:** Up to **~4.14 ms** (one 240 Hz frame = `4.167 ms` minus ~`16` lines = `28 µs`) if stock `FB_FLOCK` buffers a full frame; less (`~2.05 ms` or `<0.1 ms`) if stock `FB_FLOCK` already chases the write pointer with fractional-frame offset.
- **Zero-Flash CRU Test Tonight:** Add `3840×2160 @ 240.00 Hz` with `HT=4000, VT=2370` (DP) or `HT=4224, VT=2370` (HDMI), disable Adaptive-Sync, switch to it, and **open the Service Menu to read the live frame-mode string (`FBL_FLOCK` vs `FB_FLOCK`)!** Also test `VT=2369` and `VT=2371` to probe the ±1-line DCLK window.
- **Do NOT force-patch `0x3754F2` globally:** Bypassing FIFO protection risks tearing/corruption on VRR, HDR transitions, or clock drift. Only bake `VT=2370` into EDID (`v3.0-T`) AFTER CRU proves `FBL_FLOCK` stability and measured latency reduction.

---

## Part 2B — `11bit HDR` (`0x55FA60`) & Custom HDR10 EOTF

### 2B.1 `11bit HDR` (`0x55FA60`) — Exact Hardware Register
- **Getter (`0x420CCE`) & Setter (`0x421399`):** T-CON I2C Register **`0x7F`**, bitmask **`0x20` (bit 5)** — right between `ACL2` (`0x7F`, bit 4 = `0x10`) and `Frame delay` (`0x7F`, bit 6 = `0x40`).
- **v2 Safety Confirmed:** v2 writes `"Frame delay & ACL2"` using mask `0x50` (`0x420D69`/`0x421428`), so v2 **never touched** bit 5 (`11bit HDR`).
- **Zero Stock Callers:** Stock MT9810 V3.9.0 never writes `"11bit HDR"` automatically. Ideal quantization halves step size (`1024 -> 2048` levels, `+6 dB` SNR) for internal processing/dithering/gamma interpolation, though optical semantics on the `6870C-1048A` T-CON are unverified -> ship strictly as an **independent, reversible experimental build (`v3.2-P`)** validated with near-black PQ ramps (`0.1–10` nits).

### 2B.2 HDR10 TMO Engine (`0x3F6EA9`, `UNCOMP:0x23F220`, `AP:0x54AA6E`)
- **Primary Active Table (`UNCOMP:0x23F220`, `flash 0x0702A0`):**
  - Slot 0 (`hdr = 0x13`, PictureMode `19`, 524 B): 5 MaxCLL sub-tables (`600, 1000, 2000, 4000, 10000` nits, stride `52` B), all normalized to `Trg[11] = 600` (`0xFFC00000` full digital drive). Slot 1 (`0x23F42C`) holds `0xFF` sentinel.
- **Secondary Table (`AP:0x54AA6E`, 12 records × `0x68` B, `250..1100` nits) — Dormant in Stock:**
  - `0x3F6F3C..0x3F6F61` checks `[0x23F932]` (`flash 0x0709B2`): in stock it is **`0xFF`**, which **skips** `0x54AA6E` and stays on `UNCOMP:0x23F220`!
  - **CRITICAL TRAP IN `0x54AA6E[10/11]` (Astra verified):** If activated via `[0x23F932]` (`0..11`), `0x54AA6E` interpolates between `Trg1` (`100 -> 149` nits, 1.5× over-brightened) and **`Trg2` (`100 -> 347` nits, 3.5× over-brightened!!)** using `[0x570790]` (`0x425AA8`). Any custom curve using `0x54AA6E` MUST set `Trg1 == Trg2` and verify active runtime path!
- **Recommended Custom HDR10 Curves (`v3.1-H`, linear luminance knots calibrated to measured ~1000-nit small-window peak):**
  - **Profile A — Reference PQ 1000-nit Hard Clip (HGIG / accurate games):**
    - `Src = [0, 2, 10, 33, 55, 100, 200, 300, 600, 800, 1000, 10000]`
    - `Trg = [0, 2, 10, 33, 55, 100, 200, 300, 600, 800, 1000,  1000]`
  - **Profile B — Smooth 1200->1000-nit Gaming Shoulder (recommended first custom profile; unit slope up to 800 nits, smooth quadratic shoulder `800..1200`):**
    - `Src = [0, 2, 10, 100, 200, 400, 800, 900, 1000, 1100, 1200, 10000]`
    - `Trg = [0, 2, 10, 100, 200, 400, 800, 888,  950,  988, 1000,  1000]`
  - **Profile C — Cinematic 4000->1000-nit Shoulder (reference up to 600 nits):**
    - `Src = [0, 2, 10, 100, 200, 400, 600, 800, 1000, 2000, 4000, 10000]`
    - `Trg = [0, 2, 10, 100, 200, 400, 600, 750,  840,  960, 1000,  1000]`
  - *(Note: Raising `Trg[11]` from `600` -> `1000` restores true PQ midtones vs stock's brighter 600-nit normalization — i.e., `100`-nit PQ lands at the correct ~100 nits instead of being pushed ~1.67× brighter, while unlocking full 600–1000 nit specular detail without clipping! Measure with colorimeter across 1%/2%/10%/25%/100% windows and keep `Global luminance gain` constant.)*

---

## Part 2C — Live Hardware Calibration (`Calibration 1` / `Calibration 2`: 1D LUT + 3×3 Matrix vs Stubbed 3D LUT)

### 2C.1 Exact Firmware & Protocol Findings
1. **What IS 100% Live in Hardware (SPI Flash Slots `12, 13, 14, 15`):**
   - **3-Channel 1024-Entry 16-bit 1D LUT (`0x3F1D63 -> 0x3BF9F0 -> 0x324479`):** Stored at SPI flash `0xFF00C7` / `0xFF20C7` / `0xFF40C7` / `0xFF60C7` (`3 × 2048 B` at `+0x0000, +0x0898, +0x1130`), loaded into RAM `0x66EF58 / 0x66FF58 / 0x66F758`.
   - **3×3 Signed 12-bit Color Matrix (`0x3F1DD6 -> 0x3F1E48 -> 0x324AA2`):** `18` bytes (`9 × u16` signed-magnitude `0x1000`), programmed into `SC_BK25` (`0x258024`).
   - **Degamma / Post-Gamma (`0x3F1876`, `0x3F1A65`).**
2. **What is STUBBED Out (`17×17×17` 3D LUT):**
   - SPI flash sectors `0xFC0000 / 0xFC8000 / 0xFB0000 / 0xFB8000` (`3 × 0x2800 B`, `0x2662 = 9,826 B = 17³ × 2 B` per plane) ARE written by `0x41C54E` and read back by `0x41C6CB`, **BUT** the MT9810 HAL backend functions **`0x3F1848` (`Set3DLUTTable`), `0x3F184C` (`Enable3DLUT`), and `0x3F1850` are literally `bt.movi r3, 0; bt.jr r9` (stubbed out in V3.9.0)!**
   - Writing a 17³ `.cube` 3D LUT to SPI flash will NOT alter pixels on screen — **defer scaler-side 3D LUT work** (use GPU/shader 3D LUT if nonlinear WOLED volume mapping is needed).
3. **Live DDC/CI & USB HID Calibration Interface (Zero Scaler Firmware Flash Needed!):**
   - Confirmed in both `LGProtocolEngine.dll` (`CUSBDDCCI_Engine::GetOneDimensionLUT`, `GetMatrix`, `GetToneMapping`, `SendLUTTable`, `SetLUTRegister`) and MT9810 VCP jump table **`0x54B93C`** (`0x416E40`):
     - `VCP 0xE0` (`0x471743`), `VCP 0xE3` (`0x4714A4`), `VCP 0xE4` (`0x471E2F`), `VCP 0xEA`/`0xEB`/`0xEC`/`0xFA` (`0x471516`), `VCP 0xED` (`0x4714C0`), `VCP 0x16/0x18/0x1A/0x1B` (`0x471C6C`).
4. **Recommended Workflow (Host-Side Tool, NOT Scaler Firmware Patch):**
   - **Step 1:** Read-only dump & backup of all existing calibration slots (`12..15`) first (uploading writes persistent SPI flash — never overwrite factory slots without a verified backup!).
   - **Step 2:** Verify pipeline order (`M·LUT(x)` vs `LUT(M·x)`, linear vs gamma domain, unity scale of `0x1000` matrix coefficients) via a single test slot (`Calibration 1` = sRGB D65 120 nit, `Calibration 2` = P3-D65 Gamma 2.2 160 nit) using LG Calibration Studio as reference + custom Python uploader + WOLED-corrected colorimeter.

---

## Part 2D — Dynamic Temperature-Controlled Fan Curve (Zero NXP Flashing!)

### 2D.1 Exact Closed-Loop Bus Architecture & Critical NXP Safety Catch
- **Verified Signal Chain:**
  1. NXP LPC11Uxx reads I2C `0x48` board temperature sensor (`FUN_0001080c -> 0x10003058`, integer °C) and pushes `I2C 50 85 04 C0 01 <temp_C> <cur_duty>` to MT9810 whenever `|Δtemp| >= 2°C`.
  2. MT9810 receives `0xC0 0x01` at `0x47412F` -> calls `0x472952(1, temp_C)` (stores `<temp_C>` in **`[0x570ED2]`**, shown as `"On(%d*C, %d%%)"` in Service Menu) and `0x47E17B(cur_duty)` (`[0x57E5A8]`).
  3. Stock MT9810 only sends static `40%` (`[0x24CDC4] = 0x28`) at boot and never dynamically updates duty; `0x47E18F(duty)` sends `I2C 0xF0 0x02 <duty>` to NXP, unconditionally setting target duty `T.D` (`0x10000454`).
  4. MT9810 also has live read access to OLED panel T-CON temperatures `"Temperature1"` (`reg 0x5E`) and `"Temperature2"` (`reg 0x60`) via `0x42088E`.
- **CRITICAL SAFETY CATCHES FROM ASTRA'S NXP AUDIT (`FUN_00009328`):**
  1. **Settled-Duty Watchdog/Temp Suspension:** NXP ONLY reads `I2C 0x48` temperature AND ONLY runs the 20-second fan-stall DC-OFF watchdog when `C.D == T.D` (settled)! During upward ramping (`+1%/sec`), BOTH temperature polling and stall detection pause (a `40% -> 95%` jump pauses them for `55 s`!). Therefore, **never continuously jitter/adjust duty** — use discrete bands with `3°C` hysteresis and `~30 s` downshift dwell, and never resend an unchanged target!
  2. **No Re-Entrant I2C TX inside RX Callback:** Do **not** call `0x47E18F` directly inside `0x47412F`/`0x472952` until I2C driver reentrancy is proven; instead have the RX hook only set a pending flag + store temp, and issue the `0xF0 0x02` command from a periodic MT9810 main-loop task.
  3. **Standby / Fake DPM (`0xB2` bit 0 clear) & Sensor Faults:** Suppress all fan commands in standby (do NOT treat standby `temp == 0` as an active fault!). In active state, treat `temp == 0` or `temp >= 85°C` as a fault -> request `95%` once (preserving hardware thermal shutdowns).
  4. **Minimum Floor:** Keep **`40%`** stock minimum until live HID `0xDE`/`0xDF` testing characterizes actual minimum spin-up & acoustic curve (only test `35%` after verifying cold-start margin; absolute floor `>= 30%`).

### 2D.2 Commissioning Fan Curve (`v3.3-F`, Board Sensor `[0x570ED2]`, 3°C Hysteresis)

| Board Temp (`[0x570ED2]`) | Target Duty (`0x47E18F`) | Downshift Below (after 30 s dwell) | Notes |
|---|---:|---:|---|
| `< 35°C` | `40%` | — | Matches stock boot floor (optional `35% < 30°C` only after spin-up verification) |
| `35–39°C` | `45%` | `32°C` | Gentle quiet step |
| `40–44°C` | `50%` | `37°C` | Moderate gaming load |
| `45–49°C` | `58%` | `42°C` | Sustained 4K240 / Dual Mode |
| `50–54°C` | `68%` | `47°C` | Sustained HDR / high APL |
| `55–59°C` | `78%` | `52°C` | Heavy thermal load |
| `60–64°C` | `88%` | `57°C` | High thermal margin |
| `>= 65°C` | `95%` | `62°C` | Near-max cooling (`95%` also on active fault `T==0` or `T>=85`) |

- Optional Phase 2 (`v3.4-F`): Add T-CON `Temperature1` fusion via `D_req = max(D_board, D_panel)` ONLY after logging `Temperature1`/`Temperature2` units and offset vs `[0x570ED2]` in Service Menu.

---

## Part 3 — Concrete Tiered Execution Roadmap

### Tier 0 — Zero-Flash Live Experiments (Safe to Run First!)
1. **CRU `4K240` Matched-Line Test (`VT=2370`):** `HT=4000, VT=2370` (DP) and `HT=4224, VT=2370` (HDMI), Adaptive-Sync OFF -> check Service Menu frame mode (`FBL_FLOCK` vs `FB_FLOCK`) + compare latency vs stock `VT=2429` (plus `VT=2369/2371`).
2. **CRU Full-Width `3840×1080 @ 480 Hz` (`VT=1185`):** Add DisplayID Type I timing in Dual Mode (`HT=4000` DP / `HT=4224` HDMI, `VT=1185`; plus `VT=1215` diagnostic control), check macro 1-px column independence + 480 Hz frame-counter cadence + Service Menu `FBL_FLOCK`.
3. **RAM-Only USB HID Thermal Characterization (`0xDE` read / `0xDF` manual duty):** Log idle/SDR/4K240/480Hz/sustained-HDR board temps at `40%`, `50%`, `60%`, `70%` (always explicitly restore `40%` afterward, never send `0%`, monitor fan operation!).
4. **Read-Only Calibration Protocol Probe:** Read and archive original SPI calibration slots (`12..15`) via LG Calibration Studio or read-only DDC/CI probe (`VCP 0xE0/0xE3/0xE4/0xEA..0xED`).

### Tier 1 — Host-Side Tools (No Monitor Firmware Flash!)
- Build open-source **Python DDC/CI Hardware Calibration Uploader** (backup/restore + 1024-pt 16-bit 1D LUT + 3×3 12-bit Matrix for `Calibration 1` sRGB & `Calibration 2` P3-D65).
- Build/configure **Anamorphic 16:9 -> `3840×1080@480`** shader/workflow once CRU proves independent 3840 columns.

### Tier 2 — Modular v3 MT9810 Firmware Revisions (Zero NXP Flashing!)
Built cleanly on top of our verified v2 Stage A+B baseline, one subsystem per revision so every change is independently testable and reversible:
- **`v3.0-T` (Timings/EDID):** Bake CRU-validated `4K240 VT=2370` and Dual Mode `3840×1080@480 VT=1185` into `UNCOMP` EDIDs (keeping stock `1920×1080@480` fallback intact!).
- **`v3.1-H` (Custom HDR10 EOTF):** Add selectable Reference PQ 1000-nit / Smooth 1200->1000-nit curves into `UNCOMP:0x23F220` (and neutralize `0x54AA6E` `Trg2` trap if enabled).
- **`v3.2-P` (`11bit HDR` Toggle):** Standalone opt-in patch setting T-CON `reg 0x7F bit 5` (`0x20` mask) for optical banding/gradient verification.
- **`v3.3-F` (Dynamic Fan Controller):** Deferred periodic MT9810 BA2 state machine reading `[0x570ED2]` (`I2C 0x48` °C) -> calling `0x47E18F` (`I2C 0xF0 0x02 <duty>`) with 3°C hysteresis, 30 s downshift dwell, standby awareness, and `40%`–`95%` bounds.
- **`v3.4-F` (Optional T-CON Thermal Fusion):** `max(D_board, D_panel)` after logging live T-CON `Temperature1` units/ranges.

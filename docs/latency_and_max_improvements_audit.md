# LG 32GS95UE — Complete Latency & Maximum-Improvements Static Audit

> **Status:** Strictly static, read-only dual-audit complete (Independent Analysis + Independent Codex Astra `gpt-6.3-astra` Full-Scale Audit). No firmware binaries were modified or built, and no USB/HID/DDC/I2C/COM handles were touched.
> **Target Base Image:** Stock `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin` (unpacked MT9810 AP, RAM base `0x00318960`).
> **Status Update:** All recommended cleanups and optimizations from this audit were incorporated into the live-verified **`v5.0`** release ([`build_patched_fw_v5.py`](../build_patched_fw_v5.py) and [`docs/v5_audit_and_design.md`](v5_audit_and_design.md)).

---

## Plain-English Summary

1. **Is the monitor already at the absolute lowest safe input lag? Yes.**
   - Both audits independently confirmed that **`FB_FLOCK` (with DSC)** and **`FBL_FLOCK`** are in the exact same low-latency DAS pipeline class inside the MT9810 scaler. Your live Service Menu `Debug Info` photos showing **`FB_FLOCK`** in 4K240 and 480 Hz Dual Mode—combined with our Stage A patch locking OLED T-CON **`Frame delay = 0-frame`** across every picture mode (including `Calibration 1` and `Calibration 2`)—mean you are already at the silicon floor for safe low-latency operation.
   - Trying to force framebufferless mode (`FBL_FLOCK`) while DSC is active, zeroing DDR bank offsets, lowering the 8-line lock margin (`~10.5–14 µs`), or reducing DSC decoder line delay risks black screens, tearing, or memory corruption for zero proven full-frame savings.
   - The **one tiny real latency optimization left** is in **`2560×1440 @ 480 Hz` Dual Mode**: changing the timing from `VT=1545` (`1938 µs` active scan) to **`VT=1584` (`1893.9 µs` active scan)** eliminates an extra **`~41–45 µs`** (`0.045 ms`) scaler input-to-output line buffer offset, while staying well within every hardware clock and DSC limit.
2. **Are there any safe hidden brightness or fan-cooling upgrades left? No.**
   - Every safe OLED brightness/ABL limiter (`CPC`, `TPC`, `CBC`, `ACL`, `ACL2`, `HDR enable`, `HDR Gray Weight`, `PPW Color Strength 100`) is already unlocked in Stage A. The remaining deeper T-CON controls (`LBC`, `APLC`, `WAPL`, `Local/Global Luminance reduction`, `ACL Max`) control panel current, thermal protection, or undocumented compensation and should be left **100% stock**.
   - **Fan cooling stays at stock `40%`:** the scaler's `255°C` readout is an unpopulated sensor slot, and while the OLED T-CON exposes `Temperature1` (`08544` = `0x2160`), its exact physical units are unproven in firmware and polling it shares I2C transport state with fan/LED routines.
3. **What genuinely valuable, safe improvements ARE still worth adding in a clean v4 build?**
   - **Clean Stock-10-bit HDR Rollback:** Strip v3's `1000`-nit tonemapper curve and `11bit HDR` patch (which made HDR look dimmer). Note an important choice detailed below: keeping **v2-style Stage A brightness/PPW fixes with stock 600-nit HDR** vs. reverting to **100% untouched stock HDR**.
   - **Native `2560×1440 @ 480 Hz` + `3840×1080 @ 480 Hz` Dual Mode:** A tightly scoped Out-of-Range (`OOR`) exception (`2560×1440` allowed cleanly in Dual Mode without relaxing other checks) + baked **DisplayID 1.2** timings using the verified DSC-safe **`HT=2720, VT=1584, PCLK=2068.070 MHz`** timing, while keeping stock `1920×1080 @ 480 Hz` as the preferred fallback.
   - **Hardened `1080p480` 2×2 Integer Scaling (Stage B):** Both audits verified a real SRAM cache coherence hazard when switching between `1080p480` (integer) and `1440p480` (normal scaling), plus missing poll-timeout abort and width-only matching. Fixing these makes Stage B rock-solid.
   - **Protect OLED Cleaning Maintenance State:** Remove the v2/v3 cleaning-toast hook's mutation of shared state `[0x674427]` (which power management reads for OLED pixel/image cleaning).
   - **Optional Real OSD Unlocks:** Unlock **Sharpness** and **Black Stabilizer** in SDR `Calibration 1 & 2` (both drive real hardware curves/LUTs, just hidden by UI checks), and optionally expose **Adaptive-Sync OFF** in Dual Mode (experimental).

---

## Audit Reconciliation — Mutual Cross-Checks & Critical Catches

Running two completely independent static audits caught real hazards that either audit alone could have missed:

| Catch Source | Finding | Verified Binary Proof | Action for Clean v4 |
|---|---|---|---|
| **Our Audit caught Astra's `1440p480` Candidate A** | Astra's `HT=2640 (HBlank=80), VT=1584` violates MT9810's DSC splitter minimum horizontal blanking floor. | `0x336896..0x336906` (`"[DSC ERROR] Blanking is too small(0x%x) for splitter applications"` at `0x556CD2`): requires `HBlank >= 0x8C (140 px)` clean (`101 px` hard floor) for `width <= 3000`, and `>= 0x94 (148 px)` for `width > 3000`. | **Use `HT=2720 (HBlank=160 >= 140), VT=1584, PCLK=2068.070 MHz`** (`Vf=480.00 Hz`, `T_active=1893.9 µs <= 1897 µs`, `100%` DSC-clean). |
| **Astra caught Incomplete HDR Rollback in `v3`** | Passing `--hdr-profile stock` without `--with-11bit-hdr` reverts the `1000`-nit TMO LUTs (`0x23F224`/`0x54AA6C`) and `11bit HDR` (`0x42F0AE`), but 29 bytes of Stage A HDR-adjacent edits remain unconditional. | `build_patched_fw_v3.py` lines 935–947 & 1673–1688: `0x421728` (`HDR enable=ON`), `0x4216E0` (`HDR Gray Weight=ON`), `0x40FD24` (`HDR Gamer 2 -> PPW 8`), `0x40FD3A` (`HDR Cal 2 -> PPW 8`), `0x424044` (`Color Strength=100`), `0x45913E/77/84` (un-gray HDR Cal 1/2). | **Offer explicit choice:** (A) **v2-style Stock-EOTF HDR** (keep Stage A OLED/PPW fixes, strip only v3 TMO + 11bit), or (B) **100% Pure Stock HDR** (revert all 29 B too). |
| **Astra caught Stage B SRAM Cache Hazard** | Stage B overwrites BK23/BK81 scaling SRAM manually after calling `PQ_LoadScalingTable`, without invalidating the stock PQ SRAM index cache. | Cross-verified at `0x3D08F4..0x3D0959`, `0x3D07A3`, and `0x3D0CC1`: stock loader caches last-loaded table indices in `0x56A3B8..0x56A420` (initialized to `0xFF` by `0x3D0CC1`). Switching `1080p480 -> 1440p480` can skip SRAM reload if table index matches! Also `v2_poll_82` ignores timeout and check is width-only (`1920->3840`). | **Harden Stage B:** require exact `1920×1080 -> 3840×1080` + Dual Mode, abort cleanly on poll timeout, save/restore control regs, and invalidate SRAM cache (`0xFF` / `0x3D0CC1`) after manual writes. |
| **Astra caught Cleaning Toast Shared-State Mutation** | `v2_filter_cleaning_toast` calls `VA_SET_CLEANING_TOAST(0)` (`0x410883`) to clear states `4` and `8` in `[0x674427]`. | Cross-verified at `0x436E33`, `0x437A80` (`state==4`), and `0x437A88` (`state==8`): power-management routines also read `[0x674427]` via `0x41088D`. Mutating shared state inside UI polling risks interfering with OLED pixel/image cleaning accounting. | **Revert `0x485C17`/`0x485D9E` to stock** so OLED maintenance state is 100% untouched. |
| **Astra decoded Stock Y Scaling Filter Tables** | Stock MT9810 Y filter tables are **4-tap sign-magnitude packed into 5 bytes** (every phase sums to `256`), and stock `Y0`/`Y1` are **already sharpened** polyphase kernels. | `0x4CDCBD` (`Y0`, negative lobes to `-21`), `0x4CDF3D` (`Y1`, negative lobes to `-50`), selected by default across all 9 main mode tables (`0x4F06E8..0x509918`). | **Do NOT replace stock Y tables for `1440p480`** (especially vertical `1440->1080` downscale, which requires anti-aliasing). |
| **Astra proposed Scoped `0x470253` OOR Helper** | Broadly replacing `0x470253` (`GetMaxInputHeight`) with constant `2170` accepts any vertical resolution in Dual Mode. | `0x470250..0x47025D`: calls `0x422DB6`, adds `10` (`0x470257`), compares `input_height > max_h`. | **Use a ~45 B cave helper at `0x470253`** that returns `1440` *only* when `panel_height == 1080 && input_w == 2560 && input_h == 1440`, leaving all other OOR checks stock. |

---

## Technical Details

### Mission 1 — Complete Latency & Frame-Lock Pipeline Audit

1. **`FB_FLOCK` (Mode 9) vs `FBL_FLOCK` (Mode 10) — Same Low-Latency DAS Class:**
   - At `0x366F98`, the firmware classifies low-latency frame-locked modes with `if (hw_mode != 9 && hw_mode != 10)`. Both `FB_FLOCK` (`9`) and `FBL_FLOCK` (`10`) are treated identically as low-latency locked modes (unlike `FB_VTT_VAR` / `FB_FPLL` free-running/variable-VTT modes).
   - At `0x3755E5` (called from `0x3C076F` and `0x3C12B5`), when DSC is active, the scaler forces `FB_FLOCK` via `0x36B5AB -> 0x36B632 -> 0x3755FE` rather than framebufferless (`FBL_FLOCK`). Your live `Debug Info` captures confirmed:
     - **4K 240 Hz (SDR & HDR, G-SYNC ON or OFF):** `Output Mode: FB_FLOCK` (`3698 µs` input active -> `3795 µs` output active).
     - **Dual Mode `1440p480` (`VT=1545`):** `Output Mode: FB_FLOCK` (`1938 µs` input active -> `1897 µs` output active).
     - **Non-Dual Mode `1440p480`:** `Output Mode: FB_VTT_VAR` (240 Hz panel output, higher latency—avoid).
   - **Live corroboration:** Center-screen measurements on the 32GS95UE at 4K240 (~2.2–2.7 ms, of which `2.08 ms` is half-frame 240 Hz scanout) confirm total scaler + T-CON processing is already sub-millisecond in `FB_FLOCK`. (Static analysis alone cannot distinguish `0.0` vs fractional-line DDR FIFO delay without a photodiode measurement.)
2. **Line-Lock Margin & Active-Scan Offset Math (`SC_BK10+0xAC`):**
   - `0x3705E8`: base lock margin = `8` output lines (`~10.5–14.0 µs`). When vertically downscaling (`dim_in > dim_ref`, e.g. `1440 -> 1080`), margin scales to `(8 * dim_in / dim_ref) + 1 = 11` lines.
   - `0x370F30`: if input active scan duration `T_in_active > T_out_active` (e.g., `1938 µs > 1897 µs` on `1440p480 VT=1545`), the scaler adds the delta (`+41–45 µs`) to prevent output scanout from overtaking input write before writing `SC_BK10+0xAC` at `0x371091` and `0x371345`.
   - Raising `1440p480` `VT` from `1545` to `1584` drops `T_in_active` to `1893.9 µs <= 1897 µs`, zeroing out that `+41–45 µs` extra offset cleanly with zero hardware risk.
3. **OLED T-CON `Frame delay` & `Calibration 1/2` Parity:**
   - On *stock* firmware, `0x4252CB` only triggers the `0x420F71` / `0x421886` (`Set_ACL2_Over`) path for picture modes `{0, 7, 8, 9, 10}`—leaving `Calibration 1` (18) and `Calibration 2` (19) out of that path.
   - Our Stage A dual hook (`0x438098` + `0x425316`) + `0x42188B` (`Set_ACL2_Over`) forces T-CON register `0x007F` bit 6 (`Frame delay = 0-frame`, value `0x04` written via `0x421886` / `ACL2 = Disable`) on **every** mode including `Calibration 1` and `Calibration 2`.
4. **Excluded Unsafe Latency Tweaks (DO NOT TOUCH):**
   - Forcing `FBL_FLOCK` with DSC (`0x3755E5`): DSC decompression + dual-pipe timing requires DDR buffer staging; bypassing it risks black screen / pipeline corruption.
   - Zeroing `SC_BK32+0x0F` bank offsets (`0x37AC80`, `0x370A11`, `0x370D3F`) or cutting framebuffer count (`0x37AA2B`, `0x37AD36`): causes read/write pointer collisions and tearing.
   - Lowering `SC_BK10+0xAC` below `8` lines (`0x3705E8`) or lowering DSC `u16_reg_ini_dec_line_delay` (`0x3A7F67`): causes scanout underrun / DSC decoder instability for at most `~10 µs`.

---

### Mission 2 — `2560×1440 @ 480 Hz` & `3840×1080 @ 480 Hz` Dual Mode Architecture

1. **Scoped `Out of Range` (OOR) Fix (`0x470253`):**
   - Stock code at `0x470250..0x47025D`:
     ```text
     0x470250: 0D 41 06     bn.lwz r10, 0x04(r1)    ; input vertical active height (Vd)
     0x470253: E7 F6 56 C6  bg.jal 0x422DB6         ; r3 = GetPanelMaxHeight() (1080 in Dual Mode)
     0x470257: 9C 6A        bt.addi r3, 10          ; r3 = max_h + 10 (1090 in Dual Mode)
     0x470259: D5 43 FC FC  bg.bgtu r10, r3, OOR    ; triggers "Out of Range" banner if Vd > 1090
     ```
   - Instead of broadly raising `0x470253` to `2170`, replacing `0x470253` with `bg.jal v4_oor_height_helper` (~45 bytes in cave) calls `0x422DB6`; only when `panel_h == 1080 && input_w == 2560 && input_h == 1440` does it return `1440` (so `0x470257` computes `1450`, accepting `1440p480` cleanly while rejecting all out-of-spec heights).
2. **DSC Splitter Minimum HBlank Verification (`0x336896..0x336906`):**
   - `0x336896..0x336906` enforces:
     - `width <= 3000`: clean HBlank `>= 0x8C (140 px)`, hard error floor `0x65 (101 px)` -> logs `"[DSC ERROR] Blanking is too small(0x%x) for splitter applications"` (`0x556CD2`).
     - `width > 3000`: clean HBlank `>= 0x94 (148 px)`, hard floor `101 px`.
   - **Verified Optimal `2560×1440 @ 480 Hz` Timing:**
     - `HActive=2560`, `HBlank=160` (`HT=2720`, `HSyncOffset=8`, `HSyncWidth=32`, `+H`) — **`160 >= 140` DSC-clean!**
     - `VActive=1440`, `VBlank=144` (`VT=1584`, `VSyncOffset=45`, `VSyncWidth=8`, `-V`) — **note:** custom reduced-blanking (`189.4 µs` VBlank), not CVT-RB2.
     - `PCLK = 2068.070 MHz` (`206807` in DisplayID 1.2 10 kHz units), `f_H = 760.32 kHz`, `V_f = 479.99991 Hz`.
     - **`T_in_active = 1893.9 µs <= 1897 µs` (`T_out_active`)** — eliminates the `~41–45 µs` active-scan buffer offset seen on `VT=1545` while keeping `PCLK` well below stock 4K240 (`2336.0 MHz`) and live-verified `3840×1080@480` (`2275.20 MHz`).
3. **DisplayID 1.2 EDID Capacity (`DP` & `HDMI`):**
   - Both Dual Mode EDIDs are **DisplayID 1.2** (`70 12 79`), located at:
     - **DP Dual Mode (`GSM780F`):** flash `0x000747F4` (`UNCOMP:0x243874`), extension block has **50 zero slack bytes** (`+0x4C..+0x7D`), fitting **two** 20-byte Type I detailed timings (`2560×1440@480` at `+0x4C` and `3840×1080@480` at `+0x60`) with 10 bytes spare, while keeping stock `1920×1080@480` (`+0x24`) as the preferred mode!
     - **HDMI 2.1 Dual Mode (`GSM780E`):** flash `0x00073DBC` (`UNCOMP:0x242EBC`), identical 50-byte DisplayID 1.2 slack. Note that `build_patched_fw_v3.py` used `HT=4224` (`2402.61 MHz`) for HDMI `3840×1080@480`; HDMI remains untested on live hardware and should remain an explicit opt-in (`--dp-only` default recommended).

---

### Mission 3 — `1440p480` Scaling Filters & Stage B Hardening

1. **Stock Scaling Filter Table Discovery (`0x4EFDA0` / `0x531490`):**
   - Decoded across all Y (`0x4CDCBD..`) and C (`0x4D9FCD..`) banks: hardware SRAM coefficients are **4-tap sign-magnitude packed into 5 bytes** (each phase sums to `256`; Stage B's `00 00 02 00 00` decodes to `[0, 256, 0, 0]`).
   - Stock `Y0` (`0x4CDCBD`, negative sharpening lobes to `-21`) and `Y1` (`0x4CDF3D`, negative lobes to `-50`) are **already sharpened polyphase kernels**, and all 9 main mode matrices (`0x4F06E8..0x509918`) already select `Y0` or `Y1`.
   - **Verdict:** Do **not** replace stock Y tables for `1440p480` (`2560->3840` H-upscale + `1440->1080` V-downscale needs anti-aliasing vertically and already gets sharpened polyphase filtering). Chroma `C2` (`0x4DA24D`, `[32, 192, 32, 0]`) is a mild future Tier B experiment only.
2. **Confirmed Stage B (`1080p480` Integer Scaling) Bugs to Fix Before Shipping v4:**
   - **SRAM Cache Coherence Hazard (`0x3D08F4..0x3D0959`, `0x3D07A3`, `0x3D0CC1`):** The stock loader caches last-loaded table indices in `0x56A3B8..0x56A420` (cleared to `0xFF` by `0x3D0CC1`). Stage B writes nearest-neighbor coefficients manually after `PQ_LoadScalingTable` without invalidating those cache bytes, risking stale nearest-neighbor taps persisting if a subsequent mode (`1440p480`) requests the same cached table index without triggering `0x3D0CC1`. **Fix:** invalidate cache via `0x3D0CC1` (or write `0xFF` to the HSP Y/C cache slots) after Stage B writes SRAM.
   - **Width-Only Guard (`build_patched_fw_v3.py` lines 1032–1035):** Currently only checks `src_w == 1920 && dst_w == 3840` (could fire on `1920×1080 -> 3840×2160` in 4K240 mode or `1920×1440 -> 3840×1080`). **Fix:** also verify `src_h == 1080`, `dst_h == 1080`, and Dual Mode active (`GetDualModeState() != 0`).
   - **Poll Timeout & Register Save/Restore (`lines 970–984`, `1091–1097`, `1198–1213`):** `v2_poll_82` currently returns after 64 polls even if busy stays set and continues writing SRAM; BK23/BK81/BK82 control registers are restored to hardcoded constants rather than saved pre-override values. **Fix:** return status from `v2_poll_82`, abort cleanly on timeout, and save/restore control fields before/after override.

---

### Mission 4 — OLED T-CON Protections, `Temperature1`, Fan & `FastBootMode`

| Control | Address / Register | Verdict | Rationale |
|---|---|---|---|
| **`LBC`** (`ON (254)`) | T-CON `0x0982` (mask `0xFF`, stock `0xFE`) | **UNSAFE / KEEP STOCK** | Acronym unexpanded in AP strings; full-byte mask; unknown panel-aging / brightness-compensation risk. |
| **`APLC` / `WAPL`** | T-CON `0x0001:08` / `0x0001:04` | **UNSAFE / KEEP STOCK** | Panel power/current & white-subpixel loading limiters. |
| **`Local/Global Luminance reduction` / `ACL Max`** | T-CON `0x0986`, `0x099A`, `0x086A` | **UNSAFE / KEEP STOCK** | Electrical protection / uniformity limiters; zero proven safe headroom benefit. |
| **Dynamic Fan Curve (`Temperature1`)** | T-CON `0x005E` (live `08544` = `0x2160`), `0x420F20`, `0x42088E`, `0x47E18F` | **UNSAFE / KEEP `40%`** | `0x420F20` byte-swaps to `0x2160`, but units are unproven in AP (Q8.8 `33.375°C` is speculative); `0x47E18F` updates `[0x24CDC4]` before I2C ACK; shared transport `0x47E1B3` carries re-entrancy contention risk. |
| **`OLED FastBootMode` / `Instant Boot`** | `0x4204F6` -> `0x3F338A` (`+0x87D:04`), `0x4E30` | **SKIP** | Consulted at 8 power-sequencing sites (`0x42D611..0x437C85`); standby maintenance risk, zero input-lag gain. |

---

### Mission 5 — OSD Unlocks, Popups & QoL Audit

1. **SDR `Sharpness` Unlock in `Calibration 1 & 2` (`0x46482F..0x464849`) — Tier A:**
   - Verified at `0x464843: 99 42` (`bt.movi r10, 2` = greyed out) for mode checks around `0x46482F..0x464849`.
   - Drives a real 21-entry hardware peaking curve at `0x4CAD28` (`0x434EEC -> 0x424F47 -> 0x3F8466 -> 0x3C0328 -> 0x320957`), stored in per-mode NVRAM setting ID `2`, applied unconditionally by `0x42515F`.
2. **SDR `Black Stabilizer` Unlock in `Calibration 1 & 2` (`0x457D41..0x457D46`) — Tier A:**
   - Verified at `0x457D44: 98 E2; 18 E6 05` (`state = 2` greyed out).
   - Drives a real 18-byte piecewise shadow-gamma LUT (`0x23F638` SDR / `0x23F7B2` HDR via `0x434EBB -> 0x4241B7 -> 0x425CF2 -> 0x3F7ED1`), separate SDR/HDR NVRAM slots, applied unconditionally by `0x42515F`.
3. **Dual Mode `Adaptive-Sync` OSD Unlock (`0x457D79..0x457D83`) — Tier B (Experimental):**
   - Verified at `0x457D79: bg.jal 0x4325C3 (GetDualModeState); 0x457D7D: bg.beqi r3, 0, 0x4574A7; 0x457D81: bt.movi r5, 2`.
   - Genuine OFF setter exists at `0x433804`. Could allow turning VRR OFF on the monitor side in Dual Mode (e.g., to eliminate VRR flicker), though untested on Dual Mode link stability (recommend testing GPU-side VRR OFF first).
4. **Already Unlocked / Not Needed:**
   - **Peak Brightness (`0x465D5A`, `0x43509D`):** Already available in normal picture modes (including HDR and Cal 1/2).
   - **Recommended-Resolution Popup (`0x4533A8`, `SID 0x281`/`0x282`):** Already has built-in `"Do not display this message again"` (`SID 0x76`); patching `0x45341B` naively falls through to `SID 0x73` or leaks buffers unless suppressed cleanly at event dispatch (`0x550CD4` / `0x453D28`).
   - **Cleaning Completion Toast (`0x485C17`/`0x485D9E`):** **Revert to stock** to avoid mutating shared power-management state `[0x674427]`.
   - **Skip:** HDR Gamma unlock, generic RGB override, Overdrive/1ms MBR (unsupported on WOLED), Hexagon RGB lighting, cosmetic DAS forcing (`0x46F570`).

---

### Mission 6 — Clean v4 Architecture & Ranked Master Menu

Cave capacity verified: `0x563588..0x563F00` (`2,424` bytes free in stock AP; without optional v3 HDR code, Stage A + hardened Stage B + scoped OOR helper use ~1,100–1,200 B, leaving >1,200 B spare; final `libdeflate -12` compressed size checked automatically on build).

#### Crucial HDR Rollback Distinction (User Choice Required)

| Option | What It Keeps | What It Removes | Result |
|---|---|---|---|
| **HDR Choice 1 — v2-Style Stock-EOTF HDR *(Recommended if you liked v2 HDR)*** | Keeps Stage A OLED brightness/PPW fixes (`HDR enable=ON`, `HDR Gray Weight=ON`, `Cal 2` & `Gamer 2` `PPW 8 / CS=100`, un-gray HDR `Cal 1/2`, `CPC/TPC/CBC/ACL/ACL2=OFF`, `0-frame`) + **stock 600-nit 10-bit HDR10 EOTF** | Removes v3's `1000`-nit TMO LUTs (`0x23F224`/`0x54AA6C`), `0x3DD7F3`/`0x3F7568` TMO hooks, `11bit HDR` (`0x42F0AE`), and HDR `Cal 1` PPW remap | Bright, punchy stock 10-bit 600-nit HDR just like your v2 build, without v3's dimmer `1000`-nit curve |
| **HDR Choice 2 — 100% Pure Untouched Stock HDR *(Astra Conservative Reference)*** | Keeps SDR Stage A fixes (opt-in) and `0-frame` / OOR / EDIDs | Also reverts all 29 B of Stage A HDR-adjacent patches (`0x421728`, `0x4216E0`, `0x40FD24`, `0x40FD3A`, `0x424044`, `0x45913E/77/84`) | 100% factory LG HDR pipeline byte-for-byte |

#### Ranked Master Menu

- **Tier S — Recommended Core for Clean v4:**
  - **S1:** Strip v3 `1000`-nit HDR10 TMO & `11bit HDR` (`0x23F224`, `0x54AA6C`, `0x3DD7F3`, `0x3F7568`, `0x42F0AE`) — pick **HDR Choice 1** or **HDR Choice 2** above.
  - **S2:** Revert cleaning-toast shared-state hook (`0x485C17`, `0x485D9E`) to protect `[0x674427]` OLED maintenance accounting.
  - **S3:** Scoped `2560×1440 @ 480 Hz` OOR helper (`0x470253` -> cave, accepts `2560×1440` only when `panel_h == 1080`).
  - **S4:** Bake **DP Dual Mode EDID** (`0x747F4`) with both `2560×1440 @ 480 Hz` (`HT=2720, VT=1584, PCLK=2068.070 MHz`, DSC-safe & zero `~45 µs` offset) and `3840×1080 @ 480 Hz` (`HT=4000, VT=1185, PCLK=2275.200 MHz`), keeping stock `1920×1080 @ 480 Hz` preferred.
- **Tier A — High-Value Safe Additions:**
  - **A1:** Hardened Stage B (`1080p480` 2×2 integer scaling) with exact `1920×1080 -> 3840×1080` + Dual Mode guard, `v2_poll_82` timeout abort, register save/restore, and SRAM cache invalidation (`0x3D0CC1` / `0x56A3B8..0x56A420`).
  - **A2:** Isolated DAS OSD readout fix (`0x46F59C`, leaves shared `0x420F71` stock).
  - **A3:** Unlock **Sharpness** in SDR `Calibration 1 & 2` (`0x46482F..0x464849`).
  - **A4:** Unlock **Black Stabilizer** in SDR `Calibration 1 & 2` (`0x457D41..0x457D46`).
  - **A5:** Optional **HDMI 2.1 Dual Mode EDID** (`0x73DBC`) with the same two timings (untested on live HDMI — keep opt-in).
- **Tier B — Experimental (Only If Desired):**
  - **B1:** Unlock **Adaptive-Sync OFF** in Dual Mode OSD (`0x457D7D`, medium-high link-stability risk; test NVCP VRR OFF first).
  - **B2:** Suppress recommended-resolution popup via event dispatch (`0x550CD4`/`0x453D28`) — usually unnecessary since built-in "Do not show again" (`SID 0x76`) exists.
  - **B3:** Native `C2` chroma filter selection (`0x4DA24D`) for `1440p480` colored edges (minor experiment).
- **Skip / Unsafe (Permanently Excluded):**
  - Forcing `FBL_FLOCK` with DSC (`0x3755E5`), zeroing DDR bank offsets (`0x37AC80`), reducing framebuffer count (`0x37AA2B`), reducing `<8`-line lock margin (`0x3705E8`), reducing DSC delay (`0x3A7F67`), disabling `LBC`/`APLC`/`WAPL`/`Local-Global Luminance reduction`/`ACL Max`, autonomous dynamic fan curve on unverified `Temperature1`, `FastBootMode`, global Y-filter replacement, HDR Gamma/Overdrive/Hexagon RGB mods.

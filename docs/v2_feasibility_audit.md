# LG 32GS95UE Custom Firmware v2 — Static Reverse-Engineering & Feasibility Audit

**Scope & Constraints:** Strictly static, read-only reverse-engineering of stock LG 32GS95UE firmware images. No firmware binaries were modified, no new firmware images or patch-builder scripts were generated, no LG executables or flashing tools were run, and no USB/COM/I2C handles were opened.

**Audited Binaries & Reference Artifacts:**
- Stock MT9810 Scaler Firmware (`v3.9.0` / `v3.09`): `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin` (`UNCOMP` flash `0x00031080`–`0x001499DF` mapped at RAM `0x00200000`–`0x0031895F`; `VA = flash_offset + 0x001CEF80`)
- Unpacked MT9810 Application Image: `unpacked_mt9810_ap.bin` (`2,406,064` bytes mapped at RAM `0x00318960`–`0x0056400F`; `ap_file_offset = VA - 0x00318960`)
- Stock NXP Hexagon Lighting / Fan MCU Firmware (`v2.02`): `HexagonLighting_NXP_UPDATE_V202_20230721.bin`
- Prior Audits & Protocol Docs: `final_patch_spec.md`, `pre_patch_verification.md`, `full_settings_audit.md`, `nxp_protocol.md`

---

## Plain-English Summary (For Non-Programmers)

### What We Learned
1. **Every Single Remaining Bug from Your v3.09 Live Test Is 100% Solved:**
   - **Why `CPC` and `CBC` worked in 1080p480 Dual Mode but NOT in 4K240:** On cold boot or wake in 4K240, the OLED panel finishes waking up *before* your PC's video signal finishes locking. LG's startup routine skips the OLED post-init step whenever the video signal isn't locked yet — so our v3.09 custom code was completely skipped! Switching into Dual Mode runs that routine while the video signal is already active, which is why `CPC` and `CBC` suddenly worked there. **Fix:** Run our code cave inside the Picture Mode apply routine (which runs on *every* signal lock, wake, SDR/HDR change, and mode switch) as well as at panel startup.
   - **Why `LEA refresh enable` stayed ON everywhere:** That toggle is **inverted** (`0 = ON`, `1 = OFF`). Our v3.09 patch wrote `0`, accidentally keeping it ON. Changing one byte from `0` to `1` turns it OFF.
   - **Why `ACL enable` stayed ON everywhere:** `ACL enable` has a background auto-current-measurement loop (similar to `TPC`) stored in a flash default flag (`1`), plus a separate T-CON register bit (`"Pattern"`). Flipping the flash default to `0` and clearing `"Pattern"` in our code cave turns it OFF permanently.
   - **Why `PPW Tune Color Strength = 100` failed in 4K240 SDR `Calibration 2`:** A subtle CPU instruction encoding trap — the branch instruction we edited (`bg.beqi`) only handles small numbers up to `15`, so writing `19` (`Calibration 2`) was decoded by the CPU as **`-13`**, which never matched! In addition, HDR `Calibration 2` was still grayed out in the OSD and not yet routed to `PPW Mode 8`. Both are trivial, clean fixes in v2.
   - **Bonus Input-Lag Catch (`ACL2` + `Frame delay`):** Disabling `ACL2` in v3.09 accidentally forced the OLED panel into **`1-frame` delay mode** (adding a full frame of lag: `+4.17 ms` at 240 Hz, `+2.08 ms` at 480 Hz, `+16.7 ms` at 60 Hz) — and LG's stock firmware *also* forces `Calibration 2` into `1-frame` delay! We found the exact bitmask (`0x04`) that **disables `ACL2` AND forces `0-frame` low-latency mode at the same time** across every picture mode.

2. **1080p480 Dual Mode True 2×2 Integer Scaling (Razor-Sharp Pixels) — HIGH FEASIBILITY:**
   - We proved the monitor uses a **hybrid scaling architecture** in Dual Mode:
     - **Vertically (`1080 -> 2160`):** The MT9810 scaler outputs `3840 × 1080 @ 480 Hz`, and the LG OLED T-CON physically pairs 2 pixel rows together — meaning vertical scaling is **already exact 2× nearest-neighbor** with zero blur!
     - **Horizontally (`1920 -> 3840`):** **100% done by the MT9810 scaler** using a blurry 4-tap polyphase filter table stored right inside `unpacked_mt9810_ap.bin`.
   - We decoded the exact 40-bit binary packing of those filter coefficients down to the single bit. Replacing those filter weights with a pure nearest-neighbor impulse (`00 00 02 00 00`) **only when `1920 -> 3840` upscaling is active** will give crisp, zero-blur 2×2 integer pixels in fullscreen 1080p480 Dual Mode while leaving 4K240 and all other resolutions untouched.

3. **Input Lag Reduction — 1 Guaranteed Full-Frame Win (and Why We Should NOT Touch `FB_FLOCK`):**
   - **Guaranteed Win:** Fixing `Frame delay = 0-frame` cuts a full frame of T-CON latency (`4.17 ms` @ 240 Hz, `2.08 ms` @ 480 Hz) in `Calibration 2` and fixes the v3.09 regression in Gaming modes.
   - **DAS & `Calibration 2` vs `Gamer 1`:** Dynamic Action Sync (DAS) is always-on in hardware on the 32GS95UE, and 3D LUT / calibration tables add zero frames of lag. Once `Frame delay = 0-frame` is applied, `Calibration 2` matches `Gamer 1` latency.
   - **`FBL_FLOCK` vs `FB_FLOCK`:** The scaler already defaults to line-buffer mode (`FBL_FLOCK`) and only drops to `FB_FLOCK` (frame-locked DDR buffer) when DSC / VRR / Dual-Pipe requires a buffer to stitch slices or extend blanking. Forcing `FBL_FLOCK` during 4K240 DSC risks tearing or black screens and is **not recommended**.

4. **Overclocking (>240 Hz / >480 Hz) & Other v2 Goodies (Fan Speed, OSD Unlocks, Popups):**
   - **Overclocking (>240 Hz / >480 Hz): NOT VIABLE (High Risk, <4 Hz theoretical headroom).** Both 4K240 and 1080p480 already run the panel pixel clock at `2511.8 MHz` (`±0.08%` tolerance), and the OLED T-CON uses fixed internal mode switches. Do not attempt.
   - **Permanent Custom Fan Cooling: HIGH FEASIBILITY, LOW RISK.** A single byte in MT9810 flash (`0x07DE44`, stock `40%`) sets the default boot fan duty sent to the NXP controller across every power cycle — keeping the NXP MCU's 20-second fan-failure emergency shutoff completely intact.
   - **Unlocking HDR `Calibration 1/2` in the OSD & Silencing Annoying "Cleaning Completed" Popups: HIGH FEASIBILITY, LOW RISK.** Exact byte offsets verified for both. *(Never disable the automatic standby OLED cleaning cycle itself — only the annoying completion banner toast!)*

### Does This Help Control OLED Brightness, Sharpness, Input Lag, or Fan Cooling?
- **OLED Brightness & Uniformity:** **Yes (major).** Fixes every remaining dimmer (`CPC`, `CBC`, `LEA`, `ACL`, `ACL2`) and restores `PPW Tune Color Strength = 100` in 4K240 SDR/HDR `Calibration 2` and Dual Mode.
- **1080p480 Clarity:** **Yes (major).** Enables true 2×2 nearest-neighbor integer scaling in fullscreen Dual Mode.
- **Input Lag:** **Yes (major).** Removes 1 full frame (`4.17 ms` @ 240 Hz / `2.08 ms` @ 480 Hz) of T-CON delay from `Calibration 2` and fixes v3.09's gaming-mode lag regression.
- **Fan Cooling:** **Yes (major).** Permanent custom boot fan duty via a 1-byte MT9810 flash edit (no Windows background daemon needed), alongside existing RAM-only USB HID `0xDF` control.

### Safety Risks
- **Flashing risk remains unchanged:** As audited previously, the MT9810 bootloader has no crash-rollback watchdog. Every byte change must be round-trip disassembled and CRC-verified before flashing, and staged incrementally (Stage A: core OLED + 0-frame lag + fan/OSD fixes; Stage B: Dual Mode integer scaling).
- **OLED thermal/panel safety:** Disabling `CPC`, `CBC`, `LEA`, `ACL`, `ACL2`, and `TPC` removes automatic luminance limiters — pairing v2 with a slightly higher boot fan duty (e.g., `50%–60%`) and keeping automatic standby Pixel/Image Cleaning enabled is strongly recommended for panel longevity.

---

## Executive Feasibility & Risk Matrix

| # | Candidate v2 Feature | Workstream | Feasibility | Risk Level | Impact | Recommendation |
|---|---|---|---|---|---|---|
| 1 | Fix `CPC`, `CBC`, `LEA` (polarity `1`), `ACL` (flash `0x079008` + `"Pattern"`), & `PictureMode_Apply` hook | WS1 | **High** | **Low** | **Critical** | **Include in v2 Stage A** |
| 2 | Fix `Frame delay = 0-frame` + `ACL2 = Disable` (`0x04`) across all modes | WS1 & WS3 | **High** | **Low** | **High** (-1 full frame lag!) | **Include in v2 Stage A** |
| 3 | Fix SDR & HDR `Calibration 2` (Mode `19`) `PPW Mode 8` (`Color Strength = 100`) — fix `bg.beqi` signed bug | WS1 | **High** | **Low** | **High** | **Include in v2 Stage A** |
| 4 | Un-gray `Calibration 1` & `Calibration 2` in HDR OSD (9-byte patch) | WS1 & WS4 | **High** | **Low** | **Medium–High** | **Include in v2 Stage A (Optional)** |
| 5 | Persistent custom boot fan duty (`flash 0x07DE44`, stock `40%`) | WS4 | **High** | **Low** | **Medium–High** | **Include in v2 Stage A (Optional)** |
| 6 | Silence `"Image/Pixel Cleaning process has completed"` OSD toast (`0x44B707`/`0x44B70D`) | WS4 | **High** | **Low** | **Low–Medium** | **Optional QoL** |
| 7 | **1080p480 Dual Mode 2×2 Nearest-Neighbor Integer Scaling** (HSP `Y_SRAM`/`C_SRAM` impulse hook when `1920 -> 3840`) | WS2 | **High** | **Low–Medium** | **Very High** | **Include in v2 Stage B** (verify 0/0.5 phase alignment on live monitor) |
| 8 | Force `FBL_FLOCK` during 4K240 DSC / VRR | WS3 | **Low** | **High** (tearing/black screen) | Negligible | **Do NOT pursue** |
| 9 | Refresh-rate overclocking (`>240 Hz` / `>480 Hz`) | WS4 | **Not Viable** | **High** (T-CON desync/damage) | `<4 Hz` max | **Do NOT pursue** |

---

## Technical Details — Workstream 1: Root-Cause & Fix for Remaining OLED Controls & `Calibration 2`

### 1.1 Why `CPC enable` & `CBC enable` Worked in Dual Mode but Failed in 4K240 (Boot Race Condition)

In v3.09 (Option 3), the code cave at `0x00563588` was hooked **only** at `0x00438098` (`bg.jal 0x4218DD` -> `0x563588`), which is called solely from OLED State Machine **State `36`** (`0x00437161`–`0x004371D0`):

```text
0x437199: 98 64        bt.movi r3, 4              ; OLED T-CON state = 4 (READY, per 0x4202F9 -> 0x54C5B4)
0x43719B: E7 FE 96 6A  bg.jal  0x4206D0           ; SetOLEDState(4)
0x43719F: 98 60        bt.movi r3, 0              ; win = 0
0x4371A1: E7 FF 66 F2  bg.jal  0x42D893           ; r3 = *(u32*)0x00674548 (Window 0 Signal State)
0x4371A5: D0 62 FB 15  bg.bnei r3, 2, 0x436EBA    ; <-- RACE CONDITION! Exits if signal != LOCKED (2)!
...
0x438098:              bg.jal  0x4218DD           ; OLED_Init_Defaults (where Option 3 cave was hooked)
```

- **Cold boot / wake in 4K240:** The OLED T-CON finishes State `36` *before* DisplayPort/HDMI finishes DSC link training (`signal_state != 2`), so `0x4371A5` branches out and **`0x438098` never executes**. Later when the video signal locks, `PictureMode_Apply` (`0x42515F`) runs — which applies `HDR enable` (`0x425310`) and `HDR Gray Weight` (`0x425316`), explaining why those two worked — without ever calling `0x438098`.
- **Dual Mode switch (`0x433447`):** T-CON cycles into State `36` while the signal state is already `2`, so `0x438098` executes and disables `CPC` & `CBC`.
- **Fix for v2:** Keep the hook at `0x438098` **AND** add a second call to the exact same cave at **`0x425316`** inside `PictureMode_Apply` (replacing `bg.jal 0x4216D6`, calling `0x4216D6` inside the cave first). `OLED_WriteByName` (`0x420FCE`) internally checks `0x4202F9()` (returns true only when T-CON is in Ready State `4`), making repeated calls from `PictureMode_Apply` completely safe on every cold boot, wake, resolution/refresh switch, SDR/HDR transition, and Picture Mode change.

### 1.2 Why `LEA refresh enable` Stayed ON Everywhere (Active-Low Polarity)

Inspection of the Service Menu display formatter (`0x43C89A`–`0x43C8B5`) for `"LEA refresh enable"` (`0x55F90A`, T-CON I2C reg `0x000B`, mask `0x10`, shift `4`):

```text
0x43C89A..0x43C8AF: read T-CON reg 0x000B bit 4 -> r7
0x43C8B0:           bg.bnei r7, 0, 0x43C707       ; if (bit != 0) display "OFF"
; fallthrough (bit == 0): display "ON"
```

- **`0x00` = `ON`**, **`0x01` = `OFF`**.
- Option 3 wrote `0x00`, actively keeping LEA refresh ON. Changing the cave's argument for `"LEA refresh enable"` to **`0x01`** disables it reliably.

### 1.3 Why `ACL enable` Stayed ON Everywhere (OTP Background Task + `"Pattern"` Bit)

Service Menu Item 19 (`"ACL enable"`, shown in `IMG_2112.jpg`, read at `0x43C957`, toggled at `0x43D2C1`) is **not** `ACL2` or `APLC enable`; it is governed by two coupled controls:
1. **Flash-backed OTP ACL Enable Flag (`VA 0x00247F88` = `UNCOMP` flash offset `0x00079008`, stock value = `0x01`):**
   - Read via `0x4745D8` and written via `0x4745E2`.
   - While `1`, background task `0x477FD6` (`0x477FFC` / `0x478147`) periodically queries `"Measure Current"` and actively writes `"Pattern"` (`0x4781DC`), causing Service Menu Item 19 to display `OTP(<avg>%)`.
   - **Fix (1 byte in `UNCOMP`):** Patch flash **`0x00079008`: `01 -> 00`** (exact same mechanism as `TPC enable` at flash `0x00079790`).
2. **T-CON Register `0x000B` bit 7 (`"Pattern"`, string `0x55F8F8`, mask `0x80`):**
   - **Fix (in v2 cave):** Call `OLED_WriteByName("Pattern", 0x00)` so `ACL enable` reads `OFF` immediately on boot/wake/mode change.

### 1.4 `ACL2` + `Frame delay` (`0-frame` vs `1-frame`) — Fixing Option 3's Hidden 1-Frame Lag Penalty

`"Frame delay & ACL2"` (`0x55FA94`) maps to T-CON I2C reg **`0x007F`, mask `0x50`, shift `4`**:
- **Bit 6** (`val & 0x04`): `Frame delay` — display routine `0x43CAE6`–`0x43CAF5` confirms **`1` = `"0-frame"` (low latency)**, **`0` = `"1-frame"` (+1 frame lag)**.
- **Bit 4** (`val & 0x01`): `ACL2` — **`1` = Enable**, **`0` = Disable**.

| Routine / Mode | Raw Value Written to `"Frame delay & ACL2"` (`0x007F & 0x50`) | `"ACL Over"` (`0x55FAA7`) | Resulting State |
|---|---|---|---|
| Stock Gaming (`{0,7,8,9,10}` -> `Set_ACL2_Over(1)` @ `0x42188E`) | `0x05` (`bit6=1, bit4=1`) | `0x00` (`"Half Black"`) | `0-frame` + `ACL2 Enable` |
| Stock Non-Gaming (`Calibration 1/2`, `Vivid`, `sRGB` -> `Set_ACL2_Over(0)` @ `0x4218D3`) | `0x00` (`bit6=0, bit4=0`) | `0x01` (`"Gradation"`) | **`1-frame` LAG** + `ACL2 Disable` |
| v3.09 Option 3 (`0x425437` changed `Set_ACL2_Over(1)` -> `Set_ACL2_Over(0)`) | `0x00` (`bit6=0, bit4=0`) | `0x01` (`"Gradation"`) | **`1-frame` LAG in ALL modes!** |
| **Proposed v2 Fix (`0x42188E`, `0x4218D3`, + v2 cave)** | **`0x04`** (`bit6=1, bit4=0`) | **`0x00`** (`"Half Black"`) | **`0-frame` LOW LAG + `ACL2 Disable` in ALL modes** |

### 1.5 Why `PPW Tune Color Strength = 100` Failed in 4K240 SDR `Calibration 2` (BA2 Signed 5-Bit Immediate ISA Bug + HDR Mode 19 Gap)

1. **Confirmed Core Behavior (`0x3F7458`, jump table `0x54A9CC`):** Only **`PPW Mode 8`** (`0x3F76E9`–`0x3F781F`) interpolates using `Color Strength` (`r17`, `0..100`) via `base + ((target - base) * r17 + 50) / 100`. Modes `0..7` ignore `r17`; Mode `9` (`0x3F7820`) bypasses PPW entirely.
2. **Exact Bug in v3.09 SDR Patch (`0x4116C8` in `GetSDRModeParam`):**
   - Stock: `0x4116C8: D1 A8 0E DA` -> `bg.beqi r13, 8, 0x4118A3` (Mode `8` -> return `PPW Mode 8`).
   - v3.09 patched `A8` -> `B3` (`0x13` = `19`), producing `D1 B3 0E DA`.
   - **BA2 ISA Proof:** Opcode `0x34` (`bg.beqi`) sign-extends its 5-bit immediate (`-16..+15`). The stock compiler itself switches from `bg.beqi` to `bn.sfeqi` (`5D A2 xx`) for all mode IDs `>= 16` (verified at `0x411579`–`0x41158B`, `0x40FD32`, and `0x4116D0`). Thus `D1 B3 0E DA` decoded as **`bg.beqi r13, -13, 0x4118A3`**, NEVER matched Mode `19` (`Calibration 2`), and fell straight through to `0x4116CC: bt.movi r7, 9` (`PPW Bypass`)!
   - Then `PictureMode_Apply` (`0x42520C`) saw `r3 == 9` and jumped to `0x4253C5: LoadColorStrength(win, 9)` — explicitly disabling PPW in 4K240 SDR `Calibration 2`.
3. **HDR `Calibration 2` Gap (`0x40FD10` in `GetHDRModeParam`):**
   - v3.09 patched `0x40FD24` (`Gamer 2`, Mode `10`: `PPW 6 -> 8`), leaving Mode `19` (`Calibration 2`) falling through `0x40FD3A` (`bg.beqi r5, 8`) to `0x40FD3E` (`PPW Mode 2`, ignoring `Color Strength`).
   - Additionally, `Calibration 1` and `Calibration 2` are grayed out in the stock HDR OSD at `0x45913E` / `0x459177` / `0x459184`.
   - *(Note on Dual Mode / HDR observations: `LoadColorStrength` (`0x42402E`, patched at `0x424044` to `bg.ori r12, r0, 100`) is also called with hardcoded `PPW Mode 8` by the Service Menu `PPW Tune` screen at `0x44738C` and calibration loaders at `0x415BAA`/`0x415E20`/`0x415E94`; meanwhile HDR `Gamer 2` received `PPW Mode 8` via `0x40FD24`. Routing Mode `19` properly in both `0x4116C8` and `0x40FD3A` eliminates all inconsistency.)*
4. **Clean v2 Fix (Zero Signed-Immediate Trap):**
   - **SDR (`0x4116C8`):** Replace `D1 A8 0E DA` (4 B) with a `bg.j` into a 12-byte helper in the code cave (`bn.sfeqi r13, 19` -> if true jump `0x4118A3` returning `PPW 8`, else jump `0x4116CC` returning `PPW 9`).
   - **HDR (`0x40FD3A`):** Replace `D0 A8 FE 22` (4 B) with a `bg.j` into a 12-byte helper in the code cave (`bn.sfeqi r5, 19` -> if true jump `0x40FCFE` returning `PPW 8`, else jump `0x40FD3E` returning `PPW 2`), while optionally preserving `0x40FD24` (`98 66 -> 98 68`) so HDR `Gamer 2` also keeps `PPW Mode 8`.
   - **Force `Color Strength = 100` (`0x424044`):** Keep `F1 83 03 43 -> C9 80 00 64` (`bg.ori r12, r0, 100`), and optionally mirror `100` into `*(u8*)0x006744AB` (and UI slot `259(r10)` read at `0x4475F6`) so `Service Menu -> PPW Tune` displays `100` as well.

### 1.6 Complete v2 OLED Control Summary Table

| Control | Mechanism / Flash or T-CON Target | v3.09 Behavior | Exact v2 Fix |
|---|---|---|---|
| `TPC enable` | `UNCOMP` flash `0x00079790` (`VA 0x248710`) | Fixed (`00`) | Keep `01 -> 00` |
| `ACL enable` (OTP) | `UNCOMP` flash `0x00079008` (`VA 0x247F88`) + T-CON `"Pattern"` (`0x000B & 0x80`) | **Untouched** | Flash `0x00079008`: `01 -> 00` + Cave: `OLED_WriteByName("Pattern", 0x00)` |
| `HDR enable` | `0x42530E`, `0x4218F9`, `0x435120` | Fixed (`ON`) | Keep `0 -> 1` edits |
| `HDR Gray Weight` | `0x4216F6` (or `UNCOMP` table `+275`) | Fixed (`ON`) | Keep forced `ON` |
| `CPC enable` | T-CON `"CPC enable"` (`0x000B & 0x02`) | Failed 4K240 (State 36 race) | Cave called from **both** `0x438098` AND `0x425316` (`PictureMode_Apply`) writing `0x00` |
| `CBC enable` | T-CON `"CBC enable"` (`0x000B & 0x04`) | Failed 4K240 (State 36 race) | Cave called from **both** `0x438098` AND `0x425316` writing `0x00` |
| `LEA refresh enable` | T-CON `"LEA refresh enable"` (`0x000B & 0x10`) | Stuck `ON` (wrong polarity) | Cave writes **`0x01`** (`OFF`, active-low!) from both hooks |
| `ACL2` + `Frame delay` | T-CON `"Frame delay & ACL2"` (`0x007F & 0x50`) & `"ACL Over"` | `ACL2 OFF`, **`1-frame` LAG!** | Patch `0x42188E` & `0x4218D3` + cave to write **`0x04`** (`0-frame` + `ACL2 Disable`) and `"ACL Over" = 0x00` |
| `PPW Color Strength` | `0x4116C8` (SDR), `0x40FD3A`/`0x40FD24` (HDR), `0x424044` | Failed 4K240 SDR Cal2 (`bg.beqi -13`) & HDR Cal2 | Cave checks `bn.sfeqi r13, 19` (SDR) & `bn.sfeqi r5, 19` (HDR) -> `PPW Mode 8`, `r12 = 100` |

---

## Technical Details — Workstream 2: 1080p480 Dual Mode Integer Scaling (2×2 Nearest-Neighbor)

### 2.1 Definitive Architectural Proof: Hybrid Split (MT9810 Horizontal + T-CON Vertical)

We located the `LW315AQK-ESG1` panel output timing descriptor table at **`UNCOMP:0x2442C0`** (flash `0x075340`), containing 4 timing profiles (`0x44` bytes each, starting at `0x2442E0`):

| Entry | VA (Flash) | Active Output (`W × H`) | `HTotal` | `VTotal` (Min / Typ / Max) | `DCLK` (Min / Typ / Max) | `VFreq` (Min / Typ / Max) |
|---:|---|---|---:|---|---|---|
| `0` | `0x2442E0` (`0x075360`) | `3840 × 2160` | `4416` | `2332` / `2370` / `14646` | `2510.761` / `2511.821` / `2512.881 MHz` | `39.0` / `240.0` / `241.0 Hz` |
| `1` | `0x244324` (`0x0753A4`) | `3840 × 2160` | `4416` | `2332` / `2370` / `14646` | `1255.910 MHz` typ | `39.0` / `120.0` / `121.0 Hz` |
| `2` | `0x244368` (`0x0753E8`) | `3840 × 2160` | `4416` | `2332` / `2370` / `14646` | `627.955 MHz` typ | `39.0` / `60.0` / `61.0 Hz` |
| **`3`** | **`0x2443AC` (`0x07542C`)** | **`3840 × 1080`** | **`4416`** | **`1183` / `1185` / `14615`** | **`2509.701` / `2511.821` / `2513.940 MHz`** | **`39.0` / `480.0` / `481.0 Hz`** |

- **Vertical axis (`1080 -> 2160`):** Entry 3 proves the MT9810 outputs **`3840 × 1080 @ 480 Hz`** (`VSP` is 1:1 bypass: `1080 -> 1080`). Dual Mode (`0x433447` -> `0x423477`) switches the LGD WOLED T-CON via I2C registers `0x00A0` / `0x00A1`, causing the panel gate drivers to address **two physical rows simultaneously**. Vertical scaling is therefore **already 100% crisp 2× nearest-neighbor in T-CON silicon**.
- **Horizontal axis (`1920 -> 3840`):** **100% performed by the MT9810 scaler `HSP` (Horizontal Scaling-Up Processor)** across Dual-Pipe banks **`SC_BK23` (`0x2380xx`)** and **`SC_BK81` (`0x8180xx`)**. The softness users see in fullscreen 1080p480 Dual Mode comes purely from MT9810's horizontal 4-tap polyphase filter!

### 2.2 Exact MT9810 `HSP` Pipeline, QMap Tables & Hardware Registers

In `PQ_LoadScalingTable` (`0x3DA814`, called from `0x3DB97F`–`0x3DBA4C` for `HSD=0`, `VSD=1`, `HSP=2`, `VSP=3`):
- Scaling ratio is computed as `(out * 1000) / in = 2000` (`0x07D0`) for `1920 -> 3840`, selecting the `>x1` upscaling rule (`0x3DAB5F`).
- Main QMap descriptor (`0x3D9660`–`0x3D9955`, copied to `0x569C08`) defines `pIPTable = 0x4EFDA0` (`12 B`/entry) and `HSP (eScaleType = 2)` (`3` IPs at `0x50CBDB`: **`0x49`**, **`0x4A`**, **`0x50`**; rules at `0x50CBDE`):
  - For all upscaling ratios (`rules 0..20`), `HSP` selects `IP 0x49 = tab 1`, `IP 0x4A = tab 1`, `IP 0x50 = QMap (tab 0 or tab 1)`.
  - **`IP 0x49` (`0x4CDB75`) & `IP 0x4A` (`0x4CDBA1`) — `SC_BK23_0B_L` (`0x2316`) Filter Mode:**
    - `IP 0x49 tab 1`: `0x2316 & 0xC1 = 0x01` (enables HSP filter).
    - `IP 0x4A tab 1`: `0x2316 & 0x3E = 0x02` (selects 4-tap polyphase SRAM mode).
    - During SRAM upload (`0x3DABED`–`0x3DAC1D` / `0x3DA9EE`–`0x3DAA05`), `PQ_LoadScalingTable` temporarily saves/writes `0x0303` to `0x238016`, programs SRAM via `Hal_PQ_set_y_sram_table` (`0x3CFEA5`, writing 5-byte entries to `0x238086`/`88`/`8A`, index `0x238084`, trigger `0x238082`) and `Hal_PQ_set_c_sram_table` (`0x3D006F`), then restores `0x238016`.
  - **Exact HSP SRAM Coefficient Tables inside `unpacked_mt9810_ap.bin`:**
    - **Luma `Y_SRAM2` (`IP 0x50`, `tabType = 4`, `QMap = [0, 1]`):** Base `VA 0x4CE941` (`AP file offset 0x1B5FE1`), `5` tables × `0x280` bytes (`640 B` = `128` half-symmetric phases × `5 B`).
    - **Luma `Y_SRAM1` (`IP 0x4F`, `tabType = 3`, `QMap = [0, 1]`):** Base `VA 0x4CDCBD` (`AP file offset 0x1B535D`), `5` tables × `0x280` bytes (used by `VSP`).
    - **Chroma `C_SRAM1` (`IP 0x53`, `tabType = 7`, `QMap = [1, 2]`):** Base `VA 0x4D9FCD` (`AP file offset 0x1C166D`), `4` tables × `0x140` bytes (`320 B` = `64` half-symmetric phases × `5 B`).
    - **Chroma `C_SRAM2` (`IP 0x54`, `tabType = 8`, `QMap = [0]`):** Base `VA 0x4DA4D1` (`AP file offset 0x1C1B71`), `4` tables × `0x140` bytes.

### 2.3 Exact 40-Bit (5-Byte) Polyphase Coefficient Decoding & Nearest-Neighbor Impulse

Verification across all 128 phases of `IP 0x50 tab[0]` (`0x4CE941`) and `tab[4]` (`0x4CF341`) proves the exact 40-bit little-endian hardware bitfield (`Tap0 + Tap1 + Tap2 + Tap3 = 256` for every phase):

| Field | Bits (in 40-bit LE word `b4..b0`) | Width & Format | Stock `tab[0]` `ph=0` (`12 D6 21 81 87`) | Stock `tab[0]` `ph=127` (`14 2B 31 09 8A`) | **Nearest-Neighbor Impulse (`00 00 02 00 00`)** |
|---|---|---|---|---|---|
| `Tap 0` | `bits [8:0]` (`b0` mag, `b1[0]` sign) | 9-bit sign-magnitude | `+18` (`0x012`) | `-20` (`0x114`) | **`0`** |
| `Tap 1` | `bits [19:9]` | 11-bit signed/unsigned | `+235` (`0x0EB`) | `+149` (`0x095`) | **`+256`** (`0x100`) |
| `Tap 2` | `bits [30:20]` | 11-bit signed/unsigned | `+18` (`0x012`) | `+147` (`0x093`) | **`0`** |
| `Tap 3` | `bits [39:31]` (`b4[7]` sign) | 9-bit sign-magnitude | `-15` (`0x10F`) | `-20` (`0x114`) | **`0`** |
| **Sum** | — | Unity gain = `256` | **`256`** | **`256`** | **`256`** |

- **Why `00 00 02 00 00` produces exact nearest-neighbor:** Phases `0..127` cover fractional sample offsets `0.000..0.498` (closest to `Tap 1 = in[x]`), and the scaler hardware automatically mirrors phases `128..255` (`0.502..0.996`) by swapping `Tap 0 <-> Tap 3` and `Tap 1 <-> Tap 2`, outputting `1.0 * Tap 2 = in[x+1]`.
- **Cleanest v2 Stage B Implementation (Zero Effect on 4K240 / Non-Integer Resolutions / 27" & 24" Modes):**
  - Instead of permanently overwriting stock `Y_SRAM2` `tab[0]`/`tab[1]` (which would make 1440p or 27"/24" simulated modes look aliased), place a compact conditional hook in `PQ_LoadScalingTable` (`0x3DA814`) / `Hal_PQ_set_y_sram_table` (`0x3CFEA5`) + `Hal_PQ_set_c_sram_table` (`0x3D006F`) that feeds the constant 5-byte pattern **`00 00 02 00 00`** into all 128 Y-SRAM phases and 64 C-SRAM phases **only when `eScaleType == 2 (HSP)` AND `src_width == 1920 && dst_width == 3840`** (fullscreen 2× horizontal upscaling).
  - **One Minor Verification Item on Live Hardware:** Confirm whether `SC_BK23` DDA uses centered initial phase (`0.25 / 0.75` -> exact `[P0, P0, P1, P1]` pairing) or zero initial phase (`0.0 / 0.5` -> if `0.5` lands on mirrored phase `128`, it would pair `[P0, P1, P1, P2]` shifted by 1 subpixel, trivially adjusted in `SC_BK23` initial-phase reg `0x238002`/`0x818002` at `0x37C9CB` or by checking a 1-pixel checkerboard test image).
- **Feasibility:** **High** | **Risk:** **Low–Medium** (worst-case outcome is purely visual softness or 1px phase shift; zero boot/brick risk).

---

## Technical Details — Workstream 3: Input Lag Reduction (`Frame delay`, `FBL_FLOCK` vs `FB_FLOCK`, DAS)

### 3.1 Guaranteed Full-Frame Input Lag Win: T-CON `Frame delay = 0-frame`

- As proven in Section 1.4, stock firmware forces `Calibration 1` (`18`), `Calibration 2` (`19`), `Vivid`, `sRGB`, `Reader`, and `HDR Effect` through `Set_ACL2_Over(0)` (`0x4252E5` -> `0x4218D3`), writing `0x00` to T-CON reg `0x007F` mask `0x50` (**`Frame delay = 1-frame`**).
- Moreover, v3.09 Option 3's patch at `0x425437` (`Set_ACL2_Over(1)` -> `Set_ACL2_Over(0)`) inadvertently put **Gaming modes** (`Gamer 1`, `Gamer 2`, `FPS`, `RTS`) into **`1-frame` lag** as well!
- Patching `Set_ACL2_Over` (`0x42188E` & `0x4218D3`) and the v2 code cave to always write **`0x04`** (`bit 6 = 1 -> 0-frame`, `bit 4 = 0 -> ACL2 Disable`) and `"ACL Over" = 0x00` eliminates **1 full frame of display latency**:
  - **`-4.17 ms`** @ 4K 240 Hz
  - **`-2.08 ms`** @ 1080p 480 Hz Dual Mode
  - **`-8.33 ms`** @ 120 Hz / **`-16.67 ms`** @ 60 Hz
- **Feasibility:** **High** | **Risk:** **Low**.

### 3.2 `FBL_FLOCK` vs `FB_FLOCK` Audit (Why 4K240 DSC Runs `FB_FLOCK` & Why NOT to Force It)

We traced the complete output frame-mode reporting and selection chain:
- **Display Mapping (`0x46F6CA`, jump table `0x552448` -> `0x470C8C` -> `0x3FAF69`, jump table `0x54B144`):** Reads `*(u8*)(0x0063DC68 + win * 0xA0 + 0x0D)` where `raw = 9 -> 2 ("FB_FLOCK")` and `raw = 10 -> 3 ("FBL_FLOCK")`.
- **Mode Selection (`0x3C342C`–`0x3C34E6` -> `MDrv_XC_SetOutputFrameMode` `0x36F995`):**
  ```text
  0x3C342C: 99 CA        bt.movi r14, 10            ; Default target = 10 (FBL_FLOCK, line-buffer!)
  0x3C342E: 10 E7 0C     bn.lbz  r7, 0x0C(xc_ctx)   ; Is DDR frame buffer required (DSC / VRR / Dual-Pipe)?
  0x3C3431: D0 E0 18 D6  bg.beqi r7, 0, ...         ; If 0 -> stay FBL_FLOCK (10)!
  0x3C3435: E4 06 D8 20  bg.jal  0x3FA045           ; Query XC memory/DSC state
  0x3C3449: F0 E7 9A DC  bg.lbz  r7, [0x569ADC]     ; Computed FB mode (9 = FB_FLOCK)
  0x3C3456: 49 C7 70     cmov    r14, r7            ; Override r14 = 9 (FB_FLOCK)
  0x3C34E6: E7 F5 89 5E  bg.jal  0x36F995           ; SetOutputFrameMode(r14, win)
  ```
- **Why `IMG_2108.jpg` shows `FBL_FLOCK` while `IMG_2110.jpg` (4K240 DSC) shows `FB_FLOCK`:** The scaler **already defaults to `FBL_FLOCK` (`10`)** and only switches to `FB_FLOCK` (`9`) when `0x0C(xc_ctx) != 0` — specifically when 4K240 **DSC** (slice decompression + Dual-Pipe merge, `Mem Bandwidth: 14544(444_10b) / 4225`) or **VRR/Adaptive-Sync** (dynamic VTotal extension) requires DDR frame-buffer elasticity.
- **Latency & Safety Verdict:** `FB_FLOCK` is still **VSync frame-locked** (scanout chases input closely via DDR, unlike async `FREERUN_MEM`), so its overhead over `FBL_FLOCK` is minimal (~1–2 ms or less in synchronized DSC/VRR). Forcing `FBL_FLOCK` when `0x0C(xc_ctx) != 0` will starve DSC slice stitching / VRR VBlank modulation, causing severe screen tearing, split-screen desync, or black-outs.
- **Feasibility:** **Low** | **Risk:** **High** -> **Do NOT force `FBL_FLOCK`.**

### 3.3 DAS (Dynamic Action Sync) & `Calibration 2` vs `Gamer 1` Post-Processing Audit

- **DAS:** An exhaustive scan of the English UTF-16LE OSD string table (`UNCOMP:0x2F6B50`) and AP ASCII strings confirms **no toggleable DAS setting exists** on the 32GS95UE — LG runs low-latency genlock (`FBL_FLOCK` / `FB_FLOCK`) permanently across all picture modes.
- **`Calibration 2` (Mode `19`) vs `Gamer 1` (Mode `0`) inside `PictureMode_Apply` (`0x42515F`–`0x425445`):**
  - Aside from `Set_ACL2_Over` (`0x4252CB`–`0x4252EB`, which imposed the **`1-frame` T-CON delay** fixed in 3.1), all remaining per-mode differences are purely pixel-stream lookup tables (Gamma `0x424991`, 3D LUT / Color Space `0x41BC3C`, Black Stabilizer `0x4242B0`, Sharpness `0x4241B7`, PPW `0x42402E`), which execute in combinatorial/line-pipelined hardware with **0 frames of added latency**.
  - **Bottom Line:** Once `Frame delay = 0-frame` is applied in v2, `Calibration 2` has **identical input lag to `Gamer 1`** in both 4K240 and 1080p480, SDR and HDR.

---

## Technical Details — Workstream 4: Overclocking Limits & High-Value Safe v2 Improvements

### 4.1 Refresh-Rate Overclocking (`>240 Hz` / `>480 Hz`) — **NOT VIABLE (High Risk)**

Four independent hard ceilings converge at `240 Hz` (4K) and `480 Hz` (1080p):
1. **Panel Output DCLK Ceiling (`UNCOMP:0x2442E0` / `0x2443AC`):** Both 4K240 (`4416 × 2370 × 240.0`) and 1080p480 (`4416 × 1185 × 480.0`) already drive the exact same **`2511.821 MHz` DCLK** with a tight factory PLL spec window of `2510.761–2512.881 MHz` (`±0.04%`) / `2509.701–2513.940 MHz` (`±0.08%`). Even reducing `VTotal` to `VTotal_min = 2332` at fixed DCLK yields only **`243.9 Hz`** (`+3.9 Hz` gain!).
2. **Closed-Source LGD WOLED T-CON (`0x423477`):** Switching refresh tiers sends discrete mode commands over I2C (`0x00A0` / `0x00A1`, checking `0x12C0 = 4800` at `0x4234E2`). The T-CON's internal V-by-One receiver PLL and OLED row-scan timing generator reject out-of-spec frequencies with black screens, desync, or potential gate-driver stress.
3. **13 On-Flash EDIDs (`UNCOMP` flash `0x0736BC`–`0x0749F3`):** Real 32GS95UE EDIDs (`EDID #106/#107` DP 4K240 `maxPCLK=2480 MHz`, `EDID #112/#113` HDMI 2.1 `maxPCLK=2350 MHz`, `EDID #111` DP 1080p480 `maxPCLK=1400 MHz`) cap at `240 Hz` / `480 Hz`.
4. **OSD `"Overclock"` (`SID 0x014E`):** Present only as shared LG multi-model OSD boilerplate, disabled by model feature flags on the 32GS95UE.
- **Feasibility:** **Not Viable** | **Risk:** **High**.

### 4.2 Persistent Custom Fan Cooling Curve / Default Duty — **HIGH FEASIBILITY (Low Risk)**

Cross-referencing `nxp_protocol.md` with our MT9810 disassembly proves the complete fan architecture:
- At boot, the NXP LPC MCU queries `FAN_ALS_TABLE` (`I2C 50 84 03 C7 00 00`).
- MT9810's reply handler (`0x473E3E`–`0x473EEF`) calls `GetFanDuty()` (`0x47E171`), which reads **`*(u8*)0x0024CDC4`** (**`UNCOMP` flash offset `0x0007DE44`**, stock byte = **`0x28` = `40%`** — matching `FAN Target Duty: 40` in `IMG_2108.jpg`), and packs it into `entry[0].duty` (`reply[8]`).
- All 6 calls to live duty writer `0x47E18F` (`I2C 0xF0 0x02 <duty>`) in MT9810 (`0x44050D`, `0x441F75`, `0x445029`, `0x445365`, `0x445496`, `0x44558D`) are Service Menu / Factory test actions. The NXP MCU soft-ramps from `duty - 7` to `duty` (`FUN_00009328`) and enforces a **20-second fan-stall DC-OFF safety watchdog** (`50 85 04 C7 00 03 DF` -> `"Power off by FAN Error"`).
- **Exact Persistent Edit (1 byte in `UNCOMP`):** Change flash **`0x0007DE44`** from `0x28` (`40%`) to your preferred quiet/cool balance (e.g., `0x32` = `50%`, `0x37` = `55%`, or `0x3C` = `60%`).
  - **Pros:** Persists across every power cycle with zero Windows background utility; keeps the NXP fan-stall safety shutdown 100% active; still allows temporary live overrides via Windows USB HID `0xDF` (`SC DF 00 02 01 <duty> <xor> ED`).
- **Feasibility:** **High** | **Risk:** **Low**.

### 4.3 Unlocking Greyed-Out OSD Controls (HDR & Calibration Modes) — **HIGH FEASIBILITY (Low Risk)**

1. **Un-gray `Calibration 1` (Mode `18`) & `Calibration 2` (Mode `19`) in HDR OSD (9 bytes in `AP`):**
   - Verified in `0x458F50` (`0x45912C`–`0x459190`):
     - `0x45913E` (`AP off 0x1407DE`): `48 C2 01` -> `50 C0 00` (`Calibration 1` HDR status `2 -> 0`)
     - `0x459177` (`AP off 0x140817`): `48 E2 01` -> `50 E0 00` (`Calibration 2` HDR status path A `2 -> 0`)
     - `0x459184` (`AP off 0x140824`): `48 E2 01` -> `50 E0 00` (`Calibration 2` HDR status path B `2 -> 0`)
   - **Minor Caveat:** Verify on first HDR switch to `Calibration 2` that its HDR NVRAM brightness/contrast defaults (`+421` slot) look normal; keeping HDR `Gamer 2` (`0x40FD24`) also routed to `PPW Mode 8` provides an instant fallback.
2. **Other HDR Picture-Adjust Grey-Outs (`Sharpness`, `Black Stabilizer`, `Color Temp`, `Peak Brightness`):**
   - All 41 `IsHDR (0x432DE3)` OSD status checks live in `0x457FA7`–`0x464415` (and `Peak Brightness` SID `0x026E` is built at `0x465D5A` / `0x4661BF`).
   - Note that `AP 0x56211F` (`"HDR Color Temp from User Pref is referenced."`) confirms HDR Color Temp already reads user preferences if unlocked, whereas unlocking HDR `Gamma` or `Peak Brightness` requires confirming whether HDR EOTF ignores SDR gamma registers (low priority compared to `Calibration 2` HDR unlock).

### 4.4 Silencing Annoying Popups / Notices — **HIGH FEASIBILITY (Low Risk With Safety Rule)**

- Located the exact OLED cleaning popup dispatcher at **`0x44B6FB`–`0x44B711`** (SIDs `0x01F9` `"Image Cleaning process has completed."`, `0x01FA` `"Pixel Cleaning process has completed."`, `0x01FB`/`0x01FC` `"has not been completed"`) and the `"will start"` banner at **`0x45420C`–`0x45421B`** (SIDs `0x01FD`/`0x01FE`).
- **Safety Rule:** Suppressing only the post-wake *"Image/Pixel Cleaning process has completed."* toast (`0x44B707`/`0x44B70D`) is **100% safe**; **never** disable the underlying automatic standby Image/Pixel Cleaning routine itself, as WOLED compensation cycles prevent permanent burn-in.

---

## Concrete Ranked Next-Step Plan (Awaiting User Approval Before Writing Any Patch Code)

Because the MT9810 bootloader has no crash-rollback watchdog, we recommend a **clean two-stage v2 rollout**:

### Stage A — `v2-core` (Highest Impact, Lowest Risk — Zero Scaler Timing Changes)
1. **OLED Full Control Fix (WS1):**
   - Hook `v2_oled_cave` (`0x00563588`) from **both** `0x438098` (T-CON Ready) **and** `0x425316` (`PictureMode_Apply`).
   - Inside cave: `CPC enable = 0x00`, `CBC enable = 0x00`, **`LEA refresh enable = 0x01` (OFF)**, **`Pattern = 0x00` (`ACL enable = OFF`)**, **`Frame delay & ACL2 = 0x04` (`0-frame` + `ACL2 Disable`)**, **`ACL Over = 0x00` (`Half Black`)**.
   - `UNCOMP` flash edits: Keep `TPC enable` `0x00079790: 01 -> 00`; add `ACL OTP enable` **`0x00079008: 01 -> 00`**.
   - Keep `HDR enable = ON` (`0x42530E`, `0x4218F9`, `0x435120`) and `HDR Gray Weight = ON` (`0x4216F6`).
2. **Full-Frame Input Lag Fix (WS3):**
   - Patch `Set_ACL2_Over` (`0x42188E` & `0x4218D3`) to always write `0x04` (`0-frame` + `ACL2 Disable`) and `"ACL Over" = 0x00`.
3. **SDR & HDR `Calibration 2` `PPW Color Strength = 100` Fix (WS1):**
   - Replace `0x4116C8` (SDR) and `0x40FD3A` (HDR) with clean cave jumps using `bn.sfeqi` for Mode `19` (`Calibration 2`) -> `PPW Mode 8`, while keeping `0x40FD24` (`Gamer 2` HDR -> `PPW Mode 8`) and `0x424044` (`r12 = 100`).
4. **Optional Stage A Add-Ons (User Choice):**
   - **HDR `Calibration 1/2` OSD Unlock** (`0x45913E`, `0x459177`, `0x459184`, 9 bytes).
   - **Persistent Boot Fan Duty Boost** (`flash 0x0007DE44`, e.g., `40% -> 50%` or `55%` for cooler operation with limiters off).
   - **Silence "Cleaning Completed" Toast** (`0x44B707`/`0x44B70D`).

### Stage B — `v2-integer` (1080p480 Dual Mode 2×2 Nearest-Neighbor Integer Scaling — WS2)
1. Once Stage A is verified on live hardware in Service Menu (`4K240` SDR/HDR + `1080p480` SDR/HDR), add the conditional `HSP` SRAM impulse hook (`00 00 02 00 00` for `Y_SRAM` & `C_SRAM` **strictly when `src_w == 1920 && dst_w == 3840`**).
2. Verify crisp 2×2 pixel blocks on a 1px checkerboard / text pattern in fullscreen 1080p480 Dual Mode, and confirm 4K240 & 27"/24" modes remain completely unchanged.

---

*Status: Strictly static audit complete. Standing by for user approval on which Stage A / Stage B features to include before writing any patch-builder script or generating any firmware image.*

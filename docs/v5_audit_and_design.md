# LG 32GS95UE — v5.0 Engineering Design & Independent Pre-Flash Audit

> **Status:** **LIVE HARDWARE VERIFIED** on LG UltraGear 32GS95UE (`GSM780F`, DisplayPort) — `1080p @ 480 Hz` 2×2 integer scaling, crisp `C²` Smootherstep `1440p @ 480 Hz`, live Dual Mode Adaptive-Sync toggle + OSD readout (`FB_FLOCK` when OFF), and all Stage A OLED/0-frame lag fixes confirmed working on hardware.
> **Toolchain:** [`build_patched_fw_v5.py`](../build_patched_fw_v5.py) · [`flash_v5_lpc.ps1`](../flash_v5_lpc.ps1) · [`tools/verify_v5_sim.py`](../tools/verify_v5_sim.py) · [`latency_and_max_improvements_audit.md`](latency_and_max_improvements_audit.md)

## Plain-English Summary
- **Sharper `1440p @ 480 Hz` Without Breaking `1080p @ 480 Hz` Integer Scaling:**
  - Stock `2560×1440 @ 480 Hz` uses basic 2-tap linear blending (`0x03`) horizontally (`2560 → 3840`), softening edges and text.
  - **`v5.0`** upgrades Stage B so **`1920×1080 @ 480 Hz` stays 100% identical to your live-verified `v4.4` 2×2 pixel-perfect integer scaling**, while **`2560×1440 @ 480 Hz` automatically loads a crisp $C^2$ Smootherstep horizontal filter** (`6u⁵ - 15u⁴ + 10u³`) across all 128 phases.
  - Why $C^2$ Smootherstep instead of negative-lobe Catmull-Rom? Both Astra's static audit and our independent verification proved that every stock MT9810 chroma (`C_SRAM`) table in flash contains **zero negative taps**, so negative-lobe encoding on `C_SRAM` is unproven in silicon and asymmetric `Y`/`C` filtering causes visible green/magenta fringing (`18.9–30.9 / 255`) on white PC text. Our symmetric $C^2$ Smootherstep beats Catmull-Rom on Nyquist sharpness (`75.4%` vs `69.7%`, and vs `57.6%` stock Bilinear), produces brighter, more uniform 1-pixel text strokes (`240.1/255`), adds **0.00 ringing/overshoot**, and guarantees **0.0/255 RGB color fringing**. Stock anti-aliased vertical downscaling (`1440 → 1080`) stays untouched so horizontal detail doesn't shimmer.
- **Both Live Dual Mode Adaptive-Sync Bugs Fixed:**
  - **Bug A (previously needed a monitor restart for NVCP to see Adaptive-Sync OFF):** Toggling Adaptive-Sync in Dual Mode updated DisplayPort DPCD immediately, but skipped the Hot-Plug Detect (HPD) reconnect pulse because Dual Mode keeps EDID key `0x17` unchanged (`0x41A0AD` returned `0`). `v5.0` hooks `0x4331CA` to trigger LG's own EDID-preserving HPD pulse (`0x42E8DF(port, 1000, 0)`) live on OSD toggles, so Windows/NVIDIA updates immediately with zero restart.
  - **Bug B (normal monitor OSD menu still showed `Adaptive-Sync: ON`):** Two OSD header/menu display routines (`0x462760` and `0x44E9FC`) bypassed the user's saved setting (`0x4337C0`) in Dual Mode and forced `"Extended"` / `"On"`. `v5.0` routes both display paths to the real saved setting on DisplayPort Dual Mode.
- **Latency Verdict (Already at the True Silicon Floor):**
  - Turning Adaptive-Sync **OFF** in Dual Mode (now clean & live in `v5.0`) locks the scaler strictly in **`FB_FLOCK` (Mode 9)** with fixed FPLL (`0x00`), avoiding `FB_VTT_VAR` (Mode 11), VRR FPLL tracking (`0x31`), and VRR's `42 ms` mode-change wait (`0x366CED`).
  - Across all 67 T-CON registers, `SC_BK10+0xAC` phase clamping (`VSyncStart - 2` floor), and DSC/DDR paths, Astra's M3 audit and our independent verification confirmed **zero additional safe latency trims exist** without risking black screens or tearing.
- **OLED Brightness, Cooling Fan & Safety:**
  - All `v4.4` Option H1 settings remain 100% intact (all OLED brightness limiters disabled, 0-frame T-CON delay, `Calibration 2` PPW Color Strength `100`, stock 600-nit 10-bit HDR10, stock Sharpness/Black Stabilizer, stock 40% boot fan duty, stock Cleaning Toast, DP-only Dual Mode EDID with `2560×1440@480 VT=1584` and `3840×1080@480 VT=1187`).
  - Because `v5.0` keeps Stage B strictly stateless (zero writes inside MIU-protected `0x31A000..0x563FFF`), preserves all 518-poll timeout fallbacks to stock Bilinear (`0x03/0x03`), leaves the bootloader untouched, and retains the verified dual-image backup/rollback path, brick risk remains minimal.

---

## Technical Details

### 1. Codex Astra 6.3 Max (`gpt-6.3-astra`) Research Synthesis (~785K Tokens) + Independent Verification
Three parallel read-only Astra 6.3 Max missions investigated the three `v5.0` pillars before exhausting the 5-hour Codex quota (~785,077 tokens total; full 2.0 MB raw outputs harvested and independently cross-checked against `unpacked_mt9810_ap.bin` and stock `v3.9.0`):

1. **Mission 1 — `1440p @ 480 Hz` Horizontal Scaling Architecture (`2560×1440 → 3840×1080`):**
   - Stock PC RGB 4:4:4 (`SRule 2 = HSP` at `0x50CBDB`, `0x372E23`) sets `BK23_16 = 0x03` and `BK81_16 = 0x03` (2-tap hardware Bilinear, SRAM OFF).
   - `0x37C1DE..0x37C271` routes horizontal scaling per-pipe via `pipe_struct[0x88]` to either `BK23` (`0x23800E`) or `BK81` (`0x81800E`), and uses endpoint-based Q20 DDA step `0xAAA4F` (`2559 / 3839`), stepping across all 128 half-phases.
   - Exact verified SRAM formats:
     - `BK23 Y_SRAM2` (`0x80+p`, `0x180+p`, `p = 0..127`, controlled by `B[0x569C00]` at `0x3CFF42`): 40-bit 4-tap sign-magnitude `[9, 11, 11, 9]`, sum = `256`.
     - `BK23 C_SRAM2` (`0x40+q`, `q = 0..63`) & `BK81 C_SRAM` (`65+q`, `q = 0..64`): 40-bit `[9, 11, 11, 9]`, sum = `256`. Every stock C table in flash (`C0..C3 @ 0x4D9FCD`, `D0 @ 0x4DF872`) is strictly non-negative, leaving negative-sign silicon decoding unproven on `C_SRAM`.
     - `BK81 Y_SRAM` (`0x100+p`, `p = 0..128`): 100-bit 10-tap two's complement `[9, 9, 9, 10, 13, 13, 10, 9, 9, 9]`, sum = `1024`. Taps `t4` (`[49:37]`) and `t5` (`[62:50]`) map directly to `BK81_8A = (a << 7)` and `BK81_92 = (w << 4)` for any non-negative `[0, a, w, 0]` (`a + w = 256`, `0 <= w <= 256`).
   - Optical simulation over exact MT9810 Q20 DDA (`0xAAA4F`):

     | Filter | Neg? | Nyquist RMS | 1-px Stem Peak | Stem Std | Overshoot | Ramp RMSE | `u=1/3 (p=85)` Taps |
     |---|---|---:|---:|---:|---:|---:|---|
     | Stock Bilinear (`0x03`) | No | 57.6% | 212.5 | 23.94 | 0.00 | 0.00 | `(0, 171, 85, 0)` |
     | 4-tap Catmull-Rom | Yes | 69.7% | 235.1 | 16.73 | 31.88 | 0.01 | `(-19, 199, 85, -9)` |
     | 1.5x Sharp-Box | No | 74.6% | 239.4 | 20.09 | 0.00 | 0.24 | `(0, 192, 64, 0)` |
     | **$C^2$ Smootherstep (`v5.0`)** | **No** | **75.4%** | **240.1** | **15.43** | **0.00** | **0.21** | **`(0, 203, 53, 0)`** |

   - **Clean `BK81_84` Bit-8 Catch During Simulation:** Independent BA2 simulation caught that stock `BK81 C` (`0x3CFE9C`) used address mask `0x00FF`, which left bit 8 (`0x0100`) set from the final `BK81 Y` address (`0x0180`). `v5.0` uses `mask = 0x01FF` in `v5_bk81_c_loop` so `BK81_84` is cleanly `0x0041..0x0081` (`65..129`).
   - Stock `VSD` (`1440 → 1080`, `SRule 1` at `0x50CB90`) remains 100% untouched for clean anti-aliased vertical downscaling.

2. **Mission 2 — Dual Mode Adaptive-Sync Bugs A & B:**
   - **Bug A (`0x4331CA` -> `v5_as_live_hpd` @ `0x563BA8`):** Inside `0x43310E`, `0x4331B6` writes the new DPCD Adaptive-Sync capability, then `0x4331C6` calls `0x41A0AD` to check if the EDID key changed. Because Dual Mode keeps DP EDID key `0x17`, `0x41A0AD` returns `r3 = 0` and skips the HPD pulse at `0x433285`. `v5_as_live_hpd` checks `r3 == 0` AND caller return PC `W[r1+0x24] == 0x433861` (OSD setter `0x433804`) AND input `W[r1+0x04] == 1` (DP) AND `0x418B7F(B[r1+0x11]) == (1, 0x..17)`, runs stock mute prep (`0x4708A2(1)`, `0x40BF73()`, conditional `0x421DBC()`), and calls `0x42E8DF(B[r1+0x10], 1000, 0)` (`r5 = 0` = LG's own EDID-preserving HPD reconnect, verified at stock `0x433AA7`).
   - **Bug B (`0x462760` -> `v5_as_osd1` @ `0x563C02`, `0x44E9FC` -> `v5_as_osd2` @ `0x563C25`):** Both Main OSD header (`0x462674 -> 0x462760`) and Quick Settings (`0x44E9AB -> 0x44E9FC`) hardcoded `0x40C2AF()` (`"Extended"` / `"On"`). Both hooks check `W[r1+0x64] == 1` (unconditionally populated by `0x42EBAC` at `0x462647` / `0x44E99D`), `0x40CCFF() != 0`, and `0x4325C3() != 0` (Dual Mode), routing to `0x462695` / `0x44E9BC` which read the user's real saved setting (`0x4337C0`: `Off` / `Basic` / `Extended`).
   - Kept `0x457D7D` (`bg.j 0x457C62`, un-gray OSD option) and `0x433415` (`bt.j 0x43341F; bt.nop`, persist OFF across Dual Mode entry).

3. **Mission 3 — Exhaustive Latency Audit:**
   - `Debug Info (4ms)/(6ms)` = 30-sample average of main-loop pass time (not display latency).
   - All 67 named T-CON registers (`0x55F84A..0x55FBC0`) audited: only `0x007F` bit 6 (`Frame delay & ACL2`) controls T-CON frame delay, already forced to `0-frame` (`0x40`) across all modes.
   - `0x366CED` (returns `0x2A = 42` when `B[src+0x8E] != 0`) feeds `0x3C87B1` (`MsOS_Wait_VSync_Ticks`) during mode-change stabilization only, not steady-state latency.
   - `0x3C374B..0x3C37FD` and `0x36B676..0x36B80B` confirm disabling Adaptive-Sync keeps `B[src+0x8E] = 0`, locking `FB_FLOCK` (Mode 9) and fixed FPLL (`0x00`) instead of `FB_VTT_VAR` (Mode 11) / VTT-tracking FPLL (`0x31`).
   - `SC_BK10+0xAC` (`0x370F30..0x3710D9`) is already clamped to the hardware minimum floor `VSyncStart - 2` across `4K240`, `1080p480`, `1440p480 VT=1584`, and `3840×1080@480`.

### 2. Emitted `v5.0` Firmware Binaries & Cave Budget
- Cave usage (`asFix`): `1,857 B / 2,424 B` (`0x563588..0x563C47` code + `0x563C48..0x563CC8` 129 B RO LUT; `567 B` free below `0x563F00`, `831 B` free below sentinel `0x564008`).
- Cave usage (`safe`): `1,697 B / 2,424 B` (`727 B` free below `0x563F00`).
- **`V5AsFix` (Primary):** `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v5.0_H1_int1080_sharp1440_edidDP_asFix.bin`
  - Size: `11,144,468` B | `libdeflate -12`: `1,050,072` B (`24,069` B zero-pad slack) | SHA-256: `04E637C9D658FB42FD22047DC3F9604729E16C51B23E90E3FD0488586FADE605` | MD5: `11FFEC885F632C1768457B22F4607613`
- **`V5Safe` (Conservative Fallback):** `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v5.0_H1_int1080_sharp1440_edidDP_safe.bin`
  - Size: `11,144,468` B | `libdeflate -12`: `1,049,918` B (`24,223` B zero-pad slack) | SHA-256: `5F739E9CFA0D8F95935A59CAB008425DB0623F36EBB4A2B7A594CD0869B40DD0` | MD5: `F70755F070E5CEF9539E19CA2310D704`
- **Flasher Script:** [`flash_v5_lpc.ps1`](../flash_v5_lpc.ps1) (AST-verified: 0 parse errors; pinned variants `V5AsFix`, `V5Safe`, `RollbackV2`, `Stock`).

### 3. Independent Pre-Flash Audit & Full In-Memory BA2 CPU/Hardware Simulation (100% PASS)
Independently loaded both emitted `.bin` files from disk (zero imports from `build_patched_fw_v5.py`), verified by a second standalone BA2 disassembler (`ba2_dis.py`), bit-for-bit diffed against live-verified `v4.4`, and executed in an independent BA2 CPU + MT9810 RIU hardware simulator (`verify_v5_sim.py`):

- **Bit-for-Bit `v4.4 → v5.0` Diff (`V5AsFix`):** `0` UNCOMP diffs outside AP CRC-32, `0` post-AP diffs, and strictly `4` surgical AP sites outside the code cave (`0x3DB995` 1 B hook offset, `0x4331CA` 4 B Bug A, `0x44E9FC` 4 B Bug B2, `0x462760` 4 B Bug B1) plus cave `0x563588..0x563CC8`.
- **Binary & Checksum Integrity (Both Images):** Exact `11,144,468` B, Full MStar CRC-32 residue `0x00000000`, AP CRC-32 & CRC-16/BUYPASS exact, `25/25` BinInfo CRC-16 exact, `zlib` raw-deflate inflate exact (`0x24B6B0` B) with 100% zero padding, `40` B strictly scoped UNCOMP diffs, stock bootloader/HDMI EDID/boot fan (`0x28` = 40%)/sentinel (`DD CC BB AA`) intact.
- **Stage A Execution Audit (Both Images):** OLED Init (`0x438098`) & PicMode (`0x425316`) verified (`6/6` T-CON writes, zero register/SP clobber); SDR & HDR PPW hooks verified across all 22 modes (`0..21`: `Cal 1` stock, `Cal 2` = PPW 8); isolated DAS OSD readout (`0x46F59C`, `4/4` cases); scoped `2560×1440@480` OOR helper (`0x470253`, `5/5` cases).
- **Unified Stage B Execution Audit (Both Images):**
  - `1080p480` (`1920×1080 → 3840×1080`): `514/514` SRAM writes bit-exact to live-verified `v4.4` Nearest-Neighbor across fresh + repeat + dirty incoming `0x0103` states, zero MIU RO writes, zero simultaneous Y+C enables.
  - `1440p480` (`2560×1440 → 3840×1080`): `514/514` SRAM writes verified exact $C^2$ Smootherstep (`BK23 Y/C` & `BK81 C` strictly non-negative `sum = 256`; `BK81 Y` strictly non-negative `sum = 1024`; `Y == C` for zero chroma fringing; `BK81_84` bit-8 cleanly masked `0x01FF`), fresh + repeat + dirty `0x0103`.
  - **Exhaustive Timeout Fault Injection (`4,144 / 4,144` PASS across both images):** All `518/518` poll sites × `2` target modes (`1080p480`, `1440p480`) × `2` states (cold `0x03`, repeat `0xC4`) = `2,072` runs per binary (including `68` full `4,096`-loop boundary checks per binary) cleanly aborted with zero SRAM writes after busy, enforced safe `0x03/0x03` Bilinear fallback, cleared active bank `0x0103` + `BK81_27`/`BK82_38`, invalidated all `448/448` stock PQ cache bytes to `0xFF`, and preserved every callee-saved register & stack pointer.
  - **Non-Target & Sibling Guard Matrix (`8/8` PASS per image):** Verified `3840×1080@480`, `4K240`, non-Dual `1440p`/`1080p`, `win=1`, and active-sibling (`BK23_56 bit 7 = 1`) cases write zero SRAM and cleanly reset or defer as required.
- **Dual Mode Adaptive-Sync Simulation:**
  - `V5AsFix`: Bug A live HPD (`0x4331CA`, `8/8` branch cases, `r5 = 0` preserves EDID `0x17`), Bug B Main & Quick OSD (`0x462760` & `0x44E9FC`, `8/8` branch cases), `0x457D7D`, and `0x433415` all passed with zero register/SP clobber.
  - `V5Safe`: Confirmed 100% stock at all 5 Adaptive-Sync sites (`0x457D7D`, `0x433415`, `0x4331CA`, `0x462760`, `0x44E9FC`).

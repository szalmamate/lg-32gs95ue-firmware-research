# LG UltraGear 32GS95UE — Firmware Reverse-Engineering & Custom Patch Toolchain (`v5.0`)

Clean-room static reverse-engineering, two-pass BA2 binary patching, hardware scaler polyphase filter design, independent in-memory CPU/RIU simulation, and USB-I2C/DDC keepalive flashing research for the **LG UltraGear 32GS95UE** (`GSM780F`, Dual-Mode 4K 240 Hz / 1080p 480 Hz WOLED monitor).

> **No proprietary files included:** This repository contains **only** original research documentation, our custom two-pass BA2 assembler/patchers, independent BA2 simulator, companion verification/telemetry utilities, and flashing scripts. No LG firmware binaries (`.bin`), DLLs (`.dll`), executables (`.exe`), or archives (`.zip`) are redistributed here. Users must supply their own untouched stock `V3.9.0` firmware image and local LG OnScreen Control installation.

---

## Live-Verified Milestones (`v2` → `v5.0`)

All features in **`v5.0`** (`V5AsFix`) have been **verified live on retail hardware** (`MONITOR\GSM780F`, DisplayPort DSC):

| Feature | Stock `V3.9.0` | Custom **`v5.0`** (`V5AsFix`) | Live Status |
|---|---|---|---|
| **`1080p @ 480 Hz` Dual Mode Scaling** | Soft 2-tap horizontal Bilinear (`0x03`) | **True 2×2 Nearest-Neighbor Integer Scaling** (stateless `SC_BK23` + `SC_BK81` SRAM, `0xC4`) | **Verified (Macro)** |
| **`2560×1440 @ 480 Hz` Dual Mode** | Blocked (`Out of Range`) + soft Bilinear | **Native DP EDID (`VT=1584`, DSC-safe `HBlank=160`) + Scoped OOR + Crisp `C²` Smootherstep Horizontal Filter (+31% Nyquist contrast, 0 ringing, 0 color fringing)** | **Verified Live** |
| **`3840×1080 @ 480 Hz` Full-Width Dual Mode** | Not advertised in EDID | **Native DP EDID (`VT=1187`)** — true 3,840-column RGB 4:4:4 paired-row 480 Hz | **Verified (Macro + 960 fps)** |
| **Dual Mode Adaptive-Sync Control** | Greyed out / forced ON (`FB_VTT_VAR`) | **Unlocked in OSD + Live EDID-Preserving DP HPD Reconnect (`0x4331CA`) + True Main/Quick OSD Readout (`0x462760`/`0x44E9FC`)** — locks **`FB_FLOCK`** on demand | **Verified Live** |
| **Input Latency (`Calibration 1 & 2` / All Modes)** | `1-frame` T-CON delay in non-gaming modes (`+4.17 ms` @ 240 Hz / `+2.08 ms` @ 480 Hz) | **`0-frame` T-CON delay across ALL modes + `FB_FLOCK` + `VT=1584` zeroed line-buffer delta (`-41–45 µs`)** — verified silicon floor | **Verified Live** |
| **OLED Luminance Limiters & `Calibration 2` PPW** | `CPC`, `CBC`, `LEA`, `ACL`, `ACL2`, `TPC` active; HDR Cal 1/2 greyed; PPW capped | **Persistent OLED controls OFF across all modes + SDR & HDR `Calibration 2` `PPW Color Strength = 100`** (`Calibration 1` & stock 600-nit 10-bit HDR10 untouched) | **Verified Live** |
| **Safety & Maintenance Integrity** | Stock | **100% stateless code cave (0 MIU RO writes), 4,144/4,144 timeout-fallback sim passes, stock Cleaning Maintenance state, stock 40% fan duty, stock bootloader** | **Audited + Live** |

### Live Macro Proof: 2×2 Nearest-Neighbor Integer Scaling (`1080p @ 480 Hz`)

In stock firmware, fullscreen `1080p @ 480 Hz` Dual Mode is horizontally soft because the MediaTek/MStar `MT9810` runs its horizontal upscaler (`1920 → 3840`) in 2-tap Bilinear mode (`0x03`) while the OLED T-CON physically pairs rows vertically (`1080 → 2160`) in silicon. Stage B programs both `SC_BK23` and `SC_BK81` horizontal polyphase SRAM banks with bit-exact impulses (`0xC4`), producing razor-sharp 2×2 pixel blocks:

![1080p @ 480 Hz 2x2 Nearest-Neighbor Integer Scaling Macro](docs/images/v2_integer_1080p480.jpg)

---

## Hardware Architecture Overview

Static analysis of the stock `V3.9.0` (`0x3DED6053`) image and host utilities mapped the monitor's three-chip control topology:

| Subsystem | Silicon / Identifier | Role |
|---|---|---|
| **Main Scaler SoC** | MediaTek / MStar `MT9810` (32-bit Beyond Architecture `BA2` ISA) | DisplayPort/HDMI RX, Dual-Pipe scaling (`SC_BK23` + `SC_BK81`), OSD, Picture Mode / PPW engine, I2C master to T-CON & NXP MCU. Bootloader (`0x00000000`–`0x00010FFF`) + uncompressed `UNCOMP` segment (`0x00031080`–`0x001499DF`) + raw-deflate compressed AP (`0x001499E0`–`0x0024FDBD`, `2,406,064` B unpacked at RAM `0x00318960`, MIU write-protected `0x31A000`–`0x563FFF`). |
| **USB Bridge & Fan/LED MCU** | NXP LPC11Uxx (`VID_043E&PID_9A8A` HID/I2C/VCOM; `PID_9C29` USB MSC during updates) | USB-to-I2C bridge (`lpcusbsio.dll`, `400 kHz`), Hexagon lighting, fan PWM & 20 s stall watchdog, and 16 MB SPI flash staging drive for MT9810 updates. |
| **Panel Controller** | LG Display WOLED T-CON (`LW315AQK-ESG1` / `6870C-1048A`) | Receives `3840×2160 @ 240 Hz` or `3840×1080 @ 480 Hz` (identical `H_Total=4416`, `f_H=568.800 kHz`, `DCLK=2511.82 MHz`; vertical 2× row-paired in silicon); hosts OLED luminance/protection registers (`CPC`, `CBC`, `LEA`, `ACL`, `ACL2`, `Frame delay`). |

---

## What Custom Firmware `v5.0` Implements

[`build_patched_fw_v5.py`](build_patched_fw_v5.py) compiles, disassembles, CFG-checks, and verifies two deterministic outputs from stock `V3.9.0`:

- **`V5AsFix` (Recommended Primary):** `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v5.0_H1_int1080_sharp1440_edidDP_asFix.bin` — Full `v5.0` (`Option H1` Stage A + Unified Stage B `1080p480` Integer & `1440p480` `C²` Smootherstep + DP Dual Mode EDID + Live Dual Mode Adaptive-Sync Bug A & B fixes).
- **`V5Safe` (Conservative Fallback):** `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v5.0_H1_int1080_sharp1440_edidDP_safe.bin` — Identical scaling, OLED, and EDID upgrades, with all 5 Adaptive-Sync sites left 100% stock.

### 1. Unified Stateless Stage B: `1080p480` Integer + `1440p480` Crisp `C²` Smootherstep

- **`1920×1080 → 3840×1080` (`1080p @ 480 Hz` Dual Mode):** Preserves bit-exact 2×2 Nearest-Neighbor impulses across all 514 SRAM writes (`BK23 Y/C` + `BK81 Y/C`), identical to live-verified `v2`/`v4.4`.
- **`2560×1440 → 3840×1080` (`1440p @ 480 Hz` Dual Mode):** Replaces stock 2-tap Bilinear (`0x03`) horizontally with a 129-byte read-only **`C²` Smootherstep** LUT (`w(u) = 6u⁵ - 15u⁴ + 10u³`, `a = 256 - w`) across all 128 half-phases of the MT9810 Q20 endpoint DDA (`0xAAA4F`), while leaving stock anti-aliased vertical downscaling (`VSD`, `SRule 1 @ 0x50CB90`) untouched.
- **Why `C²` Smootherstep Beat Catmull-Rom:** Static inspection proved every stock MT9810 chroma table (`C0..C3 @ 0x4D9FCD`, `D0 @ 0x4DF872`) has **zero negative taps**, leaving negative-lobe sign decoding on `C_SRAM` unproven in silicon and causing `18.9–30.9 / 255` green/magenta edge fringing if `Y` and `C` use asymmetric filters. Optical simulation over the exact hardware DDA (`0xAAA4F`):

| Horizontal Filter (`2560 → 3840`) | Negative Taps? | Nyquist RMS | 1-px Stem Peak | Stem Std (Uniformity) | Overshoot (Ringing) | Chroma Fringe | `u = 1/3 (p = 85)` Taps |
|---|---|---:|---:|---:|---:|---:|---|
| Stock Bilinear (`0x03`) | No | 57.6% | 212.5 | 23.94 | 0.00 | 0.0 / 255 | `(0, 171, 85, 0)` |
| 4-tap Catmull-Rom (`a = -0.5`) | Yes | 69.7% | 235.1 | 16.73 | 31.88 | High if asym | `(-19, 199, 85, -9)` |
| 1.5× Sharp-Box | No | 74.6% | 239.4 | 20.09 | 0.00 | 0.0 / 255 | `(0, 192, 64, 0)` |
| **`C²` Smootherstep (`v5.0`)** | **No** | **75.4%** | **240.1** | **15.43** | **0.00** | **0.0 / 255** | **`(0, 203, 53, 0)`** |

- **Hardened Hardware Invariants:** Strictly stateless (zero DRAM writes inside MIU write-protected `0x31A000..0x563FFF`), `win=0` only (`0x3DB992`), sibling guard (`BK23_56 bit 7 == 0`), pre-phase `0x03/0x03` disable before SRAM writes, `0x01FF` `BK81_84` bit-8 cleanup (caught by [`tools/verify_v5_sim.py`](tools/verify_v5_sim.py)), bounded `4,096`-poll timeout abort cleanly reverting to stock Bilinear (`0x03/0x03`), deferred atomic commit, and full `4 × 112 B` stock PQ SRAM cache invalidation (`0xFF`).

### 2. Native DisplayPort Dual Mode `2560×1440 @ 480 Hz` & `3840×1080 @ 480 Hz`
- Patches only the DisplayPort Dual Mode EDID (`flash 0x000747F4`, 384 B; HDMI 2.1 EDID untouched) with two verified DisplayID Type I timings while keeping stock `1920×1080 @ 480 Hz` primary fallback:
  - **`2560×1440 @ 480.00 Hz`:** `HT=2720 (HBlank=160 >= 140 DSC clean floor)`, `VT=1584`, `PCLK=2068.07 MHz` (`T_active = 1893.9 µs <= 1897 µs`, zeroing out `+41–45 µs` scaler line-buffer offset).
  - **`3840×1080 @ 480.00 Hz`:** `HT=4000 (HBlank=160 >= 148 DSC clean floor)`, `VT=1187`, `PCLK=2279.04 MHz` (`T_active <= 1897 µs`).
- Hooks `0x470253` (`v5_oor_1440p_helper`) to permit `2560×1440` strictly when `panel_height == 1080 && input_w == 2560 && input_h == 1440` (zero relaxation of other Out-of-Range protections).

### 3. Complete Live Dual Mode Adaptive-Sync Unlock + Bug A & Bug B Fixes (`V5AsFix`)
- **OSD Unlock & Persistence:** `0x457D7D` un-grays Adaptive-Sync in Dual Mode OSD; `0x433415` preserves the user's OFF state across Dual Mode switches.
- **Bug A Fix (`0x4331CA` → `v5_as_live_hpd`):** Toggling Adaptive-Sync live from OSD updated DPCD, but skipped HPD because Dual Mode keeps EDID key `0x17` (`0x41A0AD` returns `0`). Our hook detects live OSD toggles (`W[r1+0x24] == 0x433861`) on DisplayPort Dual Mode (`0x418B7F == (1, 0x..17)`), runs stock mute prep, and calls `0x42E8DF(port, 1000, 0)` (`r5 = 0` = LG's own EDID-preserving HPD reconnect, verified at stock `0x433AA7`) so Windows/NVIDIA Control Panel updates immediately without restarting the monitor.
- **Bug B Fix (`0x462760` → `v5_as_osd1`, `0x44E9FC` → `v5_as_osd2`):** Routes both Main OSD header and Quick Settings on DP Dual Mode to the real saved setting (`0x4337C0`: `Off` / `Basic` / `Extended`) instead of hardcoded `Extended`/`On`.
- **Latency Benefit:** Turning Adaptive-Sync OFF in Dual Mode keeps `B[src+0x8E] = 0`, locking **`FB_FLOCK` (Mode 9)** with fixed FPLL (`0x00`) instead of `FB_VTT_VAR` (Mode 11) / VRR FPLL tracking (`0x31`) and avoiding VRR's `42 ms` mode-switch settling wait (`0x366CED`).

### 4. Preserved Stage A Core Fixes (`Option H1` Baseline)
- **Dual-Hooked Persistent OLED Controls (`0x438098` + `0x425316` → `v5_oled_apply`):** Fixes the cold-boot State 36 race and enforces `CPC=0`, `CBC=0`, `LEA=1` (active-low OFF), `Pattern=0`, `Frame delay & ACL2 = 0x04` (`0-frame` delay + `ACL2 Disable`), and `ACL Over = 0x00`, plus flash-backed `TPC=0` (`0x00079790`) and `ACL OTP=0` (`0x00079008`), `HDR enable=ON` (`0x421728`), and `HDR Gray Weight=ON` (`0x4216E0`).
- **SDR & HDR `Calibration 2` `PPW Color Strength = 100`:** Clean unsigned `bn.ori` + `bg.beq` caves at `0x4116C8` (SDR) and `0x40FD3A` (HDR) + HDR `Gamer 2` (`0x40FD24`) + `0x424044` (`r12 = 100`), un-grayed HDR `Calibration 1 & 2` OSD (`0x45913E/77/84`), and isolated `DAS Mode` OSD readout (`0x46F59C`).
- **Intentionally Preserved 100% Stock (Based on Live Testing & Audits):**
  - Stock 600-nit 10-bit HDR10 tonemapping (live testing showed raising the TMO ceiling to 1,000 nits dims midtones overall on this panel).
  - Stock OLED Cleaning Maintenance state & toasts (`[0x674427]` untouched so standby panel cleaning accounting is never disturbed).
  - Stock Sharpness, Black Stabilizer, HDMI 2.1 Dual Mode EDID, and **`40%` boot fan duty** (`0x28` @ `0x0007DE44`; live HID `0xDE` probing proved the NXP board `I2C 0x48` sensor reads `255 °C` unpopulated on retail hardware).

---

## Key Hardware & Reverse-Engineering Discoveries

Detailed technical audits are preserved in [`docs/`](docs/):
- **[`docs/v5_audit_and_design.md`](docs/v5_audit_and_design.md):** Complete `v5.0` architecture, `C²` Smootherstep vs. Catmull-Rom optical simulation, Adaptive-Sync Bug A/B root causes, and independent BA2 simulation results (`4,144/4,144` timeout fault injections).
- **[`docs/latency_and_max_improvements_audit.md`](docs/latency_and_max_improvements_audit.md):** Exhaustive latency audit proving `FB_FLOCK` (Mode 9) + `0-frame` T-CON (`0x007F` bit 6) + `SC_BK10+0xAC` (`VSyncStart - 2` clamp) is the true silicon floor, DSC splitter blanking limits (`>= 140/148 px`), and all 67 named T-CON registers.
- **[`docs/tier0_cru_live_verification_report.md`](docs/tier0_cru_live_verification_report.md):** Zero-flash CRU macro optical proof (`1.95×` B/W and `2.10×` R/B FFT spatial frequency ratio) and 960 fps slow-motion frame-cadence proof of native `3840×1080 @ 480 Hz` RGB 4:4:4.
- **[`docs/v3_frontiers_deep_dive.md`](docs/v3_frontiers_deep_dive.md):** Deep-dive analysis of panel timing tables (`UNCOMP:0x2442E0`), why 4K 360 Hz is physically blocked by the `LW315AQK-ESG1` T-CON's fixed `568.800 kHz` / `2511.82 MHz` line/pixel-clock ceiling, hardware calibration slots (1D LUT + 3×3 Matrix live, 17³ 3D LUT stubbed), and NXP thermal telemetry.
- **[`docs/anamorphic_480hz_guide.md`](docs/anamorphic_480hz_guide.md):** Practical setup guide for `3840×1080 @ 480 Hz` anamorphic 16:9 gaming with ReShade/Magpie shaders in [`tools/anamorphic_480hz/`](tools/anamorphic_480hz/).
- **[`docs/v2_feasibility_audit.md`](docs/v2_feasibility_audit.md):** Original `v2` static reverse-engineering report and register/timing tables.

---

## The 19-Second Keepalive Flasher (`flash_v5_lpc.ps1`)

The monitor stages MT9810 SPI flash updates via an internal NXP USB Mass Storage drive (`VID_043E&PID_9C29`) opened via I2C (`VCP 0xF2 = 7 → 5`), but enforces a **~19-second inactivity watchdog** that forcibly unmounts the drive mid-copy unless kept alive. [`flash_v5_lpc.ps1`](flash_v5_lpc.ps1) replicates LG OnScreen Control's exact keepalive protocol:

1. **Auto-relaunches in 32-bit x86 PowerShell (`SysWOW64`)** to load 32-bit `lpcusbsio.dll` and stops the OnScreen Control background service.
2. **Pre-flight Integrity & Live Probe:** Verifies target `.bin` size (`11,144,468` B) and exact pinned SHA-256, opens DisplayPort/HDMI DDC/CI (`dxva2.dll`), opens NXP I2C (`VID_043E&PID_9A8A`, `400 kHz`), and validates live `VCP 0xC9` firmware version.
3. **2-Second Background DDC/CI Keepalive Thread:** Polls `GetVCPFeatureAndVCPFeatureReply(0xF2)` every `2,000 ms` before switching to MSC mode.
4. **Verified `WriteThrough` Staging & Handoff:** Streams in 64 KB `WriteThrough` chunks to `<Drive>:\LG_MNT\` (keeping basenames `<= 57` chars under MT9810's 64-byte path buffer), locks/dismounts the volume, performs a **fresh read-back SHA-256 & MD5 verification straight from NXP SPI flash** (aborting *before* flashing on any mismatch), stops keepalive, and triggers handoff via `VCP 0xF2 = 6`.

---

## Repository Structure

```text
lg-32gs95ue-firmware-research/
├── README.md
├── LICENSE
├── .gitignore
├── build_patched_fw_v5.py                       # Flagship v5.0 two-pass BA2 assembler, patcher, CFG & CRC verifier
├── flash_v5_lpc.ps1                             # Flagship v5.0 keepalive USB-I2C/DDC verified flasher (Windows)
├── build_patched_fw_v2.py                       # Legacy v2 builder (kept for v2 reproducibility / RollbackV2)
├── flash_v2_lpc.ps1                             # Legacy v2 flasher
├── tools/
│   ├── verify_v5_sim.py                         # Independent zero-dep BA2 CPU + MT9810 RIU hardware simulator (4,144 timeout tests)
│   ├── log_thermal_hid.py                       # Strictly read-only NXP HID 0xD1/0xDE thermal & fan telemetry probe
│   ├── test_3840x1080_verify.html               # DPI-aware 1:1 optical & 48-box 480 Hz frame-skipping verifier
│   └── anamorphic_480hz/
│       ├── Anamorphic_3840x1080_480Hz.fx        # ReShade 2:1 vertical downsample shader for 3840x1080@480
│       └── Anamorphic_V2to1_3840x1080.hlsl      # Magpie 2:1 vertical downsample shader for 3840x1080@480
└── docs/
    ├── v5_audit_and_design.md                   # v5.0 architecture, C² Smootherstep math, AS fixes & BA2 sim report
    ├── latency_and_max_improvements_audit.md    # Full latency audit (FB_FLOCK, 67 T-CON regs, SC_BK10+0xAC, DSC)
    ├── tier0_cru_live_verification_report.md    # Live optical & 960 fps proof of 3840x1080@480 RGB 4:4:4
    ├── v3_frontiers_deep_dive.md                # Panel T-CON limits (why 4K360 isn't possible), timings & calibration
    ├── anamorphic_480hz_guide.md                # Anamorphic 3840x1080@480 gaming setup guide
    ├── v2_feasibility_audit.md                  # Original v2 static reverse-engineering report
    └── images/
        └── v2_integer_1080p480.jpg              # Macro proof of 2x2 nearest-neighbor integer scaling at 1080p480
```

---

## Usage Instructions (`v5.0`)

### Prerequisites

1. **Python 3.10+** (standard library only — zero `pip` dependencies).
2. **`libdeflate-gzip`** on your `PATH` (or passed via `--libdeflate <path>`). Required to re-compress the 2.4 MB BA2 AP image with `-12` inside the `1,074,141`-byte flash slot (~24 KB slack).
3. **Untouched stock firmware image** (`32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin`, `11,144,468` B, SHA-256 `fbccdeab0ee59f8c49776165c2c2a3cae756ff826afcf629b429e5614c0d8dc0`), obtained from your own LG OnScreen Control update package.
4. **Windows + LG OnScreen Control installed** (for `lpcusbsio.dll` when flashing; monitor USB upstream cable **and** DisplayPort cable both connected, DDC/CI ON).

### Step 1 — Build & Self-Verify `v5.0` Firmware Images (Offline)

`build_patched_fw_v5.py` defaults to `--dry-run` (pure in-memory verification; writes zero files). Pass `--write` to emit verified `.bin` files:

```powershell
# Primary v5.0 build (1080p480 Integer + 1440p480 C² Smootherstep + DP EDID + Live Dual Mode AS Fix)
python build_patched_fw_v5.py `
  --stock-bin "path\to\32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin" `
  --out-dir ".\out" --unlock-dualmode-as --write

# Optional Conservative Fallback (stock Dual Mode Adaptive-Sync)
python build_patched_fw_v5.py `
  --stock-bin "path\to\32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin" `
  --out-dir ".\out" --write
```

*(If `libdeflate-gzip` is not on your `PATH`, pass `--libdeflate "path\to\libdeflate-gzip.exe"`.)*

### Step 2 — Run the Independent BA2 CPU/RIU Simulation Audit (Optional, Recommended)

Independently verifies both emitted `.bin` files from disk (CRCs, BinInfo `25/25`, Stage A hooks, all 514 SRAM entries for `1080p480` NN & `1440p480` `C²` Smootherstep, 4,144 synthetic poll-timeout fault injections, non-target/sibling guards, and all 16 Adaptive-Sync Bug A/B cases):

```powershell
python tools/verify_v5_sim.py `
  --stock-bin "path\to\32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin" `
  --out-dir ".\out"
```

#### Expected Reproducible Output Checksums

| Release / Variant | Output Filename | Cave + LUT | `libdeflate -12` | SHA-256 |
|---|---|---:|---:|---|
| **`v5.0` Primary (`V5AsFix`)** | `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v5.0_H1_int1080_sharp1440_edidDP_asFix.bin` | `1,857` B | `1,050,072` B | `04e637c9d658fb42fd22047dc3f9604729e16c51b23e90e3fd0488586fade605` |
| **`v5.0` Fallback (`V5Safe`)** | `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v5.0_H1_int1080_sharp1440_edidDP_safe.bin` | `1,697` B | `1,049,918` B | `5f739e9cfa0d8f95935a59cab008425db0623f36ebb4a2b7a594cd0869b40dd0` |
| **`v2` (`StageAB` / `RollbackV2`)** | `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageAB_integer.bin` | `974` B | `1,049,001` B | `e5daef6860bccc372ed2f808807931456ddfa2cea28df878439356fbeb361232` |
| **`v2` (`StageA`)** | `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageA.bin` | `260` B | `1,048,842` B | `78a98aa56c95020f67f5b6b4ffaf3f44b284dc934e463221180e87c88d406396` |

### Step 3 — Flash Safely (Administrator PowerShell on Windows)

Run from an **Administrator** Windows PowerShell prompt:

```powershell
# 1. Read-only connectivity & pinned SHA-256 preflight check (zero writes sent)
.\flash_v5_lpc.ps1 -Variant V5AsFix -FirmwareDir ".\out" -CheckOnly

# 2. Flash v5.0 Primary (prompts you to type FLASH; other variants: V5Safe, RollbackV2, Stock)
.\flash_v5_lpc.ps1 -Variant V5AsFix -FirmwareDir ".\out" -Flash
```

*(Pass `-LpcDllPath "path\to\lpcusbsio.dll"` if LG OnScreen Control is installed in a non-default directory.)*

Do **not** disconnect power, DisplayPort/HDMI, or USB until the on-screen firmware update completes and the monitor reboots on its own.

---

## Companion Utilities (`tools/`)

- **Read-Only Thermal/Fan Telemetry Probe:**
  ```powershell
  python tools/log_thermal_hid.py --probe-only
  ```
  Strictly read-only Win32 HID probe (`0xD1` version + `0xDE` fan/temp telemetry; zero write opcodes).
- **`3840×1080 @ 480 Hz` Optical & Frame-Skipping Verifier:** Open [`tools/test_3840x1080_verify.html`](tools/test_3840x1080_verify.html) fullscreen (`F11`) at `100%` DPI scaling to verify 1-pixel vertical luminance/chroma 4:4:4 separation and 480 Hz frame cadence.
- **Anamorphic `3840×1080 @ 480 Hz` Shaders:** ReShade (`.fx`) and Magpie (`.hlsl`) 2:1 vertical downsample shaders in [`tools/anamorphic_480hz/`](tools/anamorphic_480hz/) with setup notes in [`docs/anamorphic_480hz_guide.md`](docs/anamorphic_480hz_guide.md).

---

## Legal, Safety & No-Warranty Disclaimer

- **Independent Research Only:** This project is an independent, non-commercial reverse-engineering and interoperability study. It is not affiliated with, endorsed by, or supported by LG Electronics, MediaTek/MStar, or NXP Semiconductors.
- **No Proprietary Redistribution:** No copyrighted firmware images, binaries, or vendor libraries are included in this repository.
- **Use Entirely at Your Own Risk:** Flashing modified monitor firmware carries an **inherent risk of permanently bricking your hardware** (the MT9810 bootloader has no automatic crash-rollback watchdog) and will likely void your manufacturer warranty. Disabling OLED luminance limiters (`CPC`, `CBC`, `LEA`, `ACL`, `ACL2`, `TPC`) increases thermal load and accelerates panel aging/burn-in if misused — always keep automatic standby Pixel/Image Cleaning enabled (`v5.0` leaves OLED cleaning state 100% stock).
- **No Warranty:** Provided strictly **"AS IS"** under the [MIT License](LICENSE), without warranty of any kind. The author assumes zero liability for damaged displays, panel burn-in, or data loss.

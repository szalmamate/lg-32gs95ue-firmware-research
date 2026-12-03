# LG UltraGear 32GS95UE — Firmware Reverse-Engineering & Custom Patch Toolchain (v2)

Clean-room static reverse-engineering, BA2 binary patching, hardware scaler analysis, and USB-I2C/DDC keepalive flashing research for the **LG UltraGear 32GS95UE** (`GSM780F`, Dual-Mode 4K 240 Hz / 1080p 480 Hz WOLED monitor).

> **No proprietary files included:** This repository contains **only** original research documentation, our custom two-pass BA2 assembler/patcher, and the flashing utility. No LG firmware binaries (`.bin`), DLLs (`.dll`), executables (`.exe`), or archives (`.zip`) are redistributed here. Users must supply their own untouched stock `V3.9.0` firmware image and local LG OnScreen Control installation.

---

## Live Result: True 2×2 Nearest-Neighbor Integer Scaling at 1080p @ 480 Hz

In stock firmware, fullscreen 1080p @ 480 Hz Dual Mode exhibits noticeable horizontal softness because the MediaTek/MStar `MT9810` scaler runs its horizontal upscaler (`1920 -> 3840`) in 2-tap bilinear mode (`0x03`) while the OLED T-CON line-doubles the vertical axis (`1080 -> 2160`) in silicon. Stage B reprograms both `SC_BK23` and `SC_BK81` horizontal polyphase SRAM banks with bit-exact nearest-neighbor impulses and switches filter mode to `0xC4` strictly when `1920 -> 3840` HSP scaling is active:

![1080p @ 480 Hz 2x2 Nearest-Neighbor Integer Scaling Macro](docs/images/v2_integer_1080p480.jpg)

---

## Hardware Architecture Overview

Static analysis of the stock `V3.9.0` (`0x3DED6053`) image and host utilities mapped the monitor's three-chip control topology:

| Subsystem | Silicon / Identifier | Role |
|---|---|---|
| **Main Scaler SoC** | MediaTek / MStar `MT9810` (32-bit Beyond Architecture `BA2` ISA) | DisplayPort/HDMI RX, Dual-Pipe scaling (`SC_BK23` + `SC_BK81`), OSD, Picture Mode / PPW engine, I2C master to T-CON & NXP MCU. Bootloader + uncompressed `UNCOMP` segment (`0x00031080`–`0x001499DF`) + raw-deflate compressed AP (`0x001499E0`–`0x0024FDBD`, `2,406,064` B unpacked at RAM `0x00318960`). |
| **USB Bridge & Fan/LED MCU** | NXP LPC (`VID_043E&PID_9A8A` HID/I2C/VCOM; `PID_9C29` USB MSC during updates) | USB-to-I2C bridge (`lpcusbsio.dll`, `400 kHz`), Hexagon lighting, fan PWM & 20 s stall watchdog, and 16 MB SPI flash staging drive for MT9810 updates. |
| **Panel Controller** | LG Display WOLED T-CON (`LW315AQK-ESG1`) | Receives `3840×2160 @ 240 Hz` or `3840×1080 @ 480 Hz` (vertical 2× row-paired in silicon); hosts OLED luminance/protection registers (`CPC`, `CBC`, `LEA`, `ACL`, `ACL2`, `Frame delay`). |

---

## What Custom Firmware v2 Implements

`build_patched_fw_v2.py` compiles and verifies **two** deterministic output images from stock `V3.9.0`:

- **`32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageA.bin`** — **Stage A only** (zero scaler modifications; clean fallback image).
- **`32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageAB_integer.bin`** — **Stage A + Stage B** (adds 1080p @ 480 Hz 2×2 integer scaling).

### Stage A — Core OLED Controls, 0-Frame Lag, Calibration 2 PPW & OSD QoL

1. **Persistent OLED T-CON Controls Across All Modes (Fixing State 36 Boot Race):**
   - Stock OLED post-init (`0x438098`, State `36`) is skipped on cold boot/wake whenever DisplayPort/HDMI link training finishes after T-CON wake (`signal_state != 2` at `0x4371A5`).
   - v2 hooks **both** boot OLED init (`0x438098`) **and** the unified SDR+HDR `PictureMode_Apply` funnel (`0x425316`), calling a shared cave (`v2_oled_apply` @ `0x563588`) via `OLED_WriteByName` (`0x420FCE`) to apply:
     - `CPC enable = 0x00` (OFF)
     - `CBC enable = 0x00` (OFF)
     - `LEA refresh enable = 0x01` (**active-low OFF** — verified at `0x43C8B0`)
     - `Pattern` (`ACL enable`) `= 0x00` (OFF)
     - `Frame delay & ACL2 = 0x04` (`0-frame` low latency + `ACL2 Disable`)
     - `ACL Over = 0x00` (`Half Black`)
   - Disables flash-backed background dimmers in `UNCOMP`: `TPC = OFF` (`flash 0x00079790`: `01 -> 00`) and `ACL OTP = OFF` (`flash 0x00079008`: `01 -> 00`).
   - Forces `HDR enable = ON` (`0x421728`) and `HDR Gray Weight = ON` for both SDR and HDR (`0x4216E0`).
2. **Guaranteed 1-Full-Frame Input Lag Reduction (`-4.17 ms` @ 240 Hz / `-2.08 ms` @ 480 Hz):**
   - Stock firmware forces non-gaming picture modes (including `Calibration 1` and `Calibration 2`) into `Set_ACL2_Over(0)`, which clears bit 6 of T-CON reg `0x007F` (`1-frame` delay).
   - Patching `0x42188B`–`0x42188F` (`20 60 0C 98 E4`) plus `v2_oled_apply` locks `0-frame` delay + `ACL2 Disable` (`0x04`) across every mode, matching `Gamer 1` latency in `Calibration 2`.
   - *Why Dual Mode Adaptive-Sync unlock was intentionally skipped:* Static audit of `0x3C342C` / `0x37472B` + live Service Menu readout confirmed 1080p480 Dual Mode already runs in zero-frame-buffer **`FBL_FLOCK`**. Disabling VRR in the GPU driver yields fixed 480 Hz over the exact same zero-frame-buffer path (`0.0 ms` potential gain vs. risk of breaking Dual Mode 480 Hz EDID/DPCD negotiation).
3. **SDR & HDR `Calibration 2` `PPW Color Strength = 100` (Fixing BA2 Signed-Immediate Bug):**
   - BA2 `bg.beqi` (`op=0x34`) sign-extends its 5-bit immediate (`-16..+15`), so comparing directly against Mode `19` (`Calibration 2`) encodes `-13` and never matches.
   - v2 routes `0x4116C8` (SDR) and `0x40FD3A` (HDR) through clean unsigned `bn.ori r7, r0, 19` + `bg.beq` caves so Mode `8` and Mode `19` (`Calibration 2`) — plus HDR `Gamer 2` (`0x40FD24`) — select **`PPW Mode 8`** with `Color Strength = 100` (`0x424044`), leaving `Calibration 1` and `Gamer 1` stock.
4. **HDR OSD `Calibration 1 & 2` Unlock & Safe Cleaning-Toast Suppression:**
   - Un-grays `Calibration 1` and `Calibration 2` in HDR OSD (`0x45913E`, `0x459177`, `0x459184`).
   - Hooks OSD toast launchers `0x485C17` and `0x485D9E` (`v2_filter_cleaning_toast`) to clear and suppress **only** completed-cleaning popups (`4` = Image Cleaning completed, `8` = Pixel Cleaning completed), leaving actual standby panel cleaning, EEPROM counters (`0x4124F4`), wake checks (`0x437A80`), and warning popups completely intact.
   - **Boot Fan Duty:** Left untouched at stock **`40%`** (`0x28` at `flash 0x0007DE44`, explicitly asserted by the builder).

### Stage B — 1080p @ 480 Hz Dual Mode True 2×2 Nearest-Neighbor Integer Scaling

- **Hybrid Scaling Proof (`UNCOMP:0x2443AC`):** In Dual Mode, the MT9810 outputs `3840 × 1080 @ 480 Hz` (`VSP` is 1:1 bypass; T-CON physically drives 2 rows per line = exact 2× vertical nearest-neighbor). All blur comes from MT9810 horizontal `1920 -> 3840` scaling (`HSP`).
- **Cracked Hardware SRAM Formats:**
  - `SC_BK23` 4-tap `Y_SRAM2` / `C_SRAM2` (5 B/phase): **40-bit LE sign-magnitude `(9, 11, 11, 9)`**, unity = `256` -> `[0, 256, 0, 0]` = `00 00 02 00 00` (`reg 0x86=0x0000`, `0x88=0x0002`, `0x8A=0x00`).
  - `SC_BK81` 10-tap `Y_SRAM_2` (13 B/phase, 129 phases): **100-bit LE two's complement `(9, 9, 9, 10, 13, 13, 10, 9, 9, 9)`**, unity = `1024` -> `ph 0..127`: Tap 4 = `1024` (`0x8180008A = 0x8000`); `ph 128`: Tap 5 = `1024` (`0x81800092 = 0x1000`).
  - `SC_BK81` 4-tap `C_SRAM_2` (5 B/phase, 65 phases): sign-magnitude `(9, 11, 11, 9)` -> `ph 0..63`: `0x81800088 = 0x0002`; `ph 64`: `0x81800088 = 0x1000`.
- **3,840-Pixel DDA Verification & Clean Conditional Hook:**
  - Simulated all `3,840` pixels under stock `H_Factor = 0x07FF78` across both Dual-Pipe halves (`0 / 3,840` mismatches, zero subpixel shift, exact center seam).
  - Hooks `0x3DB992` (`win=0, HSP`) and `0x3DBA20` (`win=1, HSP`) inside the Dual-Pipe loop (`0x3DB8C9`, which executes *after* `MDrv_PQ_LoadSettings`), strictly gated on **`u16In == 1920 && u16Out == 3840`**.
  - Programs both `SC_BK23` `Y_SRAM2` ping-pong banks (`0x080..0x0FF` & `0x180..0x1FF`), `C_SRAM2`, and `SC_BK81` `Y_SRAM_2`/`C_SRAM_2`, then switches `SC_BK23_16/56` and `SC_BK81_16` from stock bilinear `0x03` to **`0xC4`** (plus `SC_BK81_27` bit 5 = `0x20` and `SC_BK82_38` ringing bits `[3:2] = 0`). 4K @ 240 Hz and non-integer resolutions never trigger the gate and stay 100% stock.

See [docs/v2_feasibility_audit.md](docs/v2_feasibility_audit.md) for the complete static reverse-engineering audit, register tables, and workstream breakdowns.

---

## The 19-Second Keepalive Flasher (`flash_v2_lpc.ps1`)

The monitor updates its MT9810 SPI flash via an internal USB Mass Storage staging drive (`VID_043E&PID_9C29`) exposed by the NXP LPC controller when commanded over I2C (`VCP 0xF2 = 7`, then `5`). However, **the monitor enforces a ~19-second inactivity watchdog** that forcibly unmounts the MSC drive mid-copy unless the host actively maintains the update session.

Reverse-engineering LG OnScreen Control revealed the exact keepalive mechanism replicated in `flash_v2_lpc.ps1`:

1. **Auto-relaunch in 32-bit x86 PowerShell (`SysWOW64`):** Required because LG's `lpcusbsio.dll` is 32-bit.
2. **Pre-flight Integrity & Live Probe:** Verifies the target `.bin` size (`11,144,468` B) and SHA-256 hash, opens a DisplayPort/HDMI DDC/CI handle (`dxva2.dll`), opens the NXP I2C bridge (`VID_043E&PID_9A8A`, `400 kHz`), and validates live MT9810 firmware version (`VCP 0xC9`).
3. **2-Second Background DDC/CI Keepalive Thread:** Starts polling `GetVCPFeatureAndVCPFeatureReply(0xF2)` every `2,000 ms` *before* switching to MSC mode, keeping `PID_9C29` mounted indefinitely across the full ~10.6 MB SPI write.
4. **Verified WriteThrough Staging & Handoff:**
   - Sends `VCP 0xF2 = 7` -> `5`, waits for `VID_043E&PID_9C29` (`<= 64 MB`), cleans/quick-formats FAT if needed, and streams the `.bin` in 64 KB `FileOptions.WriteThrough` chunks to `<Drive>:\LG_MNT\`.
   - Locks and dismounts the volume (`FSCTL_LOCK_VOLUME` / `FSCTL_DISMOUNT_VOLUME`) to flush all sectors, then performs a **fresh read-back SHA-256 and MD5 verification directly from the NXP SPI flash** — aborting *before* flashing if a single bit differs.
   - Stops the keepalive thread and sends `VCP 0xF2 = 6` to hand the verified image to the MT9810 updater.

---

## Repository Structure

```text
lg-32gs95ue-firmware-research/
├── README.md
├── LICENSE
├── .gitignore
├── build_patched_fw_v2.py          # Two-pass BA2 assembler, patcher, disassembler & CRC verifier
├── flash_v2_lpc.ps1                # Keepalive USB-I2C / DDC/CI verified firmware flasher (Windows)
└── docs/
    ├── v2_feasibility_audit.md     # Static reverse-engineering report & register/timing tables
    └── images/
        └── v2_integer_1080p480.jpg # Macro verification photo (user-supplied)
```

---

## Usage Instructions

### Prerequisites

1. **Python 3.10+** (standard library only — no `pip` dependencies).
2. **`libdeflate-gzip`** on your `PATH` (or passed explicitly via `--libdeflate <path>`). Required to re-compress the 2.4 MB BA2 AP image with `-12` within the `1,074,141`-byte flash slot (~25 KB headroom).
3. **Untouched stock firmware image** (`32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin`, `11,144,468` bytes, AP CRC-32 `0xDCA8A7AA`, Full CRC-32 `0x5DAF3EBD`), obtained from your own LG OnScreen Control update package.
4. **Windows + LG OnScreen Control installed** (for `lpcusbsio.dll` when flashing; the monitor's USB upstream cable **and** DisplayPort/HDMI cable must both be connected).

### Step 1 — Build & Self-Verify Both Firmware Images (Offline)

```powershell
python build_patched_fw_v2.py `
  --stock-bin "path\to\32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin" `
  --out-dir ".\out"
```

*(If `libdeflate-gzip` is not on your `PATH`, add `--libdeflate "path\to\libdeflate-gzip.exe"`.)*

The builder automatically verifies:
- Stock checksums, unpacked AP SHA-256, all 6 OLED T-CON register name strings, and untouched `40%` boot fan duty (`0x28` @ `0x0007DE44`).
- Independent round-trip BA2 disassembly of every direct patch, hook, and cave byte (strict signed-5-bit range guards, branch alignment, stack balance, zero overlap, intact `DD CC BB AA` sentinel).
- Bootloader raw-deflate inflate simulation (`zlib.decompressobj(-15)` bit-for-bit match + `Z_STREAM_END`), AP LE CRC-32 (`0x00011014`), Full MStar BE CRC-32 zero-residue (`0x00AA0D10`), and BinInfo `25/25` CRC-16.

#### Expected Reproducible Output Checksums

| Image | Cave Size | AP LE CRC-32 | Full BE CRC-32 (Residue `0x0`) | SHA-256 |
|---|---:|---|---|---|
| `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageA.bin` | `260` B | `0xF393EB2F` | `0xBE135214` | `78a98aa56c95020f67f5b6b4ffaf3f44b284dc934e463221180e87c88d406396` |
| `32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageAB_integer.bin` | `974` B | `0x565ADFCC` | `0x0404F9A2` | `e5daef6860bccc372ed2f808807931456ddfa2cea28df878439356fbeb361232` |

### Step 2 — Flash Safely (Administrator PowerShell on Windows)

Run from an **Administrator** Windows PowerShell prompt (the script automatically stops the OnScreen Control service and relaunches in 32-bit PowerShell):

```powershell
# 1. Read-only connectivity & hash check (zero writes sent)
.\flash_v2_lpc.ps1 -Variant StageAB -FirmwareDir ".\out" -CheckOnly

# 2. Optional zero-write 30-second MSC mount & keepalive stability test
.\flash_v2_lpc.ps1 -Variant StageAB -FirmwareDir ".\out" -TestKeepAlive

# 3. Flash Stage A + Stage B (or use -Variant StageA for the zero-scaler-change fallback)
.\flash_v2_lpc.ps1 -Variant StageAB -FirmwareDir ".\out" -Flash
```

*(Pass `-LpcDllPath "path\to\lpcusbsio.dll"` if LG OnScreen Control is installed in a non-default location.)*

Do **not** disconnect power, DisplayPort/HDMI, or USB until the on-screen firmware update completes and the monitor reboots on its own.

---

## Legal, Safety & No-Warranty Disclaimer

- **Independent Research Only:** This project is an independent, non-commercial reverse-engineering and interoperability study. It is not affiliated with, endorsed by, or supported by LG Electronics, MediaTek/MStar, or NXP Semiconductors.
- **No Proprietary Redistribution:** No copyrighted firmware images, binaries, or vendor libraries are included in this repository.
- **Use Entirely at Your Own Risk:** Flashing modified monitor firmware carries an **inherent risk of permanently bricking your hardware** (the MT9810 bootloader has no automatic crash-rollback watchdog) and will likely void your manufacturer warranty. Disabling OLED luminance limiters (`CPC`, `CBC`, `LEA`, `ACL`, `ACL2`, `TPC`) increases thermal load and accelerates panel aging/burn-in if misused — always keep automatic standby Pixel/Image Cleaning enabled.
- **No Warranty:** Provided strictly **"AS IS"** under the [MIT License](LICENSE), without warranty of any kind. The author assumes zero liability for damaged displays, panel burn-in, or data loss.

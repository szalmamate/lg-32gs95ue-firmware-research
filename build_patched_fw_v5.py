#!/usr/bin/env python3
"""
Clean Modular Offline Builder & Exhaustive Verifier for LG 32GS95UE MT9810 V3.9.0 (v5.0)

Built following 3 parallel Codex Astra 6.3 Max research missions (~785K tokens)
plus exhaustive independent static verification.
Default mode is strictly --dry-run (pure in-memory verification; ZERO files written).
Pass --write to emit verified .bin output(s) into --out-dir.

What's New in v5.0 (built on live-verified v4.4 Option H1 baseline):
  1. Upgraded Stateless Stage B (1080p480 2x2 Integer + 1440p480 Crisp C2 Smootherstep):
       * Keeps 1920x1080 -> 3840x1080 Dual Mode (1080p480) 100% bit-identical to
         live-verified v4.4 2x2 Nearest-Neighbor integer scaling (all 514 SRAM writes).
       * Adds 2560x1440 -> 3840x1080 Dual Mode (1440p480) crisp horizontal polyphase
         filter using C2 Smootherstep (6u^5 - 15u^4 + 10u^3, 129-byte ROM LUT):
           - +31% Nyquist contrast (75.4% vs 57.6% stock Bilinear, higher than 4-tap
             Catmull-Rom's 69.7%), higher 1-px text stem brightness (240.1 vs 212.5),
             and 36% more uniform text stroke widths across the screen.
           - 100% strictly non-negative (0..256 on BK23 / 0..1024 on BK81): ZERO
             overshoot/ringing halos, ZERO unproven C_SRAM negative-sign silicon risk,
             and bit-identical Y & C transfer functions (0.0/255 color fringing on
             RGB 4:4:4 PC text & crosshairs).
           - Leaves stock anti-aliased vertical downscale (VSD 1440 -> 1080) untouched.
       * Retains EVERY v4.4 safety invariant: 100% stateless (ZERO mutable DRAM writes),
         win==0 ONLY (0x3DB992), sibling BK23_56 bit 7 == 0 guard, pre-phase 0x03/0x03
         disable before all 514 SRAM writes, 0x0103/0x0003 write-enable normalization,
         4096-poll timeout abort to safe 0x03/0x03, deferred atomic commit, and 4x112 B
         stock PQ SRAM cache invalidation.
  2. Complete Live Dual Mode Adaptive-Sync Fix (--unlock-dualmode-as):
       * Fixes BOTH live bugs discovered when testing v4.x asUnlock:
           - Bug A (required monitor restart): Hooks 0x4331CA (inside 0x43310E). When
             toggled live from OSD (caller W[r1+0x24] == 0x433861) on DisplayPort
             (W[r1+0x04] == 1) with active Dual Mode EDID 0x17 (0x418B7F -> r3==1,
             r4&0xFF==0x17) and unchanged EDID key (r3==0), executes the stock mute
             prep (0x4708A2/0x40BF73/0x421DBC) and calls 0x42E8DF(port, 1000, 0) —
             pulsing DP HPD live WITHOUT overwriting EDID 0x17 so NVCP updates immediately!
           - Bug B (OSD menu still displayed Adaptive-Sync: ON): Hooks BOTH forced-ON
             OSD display sites (0x462760 -> 0x462695 and 0x44E9FC -> 0x44E9BC) on DP
             in Dual Mode so the normal monitor OSD menu accurately shows Off / Basic /
             Extended from the user's saved setting (0x4337C0).
       * Also keeps 0x457D7D (un-gray Adaptive-Sync in Dual Mode OSD) and 0x433415
         (persist Adaptive-Sync OFF across Dual Mode entry).
       * Keeping Adaptive-Sync OFF in Dual Mode guarantees strict FB_FLOCK (Mode 9)
         with fixed FPLL (0x00), avoiding FB_VTT_VAR (Mode 11) and VRR FPLL tracking.
  3. 100% Preserved v4.4 Option H1 Baseline:
       * Stage A OLED fixes (TPC/ACL/CPC/CBC/LEA/ACL2 off, 0-frame T-CON across all
         modes, HDR enable=ON, HDR Gray Weight=ON, Cal 2 SDR+HDR & Gamer 2 HDR PPW=8
         CS=100, un-grayed HDR Cal 1/2 OSD, isolated DAS OSD readout fix 0x46F59C).
       * Scoped 2560x1440@480 OOR fix (0x470253) & DP-only Dual Mode EDID (0x000747F4
         with 2560x1440@480 VT=1584 + 3840x1080@480 VT=1187).
       * 100% STOCK 600-nit 10-bit HDR10 LUTs, Cleaning Toast, Sharpness, Black
         Stabilizer, 40% boot fan duty, and HDMI 2.1 Dual Mode EDID.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import pathlib
import shutil
import struct
import subprocess
import zlib
from typing import Callable

DEFAULT_STOCK_NAME = "32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin"

STOCK_FW_SHA256 = "fbccdeab0ee59f8c49776165c2c2a3cae756ff826afcf629b429e5614c0d8dc0"
STOCK_AP_SHA256 = "eb442b3180cb1b3ed128e4c3581ee140896420aa9c2911b85f58e0627fbc2620"

# Firmware layout constants
STOCK_FW_SIZE = 11_144_468
UNCOMP_FLASH_TO_VA = 0x001CEF80
AP_RAM_BASE = 0x00318960
AP_SEG_START = 0x00031080
AP_SEG_END = 0x0024FDC3
AP_COMP_START = 0x001499E0
AP_COMP_END = 0x0024FDBD
AP_COMP_LEN = AP_COMP_END - AP_COMP_START  # 1,074,141 bytes
AP_UNPACKED_LEN = 0x0024B6B0               # 2,406,064 bytes
FULL_CRC_OFF = 0x00AA0D10
AP_CRC_OFF = 0x00011014
BOOT_FAN_DUTY_FLASH_OFF = 0x0007DE44

# Dual Mode EDID flash offsets
DP_DUAL_EDID_OFF = 0x000747F4
DP_DUAL_EDID_BLKS = 3
HDMI_DUAL_EDID_OFF = 0x00073DBC
HDMI_DUAL_EDID_BLKS = 4

# Stock HDR10 TMO tables (verified 100% UNTOUCHED in Option H1)
HDR_UNCOMP_FLASH = 0x0023F224 - UNCOMP_FLASH_TO_VA
HDR_UNCOMP_LEN = 5 * 52
HDR_AP_TABLE_VA = 0x0054AA6C
HDR_AP_TABLE_LEN = 12 * 0x68

# Free cave region inside unpacked AP (2,688 pure-zero bytes before sentinel)
# NOTE: 0x31A000..0x563FFF is MIU hardware write-protected: READ-ONLY code + ROM LUT ONLY!
CAVE_VA_START = 0x00563588
CAVE_CODE_LIMIT = 0x00563F00
CAVE_SENTINEL_VA = 0x00564008
CAVE_SENTINEL_BYTES = bytes.fromhex("DD CC BB AA")

# Stock PQ scaling SRAM index caches (ALL FOUR 14 x 8 = 112-byte contiguous regions, init to 0xFF)
PQ_SRAM_CACHE_VAS = (
    0x0056A3B8,  # win0_main: 0x56A3B8..0x56A427 (112 B)
    0x0056ABE0,  # win0_ex:   0x56ABE0..0x56AC4F (112 B)
    0x0056B404,  # win1_main: 0x56B404..0x56B473 (112 B)
    0x0056BC2C,  # win1_ex:   0x56BC2C..0x56BC9B (112 B)
)
PQ_SRAM_CACHE_LEN = 112

# Known stock firmware routine VAs
VA_OLED_READ_BY_NAME = 0x0042088E
VA_OLED_WRITE_BY_NAME = 0x00420FCE
VA_OLED_INIT = 0x004218DD
VA_HDR_GRAY_WEIGHT = 0x004216D6
VA_GET_PANEL_MAX_HEIGHT = 0x00422DB6
VA_GET_DUAL_MODE_STATE = 0x004325C3
VA_PQ_LOAD_SCALING_TABLE = 0x003DA814
VA_HAL_SC_WRITE2BYTEMASK = 0x003C4976
VA_HAL_SC_WRITEBYTEMASK = 0x003C47E3
VA_HAL_SC_READ2BYTE = 0x003C3E2C
VA_HAL_SC_READBYTE = 0x003C3D73

# Adaptive-Sync live HPD & OSD readout helpers (verified in Q2)
VA_GET_ACTIVE_EDID_INFO = 0x00418B7F
VA_OSD_MUTE_PREP = 0x004708A2
VA_GET_DISP_STATE = 0x0040BF73
VA_PRE_HPD_HOOK = 0x00421DBC
VA_HPD_RECONNECT = 0x0042E8DF
VA_IS_DUALMODE_CAPABLE = 0x0040CCFF
VA_IS_AS_EXTENDED_CAP = 0x0040C2AF

OLED_STRINGS = {
    "CPC":  (0x0055F84A, b"CPC enable\x00"),
    "CBC":  (0x0055FAF3, b"CBC enable\x00"),
    "LEA":  (0x0055F90A, b"LEA refresh enable\x00"),
    "ACL":  (0x0055F8F8, b"Pattern\x00"),
    "ACL2": (0x0055FA94, b"Frame delay & ACL2\x00"),
    "OVER": (0x0055FAFE, b"ACL Over\x00"),
}


def check(cond: bool, msg: str) -> None:
    """Unconditional runtime verification guard (cannot be disabled by `python -O`)."""
    if not cond:
        raise RuntimeError(f"Integrity verification failed: {msg}")


# ==============================================================================
# C2 Smootherstep Horizontal Scaling LUT (129 bytes: p = 0..128, u = p/256)
#   w(u) = 6u^5 - 15u^4 + 10u^3, rounded to 0..128, a = 256 - w, sum = 256
#   Strictly non-negative, C2 smooth, 0.00 overshoot, 0.00 RGB color fringing!
# ==============================================================================

def build_smootherstep_lut() -> bytes:
    out = bytearray(129)
    for p in range(129):
        u = p / 256.0
        w_f = u * u * u * (u * (6.0 * u - 15.0) + 10.0)
        w = round(256.0 * w_f)
        check(0 <= w <= 128, f"Smootherstep weight out of range at p={p}: {w}")
        out[p] = w
    check(out[0] == 0, f"Expected W[0]==0, got {out[0]}")
    check(out[85] == 53, f"Expected W[85]==53, got {out[85]}")
    check(out[128] == 128, f"Expected W[128]==128, got {out[128]}")
    for i in range(128):
        check(out[i] <= out[i + 1], f"Smootherstep LUT not monotonic at {i}")
    return bytes(out)


SMOOTHERSTEP_LUT = build_smootherstep_lut()


# ==============================================================================
# Checksums & Pure In-Memory Compression
# ==============================================================================

def _make_crc32_mstar_table() -> list[int]:
    tbl = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = (((c << 1) ^ 0x04C11DB7) & 0xFFFFFFFF) if (c & 0x80000000) else ((c << 1) & 0xFFFFFFFF)
        tbl.append(c)
    return tbl


_CRC32_TBL = _make_crc32_mstar_table()


def mstar_crc32(data: bytes | bytearray) -> int:
    c = 0
    tbl = _CRC32_TBL
    for b in data:
        c = ((c << 8) & 0xFFFFFFFF) ^ tbl[((c >> 24) ^ b) & 0xFF]
    return c


def _make_crc16_buypass_table() -> list[int]:
    tbl = []
    for i in range(256):
        c = i << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x8005) if (c & 0x8000) else (c << 1)
        tbl.append(c & 0xFFFF)
    return tbl


_CRC16_TBL = _make_crc16_buypass_table()


def crc16_buypass(data: bytes | bytearray) -> int:
    c = 0
    tbl = _CRC16_TBL
    for b in data:
        c = ((c << 8) & 0xFFFF) ^ tbl[((c >> 8) ^ b) & 0xFF]
    return c


def strip_gzip_to_raw_deflate(gz: bytes) -> bytes:
    if len(gz) < 18 or gz[:3] != b"\x1f\x8b\x08":
        raise ValueError("Invalid RFC 1952 gzip header from libdeflate")
    flg = gz[3]
    pos = 10
    if flg & 0x04:
        xlen = struct.unpack_from("<H", gz, pos)[0]
        pos += 2 + xlen
    if flg & 0x08:
        pos = gz.index(b"\x00", pos) + 1
    if flg & 0x10:
        pos = gz.index(b"\x00", pos) + 1
    if flg & 0x02:
        pos += 2
    return gz[pos:-8]


def resolve_libdeflate(override: pathlib.Path | None) -> pathlib.Path:
    if override is not None:
        if not override.is_file():
            raise FileNotFoundError(f"Specified --libdeflate executable not found: {override}")
        return override
    found = shutil.which("libdeflate-gzip") or shutil.which("libdeflate-gzip.exe")
    if found:
        return pathlib.Path(found)
    raise FileNotFoundError(
        "Could not locate 'libdeflate-gzip' on PATH. "
        "Install libdeflate (e.g. conda/winget/apt/brew) or pass --libdeflate <path>."
    )


def compress_raw_deflate_libdeflate(payload: bytes, libdeflate_exe: pathlib.Path) -> bytes:
    """Pure in-memory compression via stdin/stdout pipes (writes ZERO temporary files)."""
    proc = subprocess.run(
        [str(libdeflate_exe), "-12", "-c"],
        input=payload,
        capture_output=True,
        check=True,
    )
    return strip_gzip_to_raw_deflate(proc.stdout)


def verify_bininfo_crc16(img: bytes | bytearray) -> int:
    check(img[0x00033080:0x00033083] == b"TEL", "Missing BinInfo 'TEL' header")
    pos = 0x0003308E
    count = 0
    while pos + 11 <= len(img):
        bid, off, sz, _ = struct.unpack_from(">HIIB", img, pos)
        if bid == 0xF000 or (bid == 0 and off == 0):
            break
        exp = struct.unpack_from(">H", img, off + sz - 2)[0]
        got = crc16_buypass(img[off : off + sz - 2])
        check(got == exp, f"BinInfo 0x{bid:04X} CRC-16 mismatch: got 0x{got:04X}, exp 0x{exp:04X}")
        count += 1
        pos += 11
    check(count == 25, f"Expected 25 BinInfo entries, got {count}")
    return count


# ==============================================================================
# DisplayID v1.2 Type I Multi-Timing Encoder & Verifier (DP Dual Mode EDID)
# ==============================================================================

def encode_displayid_type1(
    pclk_10khz: int, flags: int, h_active: int, h_blank: int, h_fp: int, h_sw: int,
    h_pol_pos: bool, v_active: int, v_blank: int, v_fp: int, v_sw: int, v_pol_pos: bool,
) -> bytes:
    check(1 <= pclk_10khz <= 0x1000000, "pclk_10khz out of 24-bit DisplayID range")
    check(h_fp + h_sw < h_blank and v_fp + v_sw < v_blank, "Porch/sync exceeds blanking")
    min_clean_hb = 148 if h_active > 3000 else 140
    check(h_blank >= min_clean_hb, f"HBlank={h_blank} violates MT9810 DSC splitter clean floor >= {min_clean_hb}")
    p_raw = pclk_10khz - 1
    hfp_raw = (h_fp - 1) | (0x8000 if h_pol_pos else 0)
    vfp_raw = (v_fp - 1) | (0x8000 if v_pol_pos else 0)
    return struct.pack(
        "<BBBBHHHHHHHH",
        p_raw & 0xFF, (p_raw >> 8) & 0xFF, (p_raw >> 16) & 0xFF, flags & 0xFF,
        h_active - 1, h_blank - 1, hfp_raw, h_sw - 1,
        v_active - 1, v_blank - 1, vfp_raw, v_sw - 1,
    )


def decode_displayid_type1(raw: bytes) -> dict:
    check(len(raw) == 20, "DisplayID Type I descriptor must be 20 bytes")
    pclk_10khz = (raw[0] | (raw[1] << 8) | (raw[2] << 16)) + 1
    flags = raw[3]
    ha, hb, hfp_w, hsw, va, vb, vfp_w, vsw = struct.unpack_from("<8H", raw, 4)
    ha += 1; hb += 1; h_fp = (hfp_w & 0x7FFF) + 1; h_sw = hsw + 1
    va += 1; vb += 1; v_fp = (vfp_w & 0x7FFF) + 1; v_sw = vsw + 1
    ht, vt = ha + hb, va + vb
    fh_khz = (pclk_10khz * 10.0) / ht
    fv_hz = (pclk_10khz * 10000.0) / (ht * vt)
    t_active_us = (va / fh_khz) * 1000.0
    return {
        "pclk_mhz": pclk_10khz / 100.0, "flags": flags, "preferred": bool(flags & 0x80),
        "h_active": ha, "h_blank": hb, "h_total": ht, "h_fp": h_fp, "h_sw": h_sw, "h_bp": hb - h_fp - h_sw,
        "v_active": va, "v_blank": vb, "v_total": vt, "v_fp": v_fp, "v_sw": v_sw, "v_bp": vb - v_fp - v_sw,
        "f_h_khz": fh_khz, "f_v_hz": fv_hz, "t_active_us": t_active_us,
    }


def patch_dp_dual_mode_edid(fw: bytearray, stock: bytes, timings: list[tuple[str, bytes, dict]]) -> None:
    check(1 <= len(timings) <= 2, f"Expected 1..2 extra timings for 50B slack, got {len(timings)}")
    edid_len = DP_DUAL_EDID_BLKS * 128
    orig = stock[DP_DUAL_EDID_OFF : DP_DUAL_EDID_OFF + edid_len]
    edid = bytearray(fw[DP_DUAL_EDID_OFF : DP_DUAL_EDID_OFF + edid_len])
    check(bytes(edid) == orig, "DP Dual Mode EDID not stock before patch")
    check(edid[0:8] == bytes.fromhex("00 FF FF FF FF FF FF 00"), "Bad EDID header")
    check(edid[0x7E] == DP_DUAL_EDID_BLKS - 1, f"Unexpected EDID extension count {edid[0x7E]}")
    for b in range(DP_DUAL_EDID_BLKS):
        check((sum(orig[b * 128 : (b + 1) * 128]) & 0xFF) == 0, f"Stock block {b} bad checksum")

    check(edid[0x48:0x4C] == b"\x00\x00\x00\xfd" and edid[0x51] == 0x8C, "Unexpected 0xFD range block")
    old_fd_vh = bytes(edid[0x4C:0x51])
    edid[0x51] = 0xEB
    edid[0x7F] = (-sum(edid[0:0x7F])) & 0xFF
    check(bytes(edid[0x4C:0x51]) == old_fd_vh, "0xFD V/H range unexpectedly mutated")

    db_off = 2 * 128
    blk = edid[db_off : db_off + 128]
    check((sum(blk[1:0x7F]) & 0xFF) == 0, "Stock DisplayID internal checksum bad")
    check(blk[0] == 0x70 and blk[1] == 0x12 and blk[2] == 0x79, "Unexpected DisplayID v1.2 header")
    check(blk[0x21:0x24] == bytes([0x03, 0x01, 0x28]), "Unexpected Type I block header (exp 2 stock timings)")
    check(all(b == 0 for b in blk[0x4C:0x7E]), "DisplayID slack (0x4C..0x7D) not all zero")
    stock_ti0, stock_ti1 = bytes(blk[0x24:0x38]), bytes(blk[0x38:0x4C])

    new_type1_len = 0x28 + 20 * len(timings)
    check(0x24 + new_type1_len <= 0x7E, "Type I descriptors overflow DisplayID internal checksum slot")
    blk[0x23] = new_type1_len
    for idx, (_, t_bytes, _) in enumerate(timings):
        slot_off = 0x4C + idx * 20
        blk[slot_off : slot_off + 20] = t_bytes
    blk[0x7E] = (-sum(blk[1:0x7E])) & 0xFF
    blk[0x7F] = (-sum(blk[0:0x7F])) & 0xFF
    edid[db_off : db_off + 128] = blk
    fw[DP_DUAL_EDID_OFF : DP_DUAL_EDID_OFF + edid_len] = edid

    v_edid = bytes(fw[DP_DUAL_EDID_OFF : DP_DUAL_EDID_OFF + edid_len])
    for b in range(DP_DUAL_EDID_BLKS):
        check((sum(v_edid[b * 128 : (b + 1) * 128]) & 0xFF) == 0, f"Patched EDID block {b} bad checksum")
    check(v_edid[128:256] == orig[128:256], "Block 1 (CTA-861) unexpectedly changed")
    v_blk = v_edid[db_off : db_off + 128]
    check((sum(v_blk[1:0x7F]) & 0xFF) == 0, "Patched DisplayID internal checksum bad")
    check(v_blk[0x24:0x38] == stock_ti0 and v_blk[0x38:0x4C] == stock_ti1, "Stock Type I descriptors altered")
    slack_start = 0x4C + 20 * len(timings)
    check(all(b == 0 for b in v_blk[slack_start:0x7E]), "Remaining DisplayID slack bytes not zero")

    for idx, (label, _, exp) in enumerate(timings):
        slot_off = 0x4C + idx * 20
        dec = decode_displayid_type1(v_blk[slot_off : slot_off + 20])
        check(not dec["preferred"], f"{label}: must NOT set preferred bit")
        check(dec["h_active"] == exp["h_active"] and dec["v_active"] == exp["v_active"], f"{label}: active mismatch")
        check(dec["h_total"] == exp["h_total"] and dec["v_total"] == exp["v_total"], f"{label}: HT/VT mismatch")
        check(abs(dec["pclk_mhz"] - exp["pclk_mhz"]) < 0.015, f"{label}: PCLK mismatch")
        check(abs(dec["f_v_hz"] - 480.0) < 0.02, f"{label}: Fv != 480.0 Hz")
        check(dec["t_active_us"] <= 1897.0, f"{label}: T_active={dec['t_active_us']:.3f}us exceeds 1897.0us ceiling")
        print(
            f"  [EDID-DP] +{slot_off:02X} {label}: {dec['h_active']}x{dec['v_active']}@{dec['f_v_hz']:.2f}Hz "
            f"(HT={dec['h_total']} HB={dec['h_blank']}, VT={dec['v_total']} VB={dec['v_blank']}, "
            f"PCLK={dec['pclk_mhz']:.2f}MHz, T_act={dec['t_active_us']:.2f}us <= 1897us, pref=False)"
        )


# ==============================================================================
# Bit-Exact BA2 Two-Pass Assembler (Every Opcode Verified Against Stock Compiler)
# ==============================================================================

def _chk_reg(r: int) -> int:
    if not (0 <= r <= 31):
        raise ValueError(f"Register out of range: r{r}")
    return r


def _chk_signed(val: int, bits: int, name: str) -> int:
    lo = -(1 << (bits - 1))
    hi = (1 << (bits - 1)) - 1
    if not (lo <= val <= hi):
        raise ValueError(f"{name}={val} out of signed {bits}-bit range [{lo}, {hi}]")
    return val & ((1 << bits) - 1)


def _chk_unsigned(val: int, bits: int, name: str) -> int:
    hi = (1 << bits) - 1
    if not (0 <= val <= hi):
        raise ValueError(f"{name}={val} out of unsigned {bits}-bit range [0, {hi}]")
    return val


def _be16(w: int) -> bytes:
    return struct.pack(">H", w & 0xFFFF)


def _be24(w: int) -> bytes:
    return bytes([(w >> 16) & 0xFF, (w >> 8) & 0xFF, w & 0xFF])


def _be32(w: int) -> bytes:
    return struct.pack(">I", w & 0xFFFFFFFF)


def split_hi_simm16(addr: int) -> tuple[int, int]:
    lo = addr & 0xFFFF
    if lo >= 0x8000:
        hi = ((addr >> 16) + 1) & 0xFFFF
        simm = lo - 0x10000
    else:
        hi = (addr >> 16) & 0xFFFF
        simm = lo
    check(((hi << 16) + simm) & 0xFFFFFFFF == (addr & 0xFFFFFFFF), "split_hi_simm16 mismatch")
    return hi, simm


def enc_bg_jal(pc: int, target: int) -> bytes:
    disp = target - pc
    _chk_signed(disp, 25, "bg.jal disp25")
    return _be32((0x39 << 26) | ((disp << 1) & 0x03FFFFFF) | 0)


def enc_bg_j(pc: int, target: int) -> bytes:
    disp = target - pc
    _chk_signed(disp, 25, "bg.j disp25")
    return _be32((0x39 << 26) | ((disp << 1) & 0x03FFFFFF) | 1)


def enc_bt_j(pc: int, target: int) -> bytes:
    disp = target - pc
    imm = _chk_signed(disp, 10, "bt.j disp10")
    return _be16((0x24 << 10) | imm)


class BA2Asm:
    def __init__(self, base_va: int) -> None:
        self.base_va = base_va
        self.items: list[tuple[int, Callable[[int, dict[str, int]], bytes], str]] = []
        self.labels: dict[str, int] = {}
        self.cur_off = 0

    def label(self, name: str) -> None:
        if name in self.labels:
            raise ValueError(f"Duplicate label: {name}")
        self.labels[name] = self.base_va + self.cur_off

    def _emit(self, size: int, fn: Callable[[int, dict[str, int]], bytes], desc: str) -> None:
        self.items.append((size, fn, desc))
        self.cur_off += size

    def _resolve(self, tgt: int | str, labels: dict[str, int]) -> int:
        return tgt if isinstance(tgt, int) else labels[tgt]

    def raw_bytes(self, data: bytes, desc: str = "rodata") -> None:
        self._emit(len(data), lambda pc, L, d=bytes(data): d, desc)

    def align4(self) -> None:
        rem = (self.base_va + self.cur_off) % 4
        if rem:
            self.raw_bytes(b"\x00" * (4 - rem), "align4")

    # --- 16-bit bt.* ---
    def bt_nop(self) -> None:
        self._emit(2, lambda pc, L: _be16(0x8001), "bt.nop")

    def bt_mov(self, rd: int, ra: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        w = (0x22 << 10) | (rd << 5) | ra
        self._emit(2, lambda pc, L, w=w: _be16(w), f"bt.mov r{rd}, r{ra}")

    def bt_add(self, rd: int, ra: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        w = (0x23 << 10) | (rd << 5) | ra
        self._emit(2, lambda pc, L, w=w: _be16(w), f"bt.add r{rd}, r{ra}")

    def bt_movi(self, rd: int, simm5: int) -> None:
        _chk_reg(rd)
        imm = _chk_signed(simm5, 5, "bt.movi simm5")
        w = (0x26 << 10) | (rd << 5) | imm
        self._emit(2, lambda pc, L, w=w: _be16(w), f"bt.movi r{rd}, {simm5}")

    def bt_addi(self, rd: int, simm5: int) -> None:
        _chk_reg(rd)
        imm = _chk_signed(simm5, 5, "bt.addi simm5")
        w = (0x27 << 10) | (rd << 5) | imm
        self._emit(2, lambda pc, L, w=w: _be16(w), f"bt.addi r{rd}, {simm5}")

    def bt_j(self, target: int | str) -> None:
        def fn(pc: int, L: dict[str, int]) -> bytes:
            disp = _chk_signed(self._resolve(target, L) - pc, 10, "bt.j disp10")
            return _be16((0x24 << 10) | disp)
        self._emit(2, fn, f"bt.j {target}")

    def bt_ret(self) -> None:
        self._emit(2, lambda pc, L: _be16(0x8529), "bt.jr r9")

    # --- 24-bit bn.* ---
    def bn_lhz(self, rd: int, off: int, ra: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        check(off % 2 == 0 and 0 <= off <= 254, f"bn.lhz off={off} invalid")
        w = (0x02 << 18) | (rd << 13) | (ra << 8) | (off & 0xFE) | 1
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.lhz r{rd}, 0x{off:02X}(r{ra})")

    def bn_sw(self, rd: int, off: int, ra: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        check(off % 4 == 0 and 0 <= off <= 252, f"bn.sw off={off} invalid")
        w = (0x03 << 18) | (rd << 13) | (ra << 8) | (off & 0xFC) | 0
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.sw r{rd}, 0x{off:02X}(r{ra})")

    def bn_lwz(self, rd: int, off: int, ra: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        check(off % 4 == 0 and 0 <= off <= 252, f"bn.lwz off={off} invalid")
        w = (0x03 << 18) | (rd << 13) | (ra << 8) | (off & 0xFC) | 2
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.lwz r{rd}, 0x{off:02X}(r{ra})")

    def bn_lbz(self, rd: int, off: int, ra: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        u = _chk_unsigned(off, 8, "bn.lbz off8")
        w = (0x04 << 18) | (rd << 13) | (ra << 8) | u
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.lbz r{rd}, 0x{off:02X}(r{ra})")

    def bn_sb(self, off: int, ra: int, rd: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        u = _chk_unsigned(off, 8, "bn.sb off8")
        w = (0x06 << 18) | (rd << 13) | (ra << 8) | u
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.sb 0x{off:02X}(r{ra}), r{rd}")

    def bn_addi(self, rd: int, ra: int, simm8: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        imm = _chk_signed(simm8, 8, "bn.addi simm8")
        w = (0x07 << 18) | (rd << 13) | (ra << 8) | imm
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.addi r{rd}, r{ra}, {simm8}")

    def bn_add(self, rd: int, ra: int, rb: int) -> None:
        """Verified at stock 0x3CFF52: 40 CF 3C = bn.add r6, r15, r7."""
        _chk_reg(rd); _chk_reg(ra); _chk_reg(rb)
        w = (0x10 << 18) | (rd << 13) | (ra << 8) | (rb << 3) | 4
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.add r{rd}, r{ra}, r{rb}")

    def bn_sub(self, rd: int, ra: int, rb: int) -> None:
        """Verified at stock 0x3CF024: 41 1A 0D = bn.sub r8, r26, r1."""
        _chk_reg(rd); _chk_reg(ra); _chk_reg(rb)
        w = (0x10 << 18) | (rd << 13) | (ra << 8) | (rb << 3) | 5
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.sub r{rd}, r{ra}, r{rb}")

    def bn_and(self, rd: int, ra: int, rb: int) -> None:
        _chk_reg(rd); _chk_reg(ra); _chk_reg(rb)
        w = (0x11 << 18) | (rd << 13) | (ra << 8) | (rb << 3) | 4
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.and r{rd}, r{ra}, r{rb}")

    def bn_or(self, rd: int, ra: int, rb: int) -> None:
        """Verified at stock 0x3CF2DA: 44 84 35 = bn.or r4, r4, r6."""
        _chk_reg(rd); _chk_reg(ra); _chk_reg(rb)
        w = (0x11 << 18) | (rd << 13) | (ra << 8) | (rb << 3) | 5
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.or r{rd}, r{ra}, r{rb}")

    def bn_slli(self, rd: int, ra: int, sh5: int) -> None:
        """Verified at stock 0x3CF0C0: 4C E3 10 = bn.slli r7, r3, 2."""
        _chk_reg(rd); _chk_reg(ra)
        u = _chk_unsigned(sh5, 5, "bn.slli sh5")
        w = (0x13 << 18) | (rd << 13) | (ra << 8) | (u << 3) | 0
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.slli r{rd}, r{ra}, {u}")

    def bn_srli(self, rd: int, ra: int, sh5: int) -> None:
        """Verified at stock 0x3CFBA1: 4E 10 81 = bn.srli r16, r16, 16."""
        _chk_reg(rd); _chk_reg(ra)
        u = _chk_unsigned(sh5, 5, "bn.srli sh5")
        w = (0x13 << 18) | (rd << 13) | (ra << 8) | (u << 3) | 1
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.srli r{rd}, r{ra}, {u}")

    def bn_ori(self, rd: int, ra: int, uimm8: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        u = _chk_unsigned(uimm8, 8, "bn.ori uimm8")
        w = (0x14 << 18) | (rd << 13) | (ra << 8) | u
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.ori r{rd}, r{ra}, 0x{u:02X}")

    def bn_andi(self, rd: int, ra: int, uimm8: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        u = _chk_unsigned(uimm8, 8, "bn.andi uimm8")
        w = (0x15 << 18) | (rd << 13) | (ra << 8) | u
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.andi r{rd}, r{ra}, 0x{u:02X}")

    # --- 32-bit bg.* ---
    def bg_movhi(self, rd: int, hi16: int) -> None:
        _chk_reg(rd)
        u = _chk_unsigned(hi16, 16, "bg.movhi hi16")
        w = (0x30 << 26) | (rd << 21) | (u << 5) | 1
        self._emit(4, lambda pc, L, w=w: _be32(w), f"bg.movhi r{rd}, 0x{u:04X}")

    def bg_ori(self, rd: int, ra: int, uimm16: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        u = _chk_unsigned(uimm16, 16, "bg.ori uimm16")
        w = (0x32 << 26) | (rd << 21) | (ra << 16) | u
        self._emit(4, lambda pc, L, w=w: _be32(w), f"bg.ori r{rd}, r{ra}, 0x{u:04X}")

    def bg_addi(self, rd: int, ra: int, simm16: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        imm = _chk_signed(simm16, 16, "bg.addi simm16")
        w = (0x3F << 26) | (rd << 21) | (ra << 16) | imm
        self._emit(4, lambda pc, L, w=w: _be32(w), f"bg.addi r{rd}, r{ra}, {simm16}")

    def bg_lwz(self, rd: int, simm16: int, ra: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        check(simm16 % 4 == 0, f"bg.lwz simm16={simm16} misaligned")
        imm = _chk_signed(simm16, 16, "bg.lwz simm16")
        w = (0x3B << 26) | (rd << 21) | (ra << 16) | (imm & 0xFFFC) | 2
        self._emit(4, lambda pc, L, w=w: _be32(w), f"bg.lwz r{rd}, {simm16}(r{ra})")

    def bg_jal(self, target: int | str) -> None:
        self._emit(4, lambda pc, L: enc_bg_jal(pc, self._resolve(target, L)), f"bg.jal {target}")

    def bg_j(self, target: int | str) -> None:
        self._emit(4, lambda pc, L: enc_bg_j(pc, self._resolve(target, L)), f"bg.j {target}")

    def bg_beqi(self, ra: int, simm5: int, target: int | str) -> None:
        _chk_reg(ra); imm = _chk_signed(simm5, 5, "bg.beqi simm5")
        def fn(pc: int, L: dict[str, int]) -> bytes:
            disp = _chk_signed(self._resolve(target, L) - pc, 13, "bg.beqi disp13")
            return _be32((0x34 << 26) | (ra << 21) | (imm << 16) | (disp << 3) | 2)
        self._emit(4, fn, f"bg.beqi r{ra}, {simm5}, {target}")

    def bg_bnei(self, ra: int, simm5: int, target: int | str) -> None:
        _chk_reg(ra); imm = _chk_signed(simm5, 5, "bg.bnei simm5")
        def fn(pc: int, L: dict[str, int]) -> bytes:
            disp = _chk_signed(self._resolve(target, L) - pc, 13, "bg.bnei disp13")
            return _be32((0x34 << 26) | (ra << 21) | (imm << 16) | (disp << 3) | 6)
        self._emit(4, fn, f"bg.bnei r{ra}, {simm5}, {target}")

    def _bg_br35(self, sub: int, mnem: str, ra: int, rb: int, target: int | str) -> None:
        _chk_reg(ra); _chk_reg(rb)
        def fn(pc: int, L: dict[str, int]) -> bytes:
            disp = _chk_signed(self._resolve(target, L) - pc, 13, f"{mnem} disp13")
            return _be32((0x35 << 26) | (ra << 21) | (rb << 16) | (disp << 3) | sub)
        self._emit(4, fn, f"{mnem} r{ra}, r{rb}, {target}")

    def bg_beq(self, ra: int, rb: int, target: int | str) -> None:
        self._bg_br35(2, "bg.beq", ra, rb, target)

    def bg_bne(self, ra: int, rb: int, target: int | str) -> None:
        self._bg_br35(6, "bg.bne", ra, rb, target)

    def load_addr(self, rd: int, addr: int) -> None:
        hi, simm = split_hi_simm16(addr)
        self.bg_movhi(rd, hi)
        if simm != 0:
            self.bg_addi(rd, rd, simm)

    def load_label_addr(self, rd: int, label_name: str) -> None:
        """Two-pass exact 32-bit label address load (always 8 B: bg.movhi + bg.addi)."""
        _chk_reg(rd)
        def fn_hi(pc: int, L: dict[str, int]) -> bytes:
            hi, _ = split_hi_simm16(L[label_name])
            return _be32((0x30 << 26) | (rd << 21) | (hi << 5) | 1)
        def fn_lo(pc: int, L: dict[str, int]) -> bytes:
            _, simm = split_hi_simm16(L[label_name])
            imm = _chk_signed(simm, 16, "load_label_addr simm16")
            return _be32((0x3F << 26) | (rd << 21) | (rd << 16) | imm)
        self._emit(4, fn_hi, f"bg.movhi r{rd}, hi({label_name})")
        self._emit(4, fn_lo, f"bg.addi r{rd}, r{rd}, lo({label_name})")

    def assemble(self) -> tuple[bytes, dict[str, int]]:
        out = bytearray()
        pc = self.base_va
        for size, fn, desc in self.items:
            raw = fn(pc, self.labels)
            check(len(raw) == size, f"Size mismatch for {desc}")
            out.extend(raw)
            pc += size
        return bytes(out), dict(self.labels)


# ==============================================================================
# Independent Exact BA2 Disassembler & CFG-Aware Stack Verifier
# ==============================================================================

def _sxt(v: int, bits: int) -> int:
    return v - (1 << bits) if (v & (1 << (bits - 1))) else v


def ba2_decode_one(buf: bytes | bytearray, off: int, va: int) -> tuple[int, str, dict]:
    b0 = buf[off]
    op = b0 >> 2
    info: dict = {"va": va, "op": op}

    if 0x20 <= op <= 0x2F:
        w = struct.unpack_from(">H", buf, off)[0]
        if w == 0x8001:
            return 2, "bt.nop", info
        if w == 0x8529:
            info["kind"] = "ret"
            return 2, "bt.jr r9", info
        if op == 0x22:
            return 2, f"bt.mov r{(w>>5)&0x1F}, r{w&0x1F}", info
        if op == 0x23:
            return 2, f"bt.add r{(w>>5)&0x1F}, r{w&0x1F}", info
        if op == 0x24:
            disp = _sxt(w & 0x3FF, 10)
            info["kind"] = "j"; info["target"] = va + disp
            return 2, f"bt.j 0x{va + disp:06X} (disp={disp:+d})", info
        if op == 0x26:
            return 2, f"bt.movi r{(w>>5)&0x1F}, {_sxt(w&0x1F, 5)}", info
        if op == 0x27:
            rd, imm = (w >> 5) & 0x1F, _sxt(w & 0x1F, 5)
            info["sp_delta"] = imm if rd == 1 else 0
            return 2, f"bt.addi r{rd}, {imm}", info
        raise ValueError(f"Unsupported 16-bit op 0x{op:02X} (0x{w:04X}) at 0x{va:06X}")

    if op <= 0x1F:
        w = (buf[off] << 16) | (buf[off + 1] << 8) | buf[off + 2]
        rd, ra, imm8 = (w >> 13) & 0x1F, (w >> 8) & 0x1F, w & 0xFF
        if op == 0x02:
            sub, off_b = w & 1, w & 0xFE
            if sub == 1:
                return 3, f"bn.lhz r{rd}, 0x{off_b:02X}(r{ra})", info
        if op == 0x03:
            sub, off_b = w & 3, w & 0xFC
            if sub == 0: return 3, f"bn.sw r{rd}, 0x{off_b:02X}(r{ra})", info
            if sub == 2: return 3, f"bn.lwz r{rd}, 0x{off_b:02X}(r{ra})", info
        if op == 0x04:
            return 3, f"bn.lbz r{rd}, 0x{imm8:02X}(r{ra})", info
        if op == 0x06:
            return 3, f"bn.sb 0x{imm8:02X}(r{ra}), r{rd}", info
        if op == 0x07:
            simm = _sxt(imm8, 8)
            info["sp_delta"] = simm if (rd == 1 and ra == 1) else 0
            return 3, f"bn.addi r{rd}, r{ra}, {simm}", info
        if op == 0x08:
            return 3, f"bn.br20 (r{rd}, r{ra}, 0x{imm8:02X})", info
        if op == 0x10:
            rb, sub = (w >> 3) & 0x1F, w & 7
            if sub == 4: return 3, f"bn.add r{rd}, r{ra}, r{rb}", info
            if sub == 5: return 3, f"bn.sub r{rd}, r{ra}, r{rb}", info
        if op == 0x11:
            rb, sub = (w >> 3) & 0x1F, w & 7
            if sub == 4: return 3, f"bn.and r{rd}, r{ra}, r{rb}", info
            if sub == 5: return 3, f"bn.or r{rd}, r{ra}, r{rb}", info
        if op == 0x13:
            sh5, sub = (w >> 3) & 0x1F, w & 7
            if sub == 0: return 3, f"bn.slli r{rd}, r{ra}, {sh5}", info
            if sub == 1: return 3, f"bn.srli r{rd}, r{ra}, {sh5}", info
        if op == 0x14:
            return 3, f"bn.ori r{rd}, r{ra}, 0x{imm8:02X}", info
        if op == 0x15:
            return 3, f"bn.andi r{rd}, r{ra}, 0x{imm8:02X}", info
        raise ValueError(f"Unsupported 24-bit op 0x{op:02X} (0x{w:06X}) at 0x{va:06X}")

    w = struct.unpack_from(">I", buf, off)[0]
    rd, ra, imm16 = (w >> 21) & 0x1F, (w >> 16) & 0x1F, w & 0xFFFF
    if op == 0x30 and (w & 1) == 1:
        return 4, f"bg.movhi r{rd}, 0x{(w>>5)&0xFFFF:04X}", info
    if op == 0x32:
        return 4, f"bg.ori r{rd}, r{ra}, 0x{imm16:04X}", info
    if op == 0x34:
        simm5, disp, sub = _sxt(ra, 5), _sxt((w >> 3) & 0x1FFF, 13), w & 7
        mnem = {2: "bg.beqi", 6: "bg.bnei"}[sub]
        info["kind"] = mnem; info["simm5"] = simm5; info["target"] = va + disp
        return 4, f"{mnem} r{rd}, {simm5}, 0x{va + disp:06X} (disp={disp:+d})", info
    if op == 0x35:
        disp, sub = _sxt((w >> 3) & 0x1FFF, 13), w & 7
        mnem = {1: "bg.bleu", 2: "bg.beq", 5: "bg.bgtu", 6: "bg.bne"}[sub]
        info["kind"] = mnem; info["target"] = va + disp
        return 4, f"{mnem} r{rd}, r{ra}, 0x{va + disp:06X} (disp={disp:+d})", info
    if op == 0x39:
        disp = _sxt((w >> 1) & 0x1FFFFFF, 25)
        mnem = "bg.j" if (w & 1) else "bg.jal"
        info["kind"] = mnem; info["target"] = va + disp
        return 4, f"{mnem} 0x{va + disp:06X} (disp={disp:+d})", info
    if op == 0x3B and (w & 3) in (0, 2):
        mnem = "bg.sw" if (w & 3) == 0 else "bg.lwz"
        return 4, f"{mnem} r{rd}, {_sxt(imm16 & 0xFFFC, 16)}(r{ra})", info
    if op == 0x3F:
        simm = _sxt(imm16, 16)
        info["sp_delta"] = simm if (rd == 1 and ra == 1) else 0
        return 4, f"bg.addi r{rd}, r{ra}, {simm}", info
    raise ValueError(f"Unsupported 32-bit op 0x{op:02X} (0x{w:08X}) at 0x{va:06X}")


# ==============================================================================
# Code Cave Builder (v5.0: Option H1 + Unified Stage B + Live Adaptive-Sync Fix)
# ==============================================================================

def build_caves(
    include_stage_b: bool,
    include_sharp_1440p: bool,
    include_das_osd_fix: bool,
    include_oor_1440p: bool,
    include_as_fix: bool,
) -> tuple[bytes, dict[str, int], int]:
    """Returns (cave_bytes, labels, code_end_va) where RO LUT lives strictly after code_end_va."""
    asm = BA2Asm(CAVE_VA_START)

    # ------------------------------------------------------------------
    # STAGE A.1: v5_oled_apply() — 6 boot-safe OLED limiter overrides
    # ------------------------------------------------------------------
    asm.label("v5_oled_apply")
    asm.bt_addi(1, -12)
    asm.bn_sw(9, 0x08, 1)

    for key, val in [
        ("CPC",  0),
        ("CBC",  0),
        ("LEA",  1),
        ("ACL",  0),
        ("ACL2", 4),  # reg 0x7F mask 0x50 -> 0x40 (0-frame ON, ACL2 OFF)
        ("OVER", 0),
    ]:
        str_va, _ = OLED_STRINGS[key]
        if val == 0:
            asm.bn_sb(0x07, 1, 0)
        else:
            asm.bt_movi(7, val)
            asm.bn_sb(0x07, 1, 7)
        asm.load_addr(3, str_va)
        asm.bn_addi(4, 1, 7)
        asm.bt_movi(5, 1)
        asm.bg_jal(VA_OLED_WRITE_BY_NAME)

    asm.bn_lwz(9, 0x08, 1)
    asm.bt_addi(1, 12)
    asm.bt_ret()

    # STAGE A.2: v5_hook_438098() — Early OLED Boot/Wake Init
    asm.label("v5_hook_438098")
    asm.bt_addi(1, -8)
    asm.bn_sw(9, 0x04, 1)
    asm.bg_jal(VA_OLED_INIT)
    asm.bg_jal("v5_oled_apply")
    asm.bt_movi(3, 1)
    asm.bn_lwz(9, 0x04, 1)
    asm.bt_addi(1, 8)
    asm.bt_ret()

    # STAGE A.3: v5_hook_425316(pic_mode) — Picture Mode Apply
    asm.label("v5_hook_425316")
    asm.bt_addi(1, -8)
    asm.bn_sw(9, 0x04, 1)
    asm.bn_sw(10, 0x00, 1)
    asm.bg_jal(VA_HDR_GRAY_WEIGHT)
    asm.bt_mov(10, 3)
    asm.bg_jal("v5_oled_apply")
    asm.bt_mov(3, 10)
    asm.bn_lwz(10, 0x00, 1)
    asm.bn_lwz(9, 0x04, 1)
    asm.bt_addi(1, 8)
    asm.bt_ret()

    # STAGE A.4: v5_sdr_cal2_ppw — SDR Calibration 2 (Mode 19) -> PPW 8 (CS=100)
    asm.label("v5_sdr_cal2_ppw")
    asm.bg_beqi(13, 8, "v5_sdr_ppw_match")
    asm.bn_ori(7, 0, 19)
    asm.bg_beq(13, 7, "v5_sdr_ppw_match")
    asm.bg_j(0x004116CC)
    asm.label("v5_sdr_ppw_match")
    asm.bg_j(0x004118A3)

    # STAGE A.5: v5_hdr_cal2_ppw — HDR Calibration 2 (Mode 19) -> PPW 8 (CS=100)
    asm.label("v5_hdr_cal2_ppw")
    asm.bg_beqi(5, 8, "v5_hdr_ppw_match")
    asm.bn_ori(7, 0, 19)
    asm.bg_beq(5, 7, "v5_hdr_ppw_match")
    asm.bg_j(0x0040FD3E)
    asm.label("v5_hdr_ppw_match")
    asm.bg_j(0x0040FCFE)

    # STAGE A.7 (isolated): v5_das_osd_check() — Hooked ONLY at 0x46F59C
    if include_das_osd_fix:
        asm.label("v5_das_osd_check")
        asm.bt_addi(1, -12)
        asm.bn_sw(9, 0x08, 1)
        asm.bn_sb(0x07, 1, 0)
        asm.load_addr(3, OLED_STRINGS["ACL2"][0])
        asm.bn_addi(4, 1, 7)
        asm.bt_movi(5, 1)
        asm.bg_jal(VA_OLED_READ_BY_NAME)
        asm.bg_beqi(3, 0, "v5_das_osd_false")
        asm.bn_lbz(7, 0x07, 1)
        asm.bn_andi(7, 7, 0x40)
        asm.bg_beqi(7, 0, "v5_das_osd_false")
        asm.bt_movi(3, 1)
        asm.bt_j("v5_das_osd_ret")
        asm.label("v5_das_osd_false")
        asm.bt_movi(3, 0)
        asm.label("v5_das_osd_ret")
        asm.bn_lwz(9, 0x08, 1)
        asm.bt_addi(1, 12)
        asm.bt_ret()

    # SCOPED 1440p480 OOR HELPER: v5_oor_1440p_helper() (0x470253)
    if include_oor_1440p:
        asm.label("v5_oor_1440p_helper")
        asm.bt_addi(1, -4)
        asm.bn_sw(9, 0x00, 1)
        asm.bg_jal(VA_GET_PANEL_MAX_HEIGHT)
        asm.bg_ori(7, 0, 1080)
        asm.bg_bne(3, 7, "v5_oor_ret")
        asm.bg_ori(7, 0, 1440)
        asm.bg_bne(10, 7, "v5_oor_ret")
        asm.bn_lwz(6, 0x10, 1)
        asm.bg_ori(7, 0, 2560)
        asm.bg_bne(6, 7, "v5_oor_ret")
        asm.bg_ori(3, 0, 1440)
        asm.label("v5_oor_ret")
        asm.bn_lwz(9, 0x00, 1)
        asm.bt_addi(1, 4)
        asm.bt_ret()

    # ------------------------------------------------------------------
    # UNIFIED HARDENED STATELESS STAGE B (v5.0):
    #   - Target 0 (mode r17 = 0): 1920x1080 -> 3840x1080 Dual Mode (2x2 Nearest Neighbor,
    #     100% BIT-IDENTICAL 514 SRAM writes to live-verified v4.4!)
    #   - Target 1 (mode r17 = 1): 2560x1440 -> 3840x1080 Dual Mode (C2 Smootherstep
    #     6u^5-15u^4+10u^3, 100% non-negative, 0 ringing, 0 RGB color fringing!)
    # ------------------------------------------------------------------
    if include_stage_b:
        # v5_inval_112(addr=r3)
        asm.label("v5_inval_112")
        asm.bn_ori(4, 0, PQ_SRAM_CACHE_LEN)
        asm.bn_ori(5, 0, 0xFF)
        asm.label("v5_inval_loop")
        asm.bn_sb(0x00, 3, 5)
        asm.bt_addi(3, 1)
        asm.bt_addi(4, -1)
        asm.bg_bnei(4, 0, "v5_inval_loop")
        asm.bt_ret()

        # v5_inval_all_caches()
        asm.label("v5_inval_all_caches")
        asm.bt_addi(1, -4)
        asm.bn_sw(9, 0x00, 1)
        for cache_va in PQ_SRAM_CACHE_VAS:
            asm.load_addr(3, cache_va)
            asm.bg_jal("v5_inval_112")
        asm.bn_lwz(9, 0x00, 1)
        asm.bt_addi(1, 4)
        asm.bt_ret()

        # v5_poll_82(): polls (r11 + 2) & 0x0100 up to 4096x; returns r3=0 ready, r3=1 timeout.
        asm.label("v5_poll_82")
        asm.bt_addi(1, -8)
        asm.bn_sw(9, 0x04, 1)
        asm.bn_sw(12, 0x00, 1)
        asm.bg_ori(12, 0, 4096)
        asm.label("v5_poll_loop")
        asm.bn_addi(3, 11, 2)
        asm.bg_jal(VA_HAL_SC_READ2BYTE)
        asm.bg_ori(6, 0, 0x0100)
        asm.bn_and(3, 3, 6)
        asm.bg_beqi(3, 0, "v5_poll_ok")
        asm.bt_addi(12, -1)
        asm.bg_bnei(12, 0, "v5_poll_loop")
        asm.bt_movi(3, 1)
        asm.bt_j("v5_poll_ret")
        asm.label("v5_poll_ok")
        asm.bt_movi(3, 0)
        asm.label("v5_poll_ret")
        asm.bn_lwz(12, 0x00, 1)
        asm.bn_lwz(9, 0x04, 1)
        asm.bt_addi(1, 8)
        asm.bt_ret()

        # v5_get_aw(p=r3, mode=r17) -> returns r3=a, r4=w (a + w == 256)
        # Leaf helper (0 stack, preserves r10..r17, clobbers r3, r4, r6, r7).
        #   mode==0 (NN): p<128 -> (256, 0); p==128 -> (0, 256)
        #   mode==1 (Smootherstep): w = v5_smooth_lut[p], a = 256 - w
        asm.label("v5_get_aw")
        if include_sharp_1440p:
            asm.bg_bnei(17, 0, "v5_get_aw_smooth")
        asm.bn_ori(7, 0, 128)
        asm.bg_beq(3, 7, "v5_get_aw_nn128")
        asm.bg_ori(3, 0, 256)
        asm.bt_movi(4, 0)
        asm.bt_ret()
        asm.label("v5_get_aw_nn128")
        asm.bt_movi(3, 0)
        asm.bg_ori(4, 0, 256)
        asm.bt_ret()
        if include_sharp_1440p:
            asm.label("v5_get_aw_smooth")
            asm.load_label_addr(6, "v5_smooth_lut")
            asm.bn_add(6, 6, 3)
            asm.bn_lbz(4, 0x00, 6)              # r4 = w = W_SMOOTHERSTEP[p] (0..128)
            asm.bg_ori(7, 0, 256)
            asm.bn_sub(3, 7, 4)                 # r3 = a = 256 - w (128..256)
            asm.bt_ret()

        # v5_write_4tap(addr=r4, p=r5, addr_mask=r6) -> r3=0 ok / r3=1 timeout
        # Programs 40-bit non-negative [0, a, w, 0] into BK23 Y/C or BK81 C via r11 base:
        #   +6  = (a << 9) & 0xFFFF
        #   +8  = (a >> 7) | (w << 4)
        #   +10 = 0x00
        # Preserves r10..r17; 24-byte stack frame.
        asm.label("v5_write_4tap")
        asm.bn_addi(1, 1, -24)
        asm.bn_sw(9, 0x14, 1)
        asm.bn_sw(4, 0x10, 1)                   # addr
        asm.bn_sw(6, 0x0C, 1)                   # addr_mask (0x01FF or 0x00FF)
        asm.bt_mov(3, 5)                        # p (0..128)
        asm.bg_jal("v5_get_aw")                 # r3 = a, r4 = w
        asm.bn_sw(3, 0x08, 1)                   # save a
        asm.bn_sw(4, 0x04, 1)                   # save w
        asm.bg_jal("v5_poll_82")
        asm.bg_bnei(3, 0, "v5_w4_ret")          # abort immediately with r3=1 on timeout!
        asm.bn_addi(3, 11, 4)
        asm.bn_lwz(4, 0x10, 1)                  # addr
        asm.bn_lwz(5, 0x0C, 1)                  # addr_mask
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # +6 = (a << 9) & 0xFFFF
        asm.bn_lwz(6, 0x08, 1)                  # a
        asm.bn_slli(4, 6, 9)
        asm.bg_ori(5, 0, 0xFFFF)
        asm.bn_and(4, 4, 5)
        asm.bn_addi(3, 11, 6)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # +8 = (a >> 7) | (w << 4)
        asm.bn_lwz(6, 0x08, 1)                  # a
        asm.bn_lwz(7, 0x04, 1)                  # w
        asm.bn_srli(6, 6, 7)
        asm.bn_slli(7, 7, 4)
        asm.bn_or(4, 6, 7)
        asm.bn_addi(3, 11, 8)
        asm.bg_ori(5, 0, 0xFFFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # +10 = 0x00
        asm.bn_addi(3, 11, 10)
        asm.bt_movi(4, 0)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # Trigger bit 8
        asm.bn_addi(3, 11, 2)
        asm.bg_ori(4, 0, 0x0100)
        asm.bg_ori(5, 0, 0x0100)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        asm.bt_movi(3, 0)
        asm.label("v5_w4_ret")
        asm.bn_lwz(9, 0x14, 1)
        asm.bn_addi(1, 1, 24)
        asm.bt_ret()

        # v5_hsp_scaler_hook(win=r3, eScaleType=r4=2, r5, r6, r7, src_w=r8, [0(caller_r1)]=dst_w)
        # Stack frame (44 B = 0x2C):
        #   0x00: outgoing arg dst_w for VA_PQ_LOAD_SCALING_TABLE
        #   0x04: saved orig_r13 (scaler window struct: 0x16=src_h, 0x1E=dst_h)
        #   0x08..0x28: saved callee-saved r17, r16, r15, r14, r13, r12, r11, r10, r9
        #   0x2C: caller's 0x00(r1) = dst_w
        asm.label("v5_hsp_scaler_hook")
        asm.bn_addi(1, 1, -44)
        asm.bn_sw(9, 0x28, 1)
        asm.bn_sw(10, 0x24, 1)
        asm.bn_sw(11, 0x20, 1)
        asm.bn_sw(12, 0x1C, 1)
        asm.bn_sw(13, 0x18, 1)
        asm.bn_sw(14, 0x14, 1)
        asm.bn_sw(15, 0x10, 1)
        asm.bn_sw(16, 0x0C, 1)
        asm.bn_sw(17, 0x08, 1)
        asm.bn_sw(13, 0x04, 1)                  # preserve orig_r13

        asm.bt_mov(10, 3)                       # r10 = win
        asm.bt_mov(11, 8)                       # r11 = src_w
        asm.bn_lwz(12, 0x2C, 1)                 # r12 = dst_w from caller's 0x00(r1)
        asm.bn_sw(12, 0x00, 1)                  # pass dst_w to stock PQ_LoadScalingTable
        asm.bg_jal(VA_PQ_LOAD_SCALING_TABLE)
        asm.bt_mov(13, 3)                       # r13 = stock return value

        # Load current physical pipe RIU base offset from [0x0022E54C]
        hi_riu, lo_riu = split_hi_simm16(0x0022E54C)
        asm.bg_movhi(7, hi_riu)
        asm.bg_lwz(14, lo_riu, 7)

        # --- Guard 0: win == 0 ONLY ---
        asm.bg_bnei(10, 0, "v5_hsp_done")
        # --- Guard 1: dst_w == 3840 && dst_h == 1080 && DualMode != 0 ---
        asm.bg_ori(7, 0, 3840)
        asm.bg_bne(12, 7, "v5_hsp_non_target")
        asm.bn_lwz(6, 0x04, 1)                  # orig_r13
        asm.bn_lhz(5, 0x1E, 6)                  # dst_h
        asm.bg_ori(7, 0, 1080)
        asm.bg_bne(5, 7, "v5_hsp_non_target")
        asm.bg_jal(VA_GET_DUAL_MODE_STATE)
        asm.bg_beqi(3, 0, "v5_hsp_non_target")

        # --- Target Dispatch: Target 0 (1920x1080 -> r17=0 NN) vs Target 1 (2560x1440 -> r17=1 Smootherstep) ---
        asm.bn_lwz(6, 0x04, 1)                  # orig_r13
        asm.bn_lhz(5, 0x16, 6)                  # src_h
        asm.bg_ori(7, 0, 1920)
        asm.bg_bne(11, 7, "v5_chk_1440p")
        asm.bg_ori(7, 0, 1080)
        asm.bg_bne(5, 7, "v5_hsp_non_target")
        asm.bt_movi(17, 0)                      # mode 0 = 1080p480 2x2 Nearest-Neighbor
        asm.bt_j("v5_chk_sibling")

        asm.label("v5_chk_1440p")
        if include_sharp_1440p:
            asm.bg_ori(7, 0, 2560)
            asm.bg_bne(11, 7, "v5_hsp_non_target")
            asm.bg_ori(7, 0, 1440)
            asm.bg_bne(5, 7, "v5_hsp_non_target")
            asm.bt_movi(17, 1)                  # mode 1 = 1440p480 C2 Smootherstep
        else:
            asm.bt_j("v5_hsp_non_target")

        # --- Sibling Safety Guard: refuse to touch shared SRAM if win=1 BK23_56 bit 7 != 0 ---
        asm.label("v5_chk_sibling")
        asm.bg_movhi(3, 0x2380)
        asm.bn_ori(3, 3, 0x56)
        asm.bt_add(3, 14)
        asm.bg_jal(VA_HAL_SC_READBYTE)
        asm.bn_andi(7, 3, 0x80)
        asm.bg_bnei(7, 0, "v5_hsp_done")

        # ---- Pre-Phase Setup: Disable BOTH BK23_16 & BK81_16 (0x03) + clear BK81_27/BK82_38 ----
        asm.bg_movhi(11, 0x2380)
        asm.bn_ori(11, 11, 0x80)
        asm.bt_add(11, 14)

        asm.bn_addi(3, 11, -106)                # 0x238016 + r14
        asm.bt_movi(4, 3)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bg_movhi(3, 0x8180)
        asm.bn_ori(3, 3, 0x16)
        asm.bt_add(3, 14)
        asm.bt_movi(4, 3)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bg_movhi(3, 0x8180)
        asm.bn_ori(3, 3, 0x27)
        asm.bt_add(3, 14)
        asm.bt_movi(4, 0)
        asm.bn_ori(5, 0, 0x20)
        asm.bg_jal(VA_HAL_SC_WRITEBYTEMASK)

        asm.bg_movhi(3, 0x8280)
        asm.bn_ori(3, 3, 0x38)
        asm.bt_add(3, 14)
        asm.bt_movi(4, 0)
        asm.bt_movi(5, 0x0C)
        asm.bg_jal(VA_HAL_SC_WRITEBYTEMASK)

        # ---- Phase 1: BK23 Y_SRAM2 (0x80+p, 0x180+p, p=0..127) & C_SRAM2 (0x40+q, p=2q, q=0..63) ----
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bg_ori(5, 0, 0x0103)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 1)
        asm.bt_movi(5, 3)                       # Y-en=1, C-en=0
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bt_movi(15, 0)
        asm.label("v5_bk23_y_loop")
        asm.bn_ori(4, 15, 0x80)
        asm.bt_mov(5, 15)
        asm.bg_ori(6, 0, 0x01FF)
        asm.bg_jal("v5_write_4tap")
        asm.bg_bnei(3, 0, "v5_hsp_abort")
        asm.bg_ori(4, 15, 0x0180)
        asm.bt_mov(5, 15)
        asm.bg_ori(6, 0, 0x01FF)
        asm.bg_jal("v5_write_4tap")
        asm.bg_bnei(3, 0, "v5_hsp_abort")
        asm.bt_addi(15, 1)
        asm.bn_ori(7, 0, 128)
        asm.bg_bne(15, 7, "v5_bk23_y_loop")

        asm.bg_jal("v5_poll_82")
        asm.bg_bnei(3, 0, "v5_hsp_abort")

        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bg_ori(5, 0, 0x0103)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 2)
        asm.bt_movi(5, 3)                       # Y-en=0, C-en=1
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bt_movi(15, 0)
        asm.label("v5_bk23_c_loop")
        asm.bn_ori(4, 15, 0x40)
        asm.bn_slli(5, 15, 1)                   # p = 2 * q (0..126)
        asm.bg_ori(6, 0, 0x01FF)
        asm.bg_jal("v5_write_4tap")
        asm.bg_bnei(3, 0, "v5_hsp_abort")
        asm.bt_addi(15, 1)
        asm.bn_ori(7, 0, 64)
        asm.bg_bne(15, 7, "v5_bk23_c_loop")

        asm.bg_jal("v5_poll_82")
        asm.bg_bnei(3, 0, "v5_hsp_abort")

        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bg_ori(5, 0, 0x0103)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # ---- Phase 2: BK81 Y_SRAM (0x100+p, p=0..128) & C_SRAM (65+q, p=2q, q=0..64) ----
        asm.bg_movhi(11, 0x8180)
        asm.bn_ori(11, 11, 0x80)
        asm.bt_add(11, 14)

        asm.bn_addi(16, 11, -106)               # r16 = 0x818016 + r14
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bg_ori(5, 0, 0x0103)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 1)
        asm.bt_movi(5, 3)                       # Y-en=1, C-en=0
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bt_movi(15, 0)
        asm.label("v5_bk81_y_loop")
        asm.bg_jal("v5_poll_82")
        asm.bg_bnei(3, 0, "v5_hsp_abort")
        asm.bn_addi(3, 11, 4)
        asm.bg_ori(4, 15, 0x0100)
        asm.bg_ori(5, 0, 0x01FF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        for off_reg, mask_val in [(6, 0xFFFF), (8, 0xFFFF), (20, 0xFFFF), (26, 0xFFFF), (28, 0x000F)]:
            asm.bn_addi(3, 11, off_reg)
            asm.bt_movi(4, 0)
            if mask_val <= 15:
                asm.bt_movi(5, mask_val)
            else:
                asm.bg_ori(5, 0, mask_val)
            asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # Fetch (a, w) for phase r15 (0..128): +10 = a<<7, +18 = w<<4
        asm.bt_mov(3, 15)
        asm.bg_jal("v5_get_aw")                 # r3 = a, r4 = w
        asm.bt_mov(12, 4)                       # save w in r12 (safe after guard!)
        asm.bn_slli(4, 3, 7)                    # +10 = a << 7 (0x0000..0x8000)
        asm.bn_addi(3, 11, 10)
        asm.bg_ori(5, 0, 0xFFFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        asm.bn_slli(4, 12, 4)                   # +18 = w << 4 (0x0000..0x1000)
        asm.bn_addi(3, 11, 18)
        asm.bg_ori(5, 0, 0xFFFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        asm.bn_addi(3, 11, 2)
        asm.bg_ori(4, 0, 0x0100)
        asm.bg_ori(5, 0, 0x0100)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        asm.bt_addi(15, 1)
        asm.bn_ori(7, 0, 129)
        asm.bg_bne(15, 7, "v5_bk81_y_loop")

        asm.bg_jal("v5_poll_82")
        asm.bg_bnei(3, 0, "v5_hsp_abort")

        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bg_ori(5, 0, 0x0103)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 2)
        asm.bt_movi(5, 3)                       # Y-en=0, C-en=1
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bt_movi(15, 0)
        asm.label("v5_bk81_c_loop")
        asm.bn_addi(4, 15, 65)                  # addr = 65 + q (65..129)
        asm.bn_slli(5, 15, 1)                   # p = 2 * q (0..128)
        asm.bg_ori(6, 0, 0x01FF)                # clear stale bit 8 from BK81 Y (0x0180) + set [7:0] = 65..129!
        asm.bg_jal("v5_write_4tap")
        asm.bg_bnei(3, 0, "v5_hsp_abort")
        asm.bt_addi(15, 1)
        asm.bn_ori(7, 0, 65)
        asm.bg_bne(15, 7, "v5_bk81_c_loop")

        asm.bg_jal("v5_poll_82")
        asm.bg_bnei(3, 0, "v5_hsp_abort")

        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bg_ori(5, 0, 0x0103)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # ---- DEFERRED ATOMIC COMMIT (ONLY when ALL 514 writes & 518 polls succeeded!) ----
        asm.bt_mov(3, 16)                       # 0x818016 + r14
        asm.bn_ori(4, 0, 0xC4)                  # 0xC0 (Y+C SRAM ON) | 0x04 (Bank 2)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bn_addi(3, 11, -89)                 # 0x818027 + r14 bit 5
        asm.bn_ori(4, 0, 0x20)
        asm.bn_ori(5, 0, 0x20)
        asm.bg_jal(VA_HAL_SC_WRITEBYTEMASK)

        asm.bg_movhi(3, 0x8280)
        asm.bn_ori(3, 3, 0x38)
        asm.bt_add(3, 14)
        asm.bt_movi(4, 0)
        asm.bt_movi(5, 0x0C)
        asm.bg_jal(VA_HAL_SC_WRITEBYTEMASK)

        asm.bg_movhi(3, 0x2380)
        asm.bn_ori(3, 3, 0x16)
        asm.bt_add(3, 14)
        asm.bn_ori(4, 0, 0xC4)                  # 0xC0 (Y+C SRAM ON) | 0x04 (Bank 2)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        asm.bt_j("v5_hsp_inval_caches")

        # ---- TIMEOUT ABORT: Safe Stock Bilinear Fallback ----
        asm.label("v5_hsp_abort")
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bg_ori(5, 0, 0x0103)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bg_movhi(3, 0x2380)
        asm.bn_ori(3, 3, 0x16)
        asm.bt_add(3, 14)
        asm.bt_movi(4, 3)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bg_movhi(3, 0x8180)
        asm.bn_ori(3, 3, 0x16)
        asm.bt_add(3, 14)
        asm.bt_movi(4, 3)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.label("v5_hsp_inval_caches")
        asm.bg_jal("v5_inval_all_caches")
        asm.bt_j("v5_hsp_done")

        # ---- Non-Target win=0 Cleanup (3840x1080@480, 4K240, 27"/24" sim) ----
        asm.label("v5_hsp_non_target")
        asm.bg_movhi(3, 0x2380)
        asm.bn_ori(3, 3, 0x56)
        asm.bt_add(3, 14)
        asm.bg_jal(VA_HAL_SC_READBYTE)
        asm.bn_andi(7, 3, 0x80)
        asm.bg_bnei(7, 0, "v5_hsp_done")

        asm.bg_movhi(3, 0x2380)
        asm.bn_ori(3, 3, 0x16)
        asm.bt_add(3, 14)
        asm.bg_jal(VA_HAL_SC_READBYTE)
        asm.bt_mov(15, 3)
        asm.bn_andi(7, 15, 0x80)
        asm.bg_bnei(7, 0, "v5_hsp_done")

        asm.bg_movhi(3, 0x8180)
        asm.bn_ori(3, 3, 0x16)
        asm.bt_add(3, 14)
        asm.bg_jal(VA_HAL_SC_READBYTE)
        asm.bn_andi(7, 3, 0x80)
        asm.bg_bnei(7, 0, "v5_nontgt_reset_bk81")

        asm.bg_movhi(3, 0x8180)
        asm.bn_ori(3, 3, 0x27)
        asm.bt_add(3, 14)
        asm.bg_jal(VA_HAL_SC_READBYTE)
        asm.bn_andi(7, 3, 0x20)
        asm.bg_beqi(7, 0, "v5_hsp_done")

        asm.label("v5_nontgt_reset_bk81")
        asm.bg_movhi(3, 0x8180)
        asm.bn_ori(3, 3, 0x16)
        asm.bt_add(3, 14)
        asm.bt_mov(4, 15)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        asm.bg_movhi(3, 0x8180)
        asm.bn_ori(3, 3, 0x27)
        asm.bt_add(3, 14)
        asm.bt_movi(4, 0)
        asm.bn_ori(5, 0, 0x20)
        asm.bg_jal(VA_HAL_SC_WRITEBYTEMASK)

        asm.bg_movhi(3, 0x8280)
        asm.bn_ori(3, 3, 0x38)
        asm.bt_add(3, 14)
        asm.bt_movi(4, 0)
        asm.bt_movi(5, 0x0C)
        asm.bg_jal(VA_HAL_SC_WRITEBYTEMASK)

        asm.label("v5_hsp_done")
        asm.bt_mov(3, 13)
        asm.bn_lwz(17, 0x08, 1)
        asm.bn_lwz(16, 0x0C, 1)
        asm.bn_lwz(15, 0x10, 1)
        asm.bn_lwz(14, 0x14, 1)
        asm.bn_lwz(13, 0x18, 1)
        asm.bn_lwz(12, 0x1C, 1)
        asm.bn_lwz(11, 0x20, 1)
        asm.bn_lwz(10, 0x24, 1)
        asm.bn_lwz(9, 0x28, 1)
        asm.bn_addi(1, 1, 44)
        asm.bt_ret()

    # ------------------------------------------------------------------
    # DUAL MODE ADAPTIVE-SYNC BUG A & BUG B FIX THUNKS (~160 B)
    # ------------------------------------------------------------------
    if include_as_fix:
        # Bug A Fix (hooked at 0x4331CA inside 0x43310E):
        # Live DP HPD reconnect (0x42E8DF(port, 1000, 0)) without overwriting EDID 0x17
        # when toggled live from OSD (caller W[r1+0x24] == 0x433861) in Dual Mode!
        asm.label("v5_as_live_hpd")
        asm.bg_bnei(3, 0, "v5_as_hpd_diff")     # stock EDID changed path (via long bg.j)
        asm.bn_lwz(7, 0x24, 1)                  # caller return PC saved at 0x433111
        asm.load_addr(6, 0x00433861)            # exact return PC from OSD setter 0x433804
        asm.bg_bne(7, 6, "v5_as_hpd_skip")
        asm.bn_lwz(7, 0x04, 1)                  # input type
        asm.bg_bnei(7, 1, "v5_as_hpd_skip")     # DisplayPort (1) ONLY
        asm.bn_lbz(3, 0x11, 1)                  # EDID slot index
        asm.bg_jal(VA_GET_ACTIVE_EDID_INFO)     # r3 = active_type, r4 = active_edid_id
        asm.bg_bnei(3, 1, "v5_as_hpd_skip")     # active type == DP (1)
        asm.bn_andi(4, 4, 0xFF)
        asm.bn_ori(7, 0, 0x17)                  # Dual Mode DP EDID key 0x17
        asm.bg_bne(4, 7, "v5_as_hpd_skip")
        asm.bt_movi(3, 1)
        asm.bg_jal(VA_OSD_MUTE_PREP)            # stock pre-HPD prep (matches 0x433285)
        asm.bg_jal(VA_GET_DISP_STATE)
        asm.bg_beqi(3, 0, "v5_as_hpd_do")
        asm.bg_beqi(3, 1, "v5_as_hpd_do")
        asm.bg_jal(VA_PRE_HPD_HOOK)
        asm.label("v5_as_hpd_do")
        asm.bn_lbz(3, 0x10, 1)                  # port ID
        asm.bg_ori(4, 0, 1000)                  # 1000 ms HPD pulse
        asm.bt_movi(5, 0)                       # r5=0: pulse HPD WITHOUT rewriting EDID 0x17!
        asm.bg_jal(VA_HPD_RECONNECT)
        asm.label("v5_as_hpd_skip")
        asm.bg_j(0x004331CE)                    # resume stock 0x43310E
        asm.label("v5_as_hpd_diff")
        asm.bg_j(0x00433285)                    # stock EDID changed path!

        # Bug B Fix Site 1 (hooked at 0x462760 — OSD Main Header / Status Bar):
        # On DP in Dual Mode, jump to 0x462695 (read TRUE saved setting via 0x4337C0).
        asm.label("v5_as_osd1")
        asm.bn_lwz(7, 0x64, 1)
        asm.bg_bnei(7, 1, "v5_as_osd1_old")
        asm.bg_jal(VA_IS_DUALMODE_CAPABLE)
        asm.bg_beqi(3, 0, "v5_as_osd1_old")
        asm.bg_jal(VA_GET_DUAL_MODE_STATE)
        asm.bg_beqi(3, 0, "v5_as_osd1_old")
        asm.bg_j(0x00462695)
        asm.label("v5_as_osd1_old")
        asm.bg_jal(VA_IS_AS_EXTENDED_CAP)
        asm.bg_j(0x00462764)

        # Bug B Fix Site 2 (hooked at 0x44E9FC — Quick Settings / Secondary OSD):
        # On DP in Dual Mode, jump to 0x44E9BC (read TRUE saved setting via 0x4337C0).
        asm.label("v5_as_osd2")
        asm.bn_lwz(7, 0x64, 1)
        asm.bg_bnei(7, 1, "v5_as_osd2_old")
        asm.bg_jal(VA_IS_DUALMODE_CAPABLE)
        asm.bg_beqi(3, 0, "v5_as_osd2_old")
        asm.bg_jal(VA_GET_DUAL_MODE_STATE)
        asm.bg_beqi(3, 0, "v5_as_osd2_old")
        asm.bg_j(0x0044E9BC)
        asm.label("v5_as_osd2_old")
        asm.bg_jal(VA_IS_AS_EXTENDED_CAP)
        asm.bg_j(0x0044EA00)

    # Mark end of executable code strictly BEFORE read-only data!
    code_end_va = CAVE_VA_START + asm.cur_off

    # Read-Only 129-byte C2 Smootherstep LUT (strictly inside MIU-protected RO cave!)
    if include_stage_b and include_sharp_1440p:
        asm.align4()
        asm.label("v5_smooth_lut")
        asm.raw_bytes(SMOOTHERSTEP_LUT, "v5_smooth_lut[0..128]")

    cave_bytes, labels = asm.assemble()
    check(
        CAVE_VA_START + len(cave_bytes) <= CAVE_CODE_LIMIT,
        f"Cave overflow: end=0x{CAVE_VA_START + len(cave_bytes):06X} > code limit 0x{CAVE_CODE_LIMIT:06X}",
    )
    return cave_bytes, labels, code_end_va


# ==============================================================================
# Exhaustive CFG-Aware Disassembly & Per-Path Stack Balance Verifier
# ==============================================================================

def verify_cave_disassembly(
    patched_ap: bytearray,
    cave_len: int,
    code_end_va: int,
    labels: dict[str, int],
    allowed_ext_targets: set[int],
) -> None:
    start_off = CAVE_VA_START - AP_RAM_BASE
    code_end_off = code_end_va - AP_RAM_BASE
    end_off = start_off + cave_len
    sent_off = CAVE_SENTINEL_VA - AP_RAM_BASE
    check(bytes(patched_ap[sent_off : sent_off + 4]) == CAVE_SENTINEL_BYTES, "Cave sentinel corrupted")
    check(all(b == 0 for b in patched_ap[end_off:sent_off]), "Non-zero bytes between cave end and sentinel")

    insn_by_va: dict[int, tuple[int, bytes, str, dict]] = {}
    off, va = start_off, CAVE_VA_START
    while off < code_end_off:
        sz, text, info = ba2_decode_one(patched_ap, off, va)
        check(off + sz <= code_end_off, f"Instruction overruns cave code_end at 0x{va:06X}")
        insn_by_va[va] = (sz, bytes(patched_ap[off : off + sz]), text, info)
        off += sz
        va += sz
    check(off == code_end_off, "Cave decode did not land cleanly on code_end_off")

    for iva, (sz, raw, text, info) in insn_by_va.items():
        if info.get("kind") in ("bg.beqi", "bg.bnei"):
            check(0 <= info["simm5"] <= 15, f"Signed simm5 hazard in {text} at 0x{iva:06X}")
        if "target" in info:
            tgt = info["target"]
            if CAVE_VA_START <= tgt < code_end_va:
                check(tgt in insn_by_va, f"Misaligned internal branch 0x{tgt:06X} from 0x{iva:06X}")
            else:
                check(tgt in allowed_ext_targets, f"Unexpected external target 0x{tgt:06X} from 0x{iva:06X}")

    # Verify RO LUT bytes bit-identically if present
    if "v5_smooth_lut" in labels:
        lut_off = labels["v5_smooth_lut"] - AP_RAM_BASE
        check(bytes(patched_ap[lut_off : lut_off + 129]) == SMOOTHERSTEP_LUT, "v5_smooth_lut bytes mismatch")

    # True CFG path-sensitive stack-depth verification across EVERY reachable path of EVERY cave function!
    top_funcs = sorted(
        [(fva, nm) for nm, fva in labels.items() if nm in (
            "v5_oled_apply", "v5_hook_438098", "v5_hook_425316",
            "v5_sdr_cal2_ppw", "v5_hdr_cal2_ppw",
            "v5_das_osd_check", "v5_oor_1440p_helper",
            "v5_inval_112", "v5_inval_all_caches", "v5_poll_82",
            "v5_get_aw", "v5_write_4tap", "v5_hsp_scaler_hook",
            "v5_as_live_hpd", "v5_as_osd1", "v5_as_osd2",
        )]
    )
    for idx, (fva, fname) in enumerate(top_funcs):
        fend = top_funcs[idx + 1][0] if idx + 1 < len(top_funcs) else code_end_va
        seen_sp: dict[int, int] = {fva: 0}
        q = collections.deque([(fva, 0)])
        exits = 0
        while q:
            pc, sp = q.popleft()
            check(fva <= pc < fend and pc in insn_by_va, f"{fname}: control escaped to 0x{pc:06X}")
            sz, _, text, info = insn_by_va[pc]
            new_sp = sp + info.get("sp_delta", 0)
            check(new_sp <= 0 and (new_sp % 4) == 0, f"{fname}@0x{pc:06X}: invalid SP offset {new_sp} ({text})")
            kind = info.get("kind")
            if kind == "ret":
                check(new_sp == 0, f"{fname}@0x{pc:06X}: return with unbalanced SP={new_sp}")
                exits += 1
                continue
            if kind in ("j", "bg.j"):
                tgt = info["target"]
                if not (fva <= tgt < fend):
                    check(new_sp == 0, f"{fname}@0x{pc:06X}: tail jump with unbalanced SP={new_sp}")
                    exits += 1
                    continue
                succs = [tgt]
            elif kind in ("bg.beqi", "bg.bnei", "bg.beq", "bg.bne", "bg.bleu", "bg.bgtu"):
                tgt = info["target"]
                if not (fva <= tgt < fend):
                    # External conditional tail-branch (e.g. v5_as_live_hpd -> 0x433285)
                    check(new_sp == 0, f"{fname}@0x{pc:06X}: ext branch with unbalanced SP={new_sp}")
                    exits += 1
                    succs = [pc + sz]
                else:
                    succs = [pc + sz, tgt]
            else:
                succs = [pc + sz]
            for nxt in succs:
                if nxt in seen_sp:
                    check(seen_sp[nxt] == new_sp, f"{fname}@0x{nxt:06X}: SP mismatch {seen_sp[nxt]} vs {new_sp}")
                else:
                    seen_sp[nxt] = new_sp
                    q.append((nxt, new_sp))
        check(exits > 0, f"{fname}: no verified exit path found")
        func_pcs = {pc for pc in insn_by_va if fva <= pc < fend}
        unreached = func_pcs - set(seen_sp.keys())
        check(not unreached, f"{fname}: unreachable instructions at {[hex(x) for x in sorted(unreached)]}")


# ==============================================================================
# Build Pipeline
# ==============================================================================

def main() -> None:
    ap = argparse.ArgumentParser(description="Clean v5.0 offline builder & verifier for LG 32GS95UE MT9810 V3.9.0.")
    ap.add_argument(
        "--stock-bin",
        type=pathlib.Path,
        default=pathlib.Path(DEFAULT_STOCK_NAME),
        help=f"Path to untouched stock V3.9.0 firmware binary (default: ./{DEFAULT_STOCK_NAME}).",
    )
    ap.add_argument(
        "--libdeflate",
        type=pathlib.Path,
        default=None,
        help="Path to libdeflate-gzip executable (defaults to PATH lookup).",
    )
    ap.add_argument(
        "--out-dir",
        type=pathlib.Path,
        default=pathlib.Path("."),
        help="Directory for emitted .bin output when --write is specified (default: current directory).",
    )
    ap.add_argument("--no-integer-scaling", action="store_true", help="Exclude Stage B (both 1080p480 NN & 1440p480 sharp).")
    ap.add_argument("--no-sharp-1440p", action="store_true", help="Keep 1080p480 NN only (stock Bilinear for 1440p480).")
    ap.add_argument("--skip-das-osd-fix", action="store_true", help="Skip isolated 0x46F59C DAS Mode OSD status hook.")
    ap.add_argument("--no-oor-1440p", action="store_true", help="Exclude scoped 2560x1440@480 OOR exception at 0x470253.")
    ap.add_argument("--no-edid-dp", action="store_true", help="Leave DP Dual Mode EDID (0x000747F4) 100% stock.")
    ap.add_argument("--unlock-dualmode-as", action="store_true",
                    help="Include complete live Dual Mode Adaptive-Sync unlock + Bug A (live HPD) + Bug B (OSD readout) fixes.")
    mode_grp = ap.add_mutually_exclusive_group()
    mode_grp.add_argument("--dry-run", action="store_true", default=False, help="Pure in-memory verify; write ZERO files (default).")
    mode_grp.add_argument("--write", action="store_true", default=False, help="Write verified .bin file to --out-dir.")
    args = ap.parse_args()

    write_bin = bool(args.write)
    include_stage_b = not args.no_integer_scaling
    include_sharp_1440p = include_stage_b and (not args.no_sharp_1440p)
    include_das_osd_fix = not args.skip_das_osd_fix
    include_oor_1440p = not args.no_oor_1440p
    include_edid_dp = not args.no_edid_dp
    include_as_fix = bool(args.unlock_dualmode_as)
    libdeflate_exe = resolve_libdeflate(args.libdeflate)

    # 1. Pre-check stock firmware
    stock = args.stock_bin.read_bytes()
    check(len(stock) == STOCK_FW_SIZE, f"Stock size mismatch: {len(stock)}")
    check(hashlib.sha256(stock).hexdigest() == STOCK_FW_SHA256, "Stock firmware SHA-256 mismatch")
    check(mstar_crc32(stock[AP_SEG_START:AP_SEG_END]) == 0xDCA8A7AA, "Stock AP CRC-32 mismatch")
    check(mstar_crc32(stock[:FULL_CRC_OFF]) == 0x5DAF3EBD, "Stock full CRC-32 mismatch")
    check(mstar_crc32(stock) == 0, "Stock CRC-32 residue non-zero")
    check((sum(stock) & 0xFFFFFFFF) == 0x3DED6053, "Stock byte sum mismatch")
    check(stock[BOOT_FAN_DUTY_FLASH_OFF] == 0x28, "Stock boot fan duty != 0x28")
    check(bytes(stock[AP_COMP_END:AP_SEG_END]) == bytes.fromhex("B0 B6 24 00 86 71"), "Stock AP trailer mismatch")
    check(struct.unpack_from("<I", stock, 0x00011008)[0] == 0x0041ED43, "Stock header 0x11008 mismatch")
    check(struct.unpack_from("<I", stock, 0x0001100C)[0] == 0x0024FDC3, "Stock header 0x1100C mismatch")
    check(struct.unpack_from("<I", stock, 0x000321CA)[0] == 0x0021ED43, "Stock header 0x321CA mismatch")

    d = zlib.decompressobj(wbits=-15)
    ap_raw = d.decompress(stock[AP_COMP_START:AP_COMP_END]) + d.flush()
    check(d.eof and len(d.unused_data) == 0 and len(ap_raw) == AP_UNPACKED_LEN, "Stock AP inflate mismatch")
    check(hashlib.sha256(ap_raw).hexdigest() == STOCK_AP_SHA256, "Stock AP SHA-256 mismatch")
    for key, (va, exp_b) in OLED_STRINGS.items():
        check(ap_raw[va - AP_RAM_BASE : va - AP_RAM_BASE + len(exp_b)] == exp_b, f"Missing OLED string {key}")

    tags = ["H1"]
    if include_stage_b:
        tags.append("int1080_sharp1440" if include_sharp_1440p else "int1080")
    if include_edid_dp:
        tags.append("edidDP")
    tags.append("asFix" if include_as_fix else "safe")
    out_filename = f"32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v5.0_{'_'.join(tags)}.bin"

    print("=" * 96)
    print(f"V5.0 CLEAN BUILD [{'WRITE' if write_bin else 'DRY-RUN (PURE IN-MEMORY, ZERO FILES WRITTEN)'}]: {out_filename}")
    print("=" * 96)

    cave_bytes, cave_labels, code_end_va = build_caves(
        include_stage_b=include_stage_b,
        include_sharp_1440p=include_sharp_1440p,
        include_das_osd_fix=include_das_osd_fix,
        include_oor_1440p=include_oor_1440p,
        include_as_fix=include_as_fix,
    )
    print(
        f"[OK] Code caves + RO LUT assembled: {len(cave_bytes)} B / {CAVE_CODE_LIMIT - CAVE_VA_START} B "
        f"(code: 0x{CAVE_VA_START:06X}..0x{code_end_va:06X}, end: 0x{CAVE_VA_START + len(cave_bytes):06X}, "
        f"{CAVE_CODE_LIMIT - CAVE_VA_START - len(cave_bytes)} B free)"
    )

    patched_fw = bytearray(stock)
    patched_ap = bytearray(ap_raw)

    # 2. UNCOMP base patches (TPC + ACL OTP only)
    for name, off, old, new in [
        ("TPC = OFF ([0x248710])",     0x00079790, b"\x01", b"\x00"),
        ("ACL OTP = OFF ([0x247F88])", 0x00079008, b"\x01", b"\x00"),
    ]:
        check(bytes(patched_fw[off : off + len(old)]) == old, f"Stock mismatch for {name}")
        patched_fw[off : off + len(new)] = new
    check(patched_fw[BOOT_FAN_DUTY_FLASH_OFF] == 0x28, "Boot fan duty mutated")

    # 3. DP-Only Dual Mode EDID (2560x1440@480 VT=1584 + 3840x1080@480 VT=1187; HDMI untouched!)
    if include_edid_dp:
        t_1440p = encode_displayid_type1(
            pclk_10khz=206807, flags=0x04,
            h_active=2560, h_blank=160, h_fp=8, h_sw=32, h_pol_pos=True,
            v_active=1440, v_blank=144, v_fp=45, v_sw=8, v_pol_pos=False,
        )
        t_3840x1080 = encode_displayid_type1(
            pclk_10khz=227904, flags=0x04,
            h_active=3840, h_blank=160, h_fp=8, h_sw=32, h_pol_pos=True,
            v_active=1080, v_blank=107, v_fp=45, v_sw=8, v_pol_pos=False,
        )
        patch_dp_dual_mode_edid(
            patched_fw, stock,
            [
                ("2560x1440@480 (DSC-safe VT=1584)", t_1440p,
                 {"h_active": 2560, "v_active": 1440, "h_total": 2720, "v_total": 1584, "pclk_mhz": 2068.07}),
                ("3840x1080@480 (VT=1187 T_act<=1897us)", t_3840x1080,
                 {"h_active": 3840, "v_active": 1080, "h_total": 4000, "v_total": 1187, "pclk_mhz": 2279.04}),
            ],
        )
    check(
        bytes(patched_fw[HDMI_DUAL_EDID_OFF : HDMI_DUAL_EDID_OFF + HDMI_DUAL_EDID_BLKS * 128])
        == stock[HDMI_DUAL_EDID_OFF : HDMI_DUAL_EDID_OFF + HDMI_DUAL_EDID_BLKS * 128],
        "HDMI 2.1 Dual Mode EDID unexpectedly mutated",
    )

    # 4. Direct AP & Hook patches
    ap_patches = [
        ("HDR enable = ON (@ 0x421728)",                  0x00421728, bytes.fromhex("20 60 88"),             bytes.fromhex("20 60 0C")),
        ("HDR Gray Weight = ON (@ 0x4216E0)",             0x004216E0, bytes.fromhex("18 01 07 E4 09 D2 6C"), bytes.fromhex("98 E1 18 E1 07 90 08")),
        ("Set_ACL2_Over = 0-frame/ACL2 Off (@ 0x42188B)", 0x0042188B, bytes.fromhex("20 61 20 98 E5"),       bytes.fromhex("20 60 0C 98 E4")),
        ("HDR Gamer 2 -> PPW 8 (@ 0x40FD24)",             0x0040FD24, bytes.fromhex("98 66"),                bytes.fromhex("98 68")),
        ("Color Strength = 100 (@ 0x424044)",             0x00424044, bytes.fromhex("F1 83 03 43"),          bytes.fromhex("C9 80 00 64")),
        ("Un-gray HDR OSD Cal 1 (@ 0x45913E)",            0x0045913E, bytes.fromhex("48 C2 01"),             bytes.fromhex("50 C0 00")),
        ("Un-gray HDR OSD Cal 2 p1 (@ 0x459177)",         0x00459177, bytes.fromhex("48 E2 01"),             bytes.fromhex("50 E0 00")),
        ("Un-gray HDR OSD Cal 2 p2 (@ 0x459184)",         0x00459184, bytes.fromhex("48 E2 01"),             bytes.fromhex("50 E0 00")),
        ("Hook OLED Init (0x438098)",                     0x00438098, bytes.fromhex("E7 FD 30 8A"),          enc_bg_jal(0x00438098, cave_labels["v5_hook_438098"])),
        ("Hook PicMode (0x425316)",                       0x00425316, bytes.fromhex("E7 FF 87 80"),          enc_bg_jal(0x00425316, cave_labels["v5_hook_425316"])),
        ("Hook SDR Cal2 PPW (0x4116C8)",                  0x004116C8, bytes.fromhex("D1 A8 0E DA"),          enc_bg_j(0x004116C8, cave_labels["v5_sdr_cal2_ppw"])),
        ("Hook HDR Cal2 PPW (0x40FD3A)",                  0x0040FD3A, bytes.fromhex("D0 A8 FE 22"),          enc_bg_j(0x0040FD3A, cave_labels["v5_hdr_cal2_ppw"])),
    ]
    if include_das_osd_fix:
        ap_patches.append(
            ("Hook Isolated DAS OSD Readout (0x46F59C)",  0x0046F59C, bytes.fromhex("E7 F6 33 AA"),          enc_bg_jal(0x0046F59C, cave_labels["v5_das_osd_check"]))
        )
    if include_oor_1440p:
        ap_patches.append(
            ("Hook Scoped 1440p480 OOR (0x470253)",       0x00470253, bytes.fromhex("E7 F6 56 C6"),          enc_bg_jal(0x00470253, cave_labels["v5_oor_1440p_helper"]))
        )
    if include_stage_b:
        ap_patches.append(
            ("Hook Unified Stage B win=0 (0x3DB992)",     0x003DB992, bytes.fromhex("E7 FF DD 04"),          enc_bg_jal(0x003DB992, cave_labels["v5_hsp_scaler_hook"]))
        )
    if include_as_fix:
        ap_patches.extend([
            ("Unlock Dual Mode Adaptive-Sync OSD (0x457D7D)",   0x00457D7D, bytes.fromhex("D0 60 F7 2A"), enc_bg_j(0x00457D7D, 0x00457C62)),
            ("Persist Dual Mode Adaptive-Sync OFF (0x433415)",  0x00433415, bytes.fromhex("E7 FF E3 5C"), enc_bt_j(0x00433415, 0x0043341F) + bytes.fromhex("80 01")),
            ("Fix Bug A: Live DP HPD on AS Toggle (0x4331CA)",  0x004331CA, bytes.fromhex("D0 60 05 DE"), enc_bg_j(0x004331CA, cave_labels["v5_as_live_hpd"])),
            ("Fix Bug B1: Main OSD AS Status (0x462760)",       0x00462760, bytes.fromhex("E7 F5 36 9E"), enc_bg_j(0x00462760, cave_labels["v5_as_osd1"])),
            ("Fix Bug B2: Quick OSD AS Status (0x44E9FC)",      0x0044E9FC, bytes.fromhex("E7 F7 B1 66"), enc_bg_j(0x0044E9FC, cave_labels["v5_as_osd2"])),
        ])

    occupied = [(va, va + len(new), nm) for nm, va, _, new in ap_patches]
    occupied.append((CAVE_VA_START, CAVE_VA_START + len(cave_bytes), "Code Caves + LUT"))
    occupied.sort()
    for i in range(len(occupied) - 1):
        check(occupied[i][1] <= occupied[i + 1][0], f"Overlap: {occupied[i][2]} vs {occupied[i+1][2]}")

    for name, va, old, new in ap_patches:
        off = va - AP_RAM_BASE
        check(bytes(patched_ap[off : off + len(old)]) == old, f"Mismatch for {name} @ 0x{va:06X}")
        patched_ap[off : off + len(new)] = new

    # Install cave bytes into pure-zero region
    cave_off = CAVE_VA_START - AP_RAM_BASE
    check(all(b == 0 for b in patched_ap[cave_off : cave_off + len(cave_bytes)]), "Cave target not pure zero")
    patched_ap[cave_off : cave_off + len(cave_bytes)] = cave_bytes

    # 5. Explicitly verify ALL preserved stock regions remain 100% bit-identical!
    check(
        bytes(patched_fw[HDR_UNCOMP_FLASH : HDR_UNCOMP_FLASH + HDR_UNCOMP_LEN])
        == stock[HDR_UNCOMP_FLASH : HDR_UNCOMP_FLASH + HDR_UNCOMP_LEN],
        "Stock UNCOMP HDR10 TMO table mutated",
    )
    hdr_ap_off = HDR_AP_TABLE_VA - AP_RAM_BASE
    check(
        bytes(patched_ap[hdr_ap_off : hdr_ap_off + HDR_AP_TABLE_LEN])
        == ap_raw[hdr_ap_off : hdr_ap_off + HDR_AP_TABLE_LEN],
        "Stock AP HDR10 TMO table mutated",
    )
    for label_chk, va_chk, sz_chk in [
        ("Stock HDR 0x3DD7F3", 0x003DD7F3, 8),
        ("Stock HDR 0x3F7568", 0x003F7568, 16),
        ("Stock 11bit 0x42F0AE", 0x0042F0AE, 8),
        ("Stock Cleaning 0x485C17", 0x00485C17, 4),
        ("Stock Cleaning 0x485D9E", 0x00485D9E, 4),
        ("Stock Sharpness 0x464843", 0x00464843, 8),
        ("Stock BlackStab 0x457D44", 0x00457D44, 8),
        ("Stock Shared DAS 0x420F71", 0x00420F71, 40),
        ("Stock Stage B win=1 0x3DBA20", 0x003DBA20, 4),
        ("Stock EDID Selector 0x4339E8", 0x004339E8, 4),
    ]:
        o = va_chk - AP_RAM_BASE
        check(bytes(patched_ap[o : o + sz_chk]) == ap_raw[o : o + sz_chk], f"{label_chk} mutated")
    print("[OK] All preserved stock regions verified bit-identical (HDR10 LUTs, 11bit, Cleaning, Sharpness, BlackStab, HDMI EDID, win=1).")

    # 6. Independent BA2 round-trip disassembly of EVERY patch and CFG path-sensitive stack check!
    for name, va, _, new in ap_patches:
        off, end = va - AP_RAM_BASE, va - AP_RAM_BASE + len(new)
        p, pva = off, va
        decoded = []
        while p < end:
            sz, mnem, _ = ba2_decode_one(patched_ap, p, pva)
            decoded.append(mnem)
            p += sz; pva += sz
        check(p == end, f"Disasm length mismatch for {name}")
        print(f"  [PATCH] 0x{va:06X} ({len(new):2d}B) {name:<48s} -> {'; '.join(decoded)}")

    allowed_ext = {
        VA_OLED_WRITE_BY_NAME, VA_OLED_INIT, VA_HDR_GRAY_WEIGHT,
        0x004116CC, 0x004118A3, 0x0040FD3E, 0x0040FCFE,
    }
    if include_das_osd_fix:
        allowed_ext.add(VA_OLED_READ_BY_NAME)
    if include_oor_1440p:
        allowed_ext.add(VA_GET_PANEL_MAX_HEIGHT)
    if include_stage_b:
        allowed_ext.update({
            VA_PQ_LOAD_SCALING_TABLE, VA_GET_DUAL_MODE_STATE,
            VA_HAL_SC_WRITE2BYTEMASK, VA_HAL_SC_WRITEBYTEMASK, VA_HAL_SC_READ2BYTE, VA_HAL_SC_READBYTE,
        })
    if include_as_fix:
        allowed_ext.update({
            0x00433285, 0x004331CE,
            VA_GET_ACTIVE_EDID_INFO, VA_OSD_MUTE_PREP, VA_GET_DISP_STATE, VA_PRE_HPD_HOOK, VA_HPD_RECONNECT,
            VA_IS_DUALMODE_CAPABLE, VA_GET_DUAL_MODE_STATE, VA_IS_AS_EXTENDED_CAP,
            0x00462695, 0x00462764, 0x0044E9BC, 0x0044EA00,
        })
    verify_cave_disassembly(patched_ap, len(cave_bytes), code_end_va, cave_labels, allowed_ext)
    print("[OK] Independent BA2 round-trip disassembly, CFG path-sensitive stack balance, dead-code & sentinel checks PASSED.")

    # 7. Compress with libdeflate -12 (pure in-memory pipe) & simulate bootloader inflate
    raw_def = compress_raw_deflate_libdeflate(bytes(patched_ap), libdeflate_exe)
    check(len(raw_def) <= AP_COMP_LEN, f"Compressed AP overflow: {len(raw_def)} > {AP_COMP_LEN}")
    pad_len = AP_COMP_LEN - len(raw_def)
    comp_slot = raw_def + (b"\x00" * pad_len)
    check(len(comp_slot) == AP_COMP_LEN, "Compressed slot length mismatch")

    d2 = zlib.decompressobj(wbits=-15)
    inflated = d2.decompress(comp_slot) + d2.flush()
    check(d2.eof and inflated == bytes(patched_ap) and len(d2.unused_data) == pad_len, "Inflate simulation failed")
    check(all(b == 0 for b in d2.unused_data), "Inflate padding non-zero")
    print(f"[OK] libdeflate -12: {len(raw_def):,} B <= {AP_COMP_LEN:,} B (zero-pad: {pad_len:,} B); bootloader inflate OK.")

    # 8. Reassemble & update CRCs (preserve exact stock length & trailers)
    patched_fw[AP_COMP_START:AP_COMP_END] = comp_slot
    struct.pack_into("<H", patched_fw, AP_COMP_END + 4, crc16_buypass(comp_slot))
    new_ap_crc = mstar_crc32(patched_fw[AP_SEG_START:AP_SEG_END])
    struct.pack_into("<I", patched_fw, AP_CRC_OFF, new_ap_crc)
    new_full_crc = mstar_crc32(patched_fw[:FULL_CRC_OFF])
    struct.pack_into(">I", patched_fw, FULL_CRC_OFF, new_full_crc)

    # 9. Final end-to-end verification
    final_bytes = bytes(patched_fw)
    check(len(final_bytes) == STOCK_FW_SIZE, "Final firmware size mismatch")
    check(mstar_crc32(final_bytes[AP_SEG_START:AP_SEG_END]) == new_ap_crc, "Final AP CRC-32 mismatch")
    check(mstar_crc32(final_bytes) == 0, "Final MStar CRC-32 residue non-zero")
    check(struct.unpack_from("<I", final_bytes, AP_COMP_END)[0] == AP_UNPACKED_LEN, "AP unpacked len trailer mutated")
    check(struct.unpack_from("<H", final_bytes, AP_COMP_END + 4)[0] == crc16_buypass(comp_slot), "AP CRC-16 mismatch")
    check(final_bytes[0x00000000:0x00011000] == stock[0x00000000:0x00011000], "Bootloader mutated")
    check(final_bytes[0x0024FDC3:FULL_CRC_OFF] == stock[0x0024FDC3:FULL_CRC_OFF], "Post-AP region mutated")
    bininfo_cnt = verify_bininfo_crc16(final_bytes)

    sha256_hex = hashlib.sha256(final_bytes).hexdigest()
    md5_hex = hashlib.md5(final_bytes).hexdigest()
    byte_sum = sum(final_bytes) & 0xFFFFFFFF

    print(f"[OK] BinInfo CRC-16 verified: {bininfo_cnt}/25 entries intact.")
    print(f"[OK] AP CRC-32: 0x{new_ap_crc:08X} | Full CRC-32: 0x{new_full_crc:08X} | Residue: 0x00000000")
    print(f"[OK] Byte sum:  0x{byte_sum:08X} | Size: {len(final_bytes):,} B (exact stock length)")
    print(f"[OK] SHA-256:   {sha256_hex}")
    print(f"[OK] MD5:       {md5_hex}")
    print("[OK] Cave labels:")
    for k, v in sorted(cave_labels.items(), key=lambda kv: kv[1]):
        print(f"       0x{v:06X}  {k}")

    if write_bin:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        out_path = args.out_dir / out_filename
        out_path.write_bytes(final_bytes)
        check(hashlib.sha256(out_path.read_bytes()).hexdigest() == sha256_hex, "Post-write disk hash mismatch")
        print(f"[WRITTEN] {out_path}")
    else:
        print("[DRY-RUN] ZERO files written to disk. Re-run with --write to emit .bin.")


if __name__ == "__main__":
    main()

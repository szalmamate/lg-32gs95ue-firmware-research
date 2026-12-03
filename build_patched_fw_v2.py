#!/usr/bin/env python3
"""
Offline builder & exhaustive self-verifier for LG 32GS95UE MT9810 V3.9.0 (v2)

Generates TWO verified firmware images in the output directory (--out-dir):
  1. 32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageA.bin
     - Stage A only (zero scaler changes — safe fallback)
  2. 32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageAB_integer.bin
     - Stage A + Stage B (1080p480 2x2 nearest-neighbor horizontal integer scaling)

Strictly offline / read-only with respect to hardware. Never modifies the stock .bin.
"""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import shutil
import struct
import subprocess
import tempfile
import zlib
from typing import Callable

DEFAULT_STOCK_NAME = "32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin"


def resolve_libdeflate(explicit_path: pathlib.Path | None) -> pathlib.Path:
    """Resolve the libdeflate-gzip executable from --libdeflate or PATH."""
    if explicit_path is not None:
        if not explicit_path.is_file():
            raise FileNotFoundError(f"Specified --libdeflate executable not found: {explicit_path}")
        return explicit_path
    found = shutil.which("libdeflate-gzip") or shutil.which("libdeflate-gzip.exe")
    if found:
        return pathlib.Path(found)
    raise FileNotFoundError(
        "Could not locate 'libdeflate-gzip' on PATH. "
        "Install libdeflate (e.g. conda/winget/apt/brew) or pass --libdeflate <path>."
    )

# Firmware layout constants
STOCK_FW_SIZE = 11_144_468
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

# Free cave region inside unpacked AP (verified 2,688 pure-zero bytes before sentinel)
CAVE_VA_START = 0x00563588
CAVE_VA_LIMIT = 0x00564008                 # Exclusive; sentinel DD CC BB AA sits at 0x00564008
CAVE_SENTINEL_VA = 0x00564008
CAVE_SENTINEL_BYTES = bytes.fromhex("DD CC BB AA")

# Known firmware routine & string VAs
VA_OLED_WRITE_BY_NAME = 0x00420FCE
VA_OLED_INIT = 0x004218DD
VA_HDR_GRAY_WEIGHT = 0x004216D6
VA_SET_CLEANING_TOAST = 0x00410883
VA_GET_CLEANING_TOAST = 0x0041088D
VA_PQ_LOAD_SCALING_TABLE = 0x003DA814
VA_HAL_SC_WRITE2BYTEMASK = 0x003C4976
VA_HAL_SC_WRITEBYTEMASK = 0x003C47E3
VA_HAL_SC_READ2BYTE = 0x003C3E2C

OLED_STRINGS = {
    "CPC":  (0x0055F84A, b"CPC enable\x00"),
    "CBC":  (0x0055FAF3, b"CBC enable\x00"),
    "LEA":  (0x0055F90A, b"LEA refresh enable\x00"),
    "ACL":  (0x0055F8F8, b"Pattern\x00"),
    "ACL2": (0x0055FA94, b"Frame delay & ACL2\x00"),
    "OVER": (0x0055FAFE, b"ACL Over\x00"),
}

# ==============================================================================
# Checksums & Compression (verified against stock firmware)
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


def compress_raw_deflate_libdeflate(payload: bytes, libdeflate_exe: pathlib.Path) -> bytes:
    if not libdeflate_exe.is_file():
        raise FileNotFoundError(f"Missing {libdeflate_exe}")
    with tempfile.TemporaryDirectory() as td:
        in_p = pathlib.Path(td) / "ap.bin"
        in_p.write_bytes(payload)
        proc = subprocess.run(
            [str(libdeflate_exe), "-12", "-c", str(in_p)],
            capture_output=True,
            check=True,
        )
        return strip_gzip_to_raw_deflate(proc.stdout)


def verify_bininfo_crc16(img: bytes | bytearray) -> int:
    assert img[0x00033080:0x00033083] == b"TEL"
    pos = 0x0003308E
    count = 0
    while pos + 11 <= len(img):
        bid, off, sz, _ = struct.unpack_from(">HIIB", img, pos)
        if bid == 0xF000 or (bid == 0 and off == 0):
            break
        exp = struct.unpack_from(">H", img, off + sz - 2)[0]
        got = crc16_buypass(img[off : off + sz - 2])
        if got != exp:
            raise AssertionError(f"BinInfo 0x{bid:04X} CRC-16 mismatch: got 0x{got:04X}, exp 0x{exp:04X}")
        count += 1
        pos += 11
    assert count == 25, f"Expected 25 BinInfo entries, got {count}"
    return count


# ==============================================================================
# Bit-Exact BA2 Two-Pass Assembler (Verified Against Stock Compiler Bytes)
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
    """Split a 32-bit address into (hi16, signed_lo16) such that (hi16 << 16) + signed_lo16 == addr."""
    lo = addr & 0xFFFF
    if lo >= 0x8000:
        hi = ((addr >> 16) + 1) & 0xFFFF
        simm = lo - 0x10000
    else:
        hi = (addr >> 16) & 0xFFFF
        simm = lo
    assert ((hi << 16) + simm) & 0xFFFFFFFF == (addr & 0xFFFFFFFF)
    return hi, simm


def enc_bg_jal(pc: int, target: int) -> bytes:
    disp = target - pc
    _chk_signed(disp, 25, "bg.jal disp25")
    w = (0x39 << 26) | ((disp << 1) & 0x03FFFFFF) | 0
    return _be32(w)


def enc_bg_j(pc: int, target: int) -> bytes:
    disp = target - pc
    _chk_signed(disp, 25, "bg.j disp25")
    w = (0x39 << 26) | ((disp << 1) & 0x03FFFFFF) | 1
    return _be32(w)


class BA2Asm:
    """Two-pass BA2 assembler using ONLY encodings verified bit-for-bit against stock AP."""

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
        if isinstance(tgt, int):
            return tgt
        if tgt not in labels:
            raise KeyError(f"Unknown label: {tgt}")
        return labels[tgt]

    # --- 16-bit bt.* ---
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
            t = self._resolve(target, L)
            disp = _chk_signed(t - pc, 10, "bt.j disp10")
            return _be16((0x24 << 10) | disp)
        self._emit(2, fn, f"bt.j {target}")

    def bt_ret(self) -> None:
        self._emit(2, lambda pc, L: _be16(0x8529), "bt.jr r9")

    # --- 24-bit bn.* ---
    def bn_sw(self, rd: int, off: int, ra: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        if off % 4 != 0 or not (0 <= off <= 252):
            raise ValueError(f"bn.sw invalid offset {off}")
        w = (0x03 << 18) | (rd << 13) | (ra << 8) | (off & 0xFC) | 0
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.sw r{rd}, 0x{off:02X}(r{ra})")

    def bn_lwz(self, rd: int, off: int, ra: int) -> None:
        _chk_reg(rd); _chk_reg(ra)
        if off % 4 != 0 or not (0 <= off <= 252):
            raise ValueError(f"bn.lwz invalid offset {off}")
        w = (0x03 << 18) | (rd << 13) | (ra << 8) | (off & 0xFC) | 2
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.lwz r{rd}, 0x{off:02X}(r{ra})")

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

    def bn_and(self, rd: int, ra: int, rb: int) -> None:
        _chk_reg(rd); _chk_reg(ra); _chk_reg(rb)
        w = (0x11 << 18) | (rd << 13) | (ra << 8) | (rb << 3) | 4
        self._emit(3, lambda pc, L, w=w: _be24(w), f"bn.and r{rd}, r{ra}, r{rb}")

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
        if simm16 % 4 != 0:
            raise ValueError(f"bg.lwz offset must be multiple of 4: {simm16}")
        imm = _chk_signed(simm16, 16, "bg.lwz simm16")
        w = (0x3B << 26) | (rd << 21) | (ra << 16) | (imm & 0xFFFC) | 2
        self._emit(4, lambda pc, L, w=w: _be32(w), f"bg.lwz r{rd}, {simm16}(r{ra})")

    def bg_jal(self, target: int | str) -> None:
        def fn(pc: int, L: dict[str, int]) -> bytes:
            return enc_bg_jal(pc, self._resolve(target, L))
        self._emit(4, fn, f"bg.jal {target}")

    def bg_j(self, target: int | str) -> None:
        def fn(pc: int, L: dict[str, int]) -> bytes:
            return enc_bg_j(pc, self._resolve(target, L))
        self._emit(4, fn, f"bg.j {target}")

    def bg_beqi(self, ra: int, simm5: int, target: int | str) -> None:
        _chk_reg(ra)
        # Enforce strict 5-bit signed immediate (-16..+15) so v1's 19 -> -13 bug can NEVER happen!
        imm = _chk_signed(simm5, 5, "bg.beqi simm5")
        def fn(pc: int, L: dict[str, int]) -> bytes:
            t = self._resolve(target, L)
            disp = _chk_signed(t - pc, 13, "bg.beqi disp13")
            w = (0x34 << 26) | (ra << 21) | (imm << 16) | (disp << 3) | 2
            return _be32(w)
        self._emit(4, fn, f"bg.beqi r{ra}, {simm5}, {target}")

    def bg_bnei(self, ra: int, simm5: int, target: int | str) -> None:
        _chk_reg(ra)
        imm = _chk_signed(simm5, 5, "bg.bnei simm5")
        def fn(pc: int, L: dict[str, int]) -> bytes:
            t = self._resolve(target, L)
            disp = _chk_signed(t - pc, 13, "bg.bnei disp13")
            w = (0x34 << 26) | (ra << 21) | (imm << 16) | (disp << 3) | 6
            return _be32(w)
        self._emit(4, fn, f"bg.bnei r{ra}, {simm5}, {target}")

    def bg_beq(self, ra: int, rb: int, target: int | str) -> None:
        _chk_reg(ra); _chk_reg(rb)
        def fn(pc: int, L: dict[str, int]) -> bytes:
            t = self._resolve(target, L)
            disp = _chk_signed(t - pc, 13, "bg.beq disp13")
            w = (0x35 << 26) | (ra << 21) | (rb << 16) | (disp << 3) | 2
            return _be32(w)
        self._emit(4, fn, f"bg.beq r{ra}, r{rb}, {target}")

    def bg_bne(self, ra: int, rb: int, target: int | str) -> None:
        _chk_reg(ra); _chk_reg(rb)
        def fn(pc: int, L: dict[str, int]) -> bytes:
            t = self._resolve(target, L)
            disp = _chk_signed(t - pc, 13, "bg.bne disp13")
            w = (0x35 << 26) | (ra << 21) | (rb << 16) | (disp << 3) | 6
            return _be32(w)
        self._emit(4, fn, f"bg.bne r{ra}, r{rb}, {target}")

    # --- Convenience macro for loading a 32-bit address ---
    def load_addr(self, rd: int, addr: int) -> None:
        hi, simm = split_hi_simm16(addr)
        self.bg_movhi(rd, hi)
        if simm != 0:
            self.bg_addi(rd, rd, simm)

    def assemble(self) -> tuple[bytes, dict[str, int]]:
        out = bytearray()
        pc = self.base_va
        for size, fn, desc in self.items:
            raw = fn(pc, self.labels)
            assert len(raw) == size, f"Encoding size mismatch for {desc}: {len(raw)} != {size}"
            out.extend(raw)
            pc += size
        return bytes(out), dict(self.labels)


# ==============================================================================
# Independent BA2 Exact Disassembler & Static Safety Verifier
# ==============================================================================

def _sxt(v: int, bits: int) -> int:
    return v - (1 << bits) if (v & (1 << (bits - 1))) else v


def ba2_decode_one(buf: bytes | bytearray, off: int, va: int) -> tuple[int, str, dict]:
    """Independently decode one BA2 instruction from raw bytes (exact opcode/disp math)."""
    b0 = buf[off]
    op = b0 >> 2
    info: dict = {"va": va, "op": op}

    # 16-bit bt.* (0x20..0x2F)
    if 0x20 <= op <= 0x2F:
        w = struct.unpack_from(">H", buf, off)[0]
        if w == 0x8529:
            info["kind"] = "ret"
            return 2, "bt.jr r9", info
        if op == 0x22:
            rd, ra = (w >> 5) & 0x1F, w & 0x1F
            return 2, f"bt.mov r{rd}, r{ra}", info
        if op == 0x23:
            rd, ra = (w >> 5) & 0x1F, w & 0x1F
            return 2, f"bt.add r{rd}, r{ra}", info
        if op == 0x24:
            disp = _sxt(w & 0x3FF, 10)
            info["kind"] = "j"; info["target"] = va + disp
            return 2, f"bt.j 0x{va + disp:06X} (disp={disp:+d})", info
        if op == 0x26:
            rd, imm = (w >> 5) & 0x1F, _sxt(w & 0x1F, 5)
            return 2, f"bt.movi r{rd}, {imm}", info
        if op == 0x27:
            rd, imm = (w >> 5) & 0x1F, _sxt(w & 0x1F, 5)
            info["sp_delta"] = imm if rd == 1 else 0
            return 2, f"bt.addi r{rd}, {imm}", info
        raise ValueError(f"Unsupported 16-bit op 0x{op:02X} (0x{w:04X}) at 0x{va:06X}")

    # 24-bit bn.* (0x00..0x1F)
    if op <= 0x1F:
        w = (buf[off] << 16) | (buf[off + 1] << 8) | buf[off + 2]
        rd = (w >> 13) & 0x1F
        ra = (w >> 8) & 0x1F
        imm8 = w & 0xFF
        if op == 0x03:
            sub = w & 3
            off_b = w & 0xFC
            if sub == 0:
                return 3, f"bn.sw r{rd}, 0x{off_b:02X}(r{ra})", info
            if sub == 2:
                return 3, f"bn.lwz r{rd}, 0x{off_b:02X}(r{ra})", info
            raise ValueError(f"Unexpected bn.03 sub={sub} at 0x{va:06X}")
        if op == 0x06:
            return 3, f"bn.sb 0x{imm8:02X}(r{ra}), r{rd}", info
        if op == 0x07:
            simm = _sxt(imm8, 8)
            info["sp_delta"] = simm if (rd == 1 and ra == 1) else 0
            return 3, f"bn.addi r{rd}, r{ra}, {simm}", info
        if op == 0x08:
            # bn.br20 (e.g. 20 60 0C unconditional fallthrough patch)
            return 3, f"bn.br20 (r{rd}, r{ra}, 0x{imm8:02X})", info
        if op == 0x11:
            rb = (w >> 3) & 0x1F
            sub = w & 7
            if sub == 4:
                return 3, f"bn.and r{rd}, r{ra}, r{rb}", info
            if sub == 5:
                return 3, f"bn.or r{rd}, r{ra}, r{rb}", info
            raise ValueError(f"Unexpected bn.11 sub={sub} at 0x{va:06X}")
        if op == 0x14:
            return 3, f"bn.ori r{rd}, r{ra}, 0x{imm8:02X}", info
        if op == 0x15:
            return 3, f"bn.andi r{rd}, r{ra}, 0x{imm8:02X}", info
        raise ValueError(f"Unsupported 24-bit op 0x{op:02X} (0x{w:06X}) at 0x{va:06X}")

    # 32-bit bg.* (0x30..0x3F)
    w = struct.unpack_from(">I", buf, off)[0]
    rd = (w >> 21) & 0x1F
    ra = (w >> 16) & 0x1F
    imm16 = w & 0xFFFF
    if op == 0x30 and (w & 1) == 1:
        hi16 = (w >> 5) & 0xFFFF
        return 4, f"bg.movhi r{rd}, 0x{hi16:04X}", info
    if op == 0x32:
        return 4, f"bg.ori r{rd}, r{ra}, 0x{imm16:04X}", info
    if op == 0x34:
        simm5 = _sxt(ra, 5)
        disp = _sxt((w >> 3) & 0x1FFF, 13)
        sub = w & 7
        mnem = {2: "bg.beqi", 6: "bg.bnei"}.get(sub)
        if not mnem:
            raise ValueError(f"Unexpected bg.34 sub={sub} at 0x{va:06X}")
        info["kind"] = mnem; info["simm5"] = simm5; info["target"] = va + disp
        return 4, f"{mnem} r{rd}, {simm5}, 0x{va + disp:06X} (disp={disp:+d})", info
    if op == 0x35:
        rb = ra
        disp = _sxt((w >> 3) & 0x1FFF, 13)
        sub = w & 7
        mnem = {2: "bg.beq", 6: "bg.bne"}.get(sub)
        if not mnem:
            raise ValueError(f"Unexpected bg.35 sub={sub} at 0x{va:06X}")
        info["kind"] = mnem; info["target"] = va + disp
        return 4, f"{mnem} r{rd}, r{rb}, 0x{va + disp:06X} (disp={disp:+d})", info
    if op == 0x39:
        disp = _sxt((w >> 1) & 0x1FFFFFF, 25)
        is_j = w & 1
        mnem = "bg.j" if is_j else "bg.jal"
        info["kind"] = mnem; info["target"] = va + disp
        return 4, f"{mnem} 0x{va + disp:06X} (disp={disp:+d})", info
    if op == 0x3B and (w & 3) == 2:
        simm = _sxt(imm16 & 0xFFFC, 16)
        return 4, f"bg.lwz r{rd}, {simm}(r{ra})", info
    if op == 0x3F:
        simm = _sxt(imm16, 16)
        info["sp_delta"] = simm if (rd == 1 and ra == 1) else 0
        return 4, f"bg.addi r{rd}, r{ra}, {simm}", info
    raise ValueError(f"Unsupported 32-bit op 0x{op:02X} (0x{w:08X}) at 0x{va:06X}")


# ==============================================================================
# Code Cave Builders (Stage A and Stage B)
# ==============================================================================

def build_caves(include_stage_b: bool) -> tuple[bytes, dict[str, int]]:
    asm = BA2Asm(CAVE_VA_START)

    # ------------------------------------------------------------------
    # STAGE A.1: v2_oled_apply()
    # Writes all 6 OLED T-CON settings via OLED_WriteByName(name, &val, 1)
    # ------------------------------------------------------------------
    asm.label("v2_oled_apply")
    asm.bt_addi(1, -12)
    asm.bn_sw(9, 0x08, 1)

    oled_writes = [
        ("CPC",  0),  # CPC enable = 0 (OFF)
        ("CBC",  0),  # CBC enable = 0 (OFF)
        ("LEA",  1),  # LEA refresh enable = 1 (ACTIVE-LOW OFF!)
        ("ACL",  0),  # Pattern / ACL enable = 0 (OFF)
        ("ACL2", 4),  # Frame delay & ACL2 = 0x04 (0-frame + ACL2 Disable)
        ("OVER", 0),  # ACL Over = 0x00 (Half Black)
    ]
    for key, val in oled_writes:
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

    # ------------------------------------------------------------------
    # STAGE A.2: v2_hook_438098() — Boot OLED init hook (0x438098)
    # ------------------------------------------------------------------
    asm.label("v2_hook_438098")
    asm.bt_addi(1, -8)
    asm.bn_sw(9, 0x04, 1)
    asm.bg_jal(VA_OLED_INIT)
    asm.bg_jal("v2_oled_apply")
    asm.bt_movi(3, 1)
    asm.bn_lwz(9, 0x04, 1)
    asm.bt_addi(1, 8)
    asm.bt_ret()

    # ------------------------------------------------------------------
    # STAGE A.3: v2_hook_425316(pic_mode) — Unified SDR+HDR PicMode hook (0x425316)
    # ------------------------------------------------------------------
    asm.label("v2_hook_425316")
    asm.bt_addi(1, -8)
    asm.bn_sw(9, 0x04, 1)
    asm.bn_sw(10, 0x00, 1)
    asm.bg_jal(VA_HDR_GRAY_WEIGHT)
    asm.bt_mov(10, 3)         # preserve return value of 0x4216D6
    asm.bg_jal("v2_oled_apply")
    asm.bt_mov(3, 10)
    asm.bn_lwz(10, 0x00, 1)
    asm.bn_lwz(9, 0x04, 1)
    asm.bt_addi(1, 8)
    asm.bt_ret()

    # ------------------------------------------------------------------
    # STAGE A.4: v2_sdr_cal2_ppw — Hook @ 0x4116C8 (SDR Mode 8 or 19 -> PPW 8)
    # Fixes v1's 5-bit signed immediate bug (19 != -13)!
    # r7 is dead on both exit paths (0x4118A3 sets r7=8; 0x4116CC sets r7=9).
    # ------------------------------------------------------------------
    asm.label("v2_sdr_cal2_ppw")
    asm.bg_beqi(13, 8, "v2_sdr_ppw_match")
    asm.bn_ori(7, 0, 19)
    asm.bg_beq(13, 7, "v2_sdr_ppw_match")
    asm.bg_j(0x004116CC)
    asm.label("v2_sdr_ppw_match")
    asm.bg_j(0x004118A3)

    # ------------------------------------------------------------------
    # STAGE A.5: v2_hdr_cal2_ppw — Hook @ 0x40FD3A (HDR Mode 8 or 19 -> PPW 8)
    # r3=8 already set at 0x40FD38; r7 is caller-saved dead before RET.
    # ------------------------------------------------------------------
    asm.label("v2_hdr_cal2_ppw")
    asm.bg_beqi(5, 8, "v2_hdr_ppw_match")
    asm.bn_ori(7, 0, 19)
    asm.bg_beq(5, 7, "v2_hdr_ppw_match")
    asm.bg_j(0x0040FD3E)
    asm.label("v2_hdr_ppw_match")
    asm.bg_j(0x0040FCFE)

    # ------------------------------------------------------------------
    # STAGE A.6: v2_filter_cleaning_toast — Hooks @ 0x485C17 & 0x485D9E
    # Silences ONLY Image(4) & Pixel(8) Cleaning COMPLETED toasts while
    # preserving cleaning execution, EEPROM counter (0x4124F4), wake check
    # (0x437A80), and in-progress/warning toasts (1..3, 5..7).
    # ------------------------------------------------------------------
    asm.label("v2_filter_cleaning_toast")
    asm.bt_addi(1, -4)
    asm.bn_sw(9, 0x00, 1)
    asm.bg_jal(VA_GET_CLEANING_TOAST)
    asm.bg_beqi(3, 4, "v2_toast_clear")
    asm.bg_beqi(3, 8, "v2_toast_clear")
    asm.bt_j("v2_toast_ret")
    asm.label("v2_toast_clear")
    asm.bt_movi(3, 0)
    asm.bg_jal(VA_SET_CLEANING_TOAST)
    asm.bt_movi(3, 0)
    asm.label("v2_toast_ret")
    asm.bn_lwz(9, 0x00, 1)
    asm.bt_addi(1, 4)
    asm.bt_ret()

    # ------------------------------------------------------------------
    # STAGE B (ONLY in v2_stageAB_integer.bin):
    # 1080p480 2x2 Nearest-Neighbor Horizontal Integer Scaling
    # Hooks @ 0x3DB992 (win=0, HSP) & 0x3DBA20 (win=1, HSP)
    # Strictly gated on u16In == 1920 (0x0780) && u16Out == 3840 (0x0F00).
    # ------------------------------------------------------------------
    if include_stage_b:
        # Helper 1: v2_poll_82
        # Input: r11 = bank_80 + riu_offset (0x23800080+r14 or 0x81800080+r14)
        # Polls (Read2Byte(r11 + 2) & 0x0100) == 0 with 64-iteration safety limit.
        # Clobbers: r3..r7, r12.
        asm.label("v2_poll_82")
        asm.bt_addi(1, -4)
        asm.bn_sw(9, 0x00, 1)
        asm.bn_ori(12, 0, 64)
        asm.label("v2_poll_loop")
        asm.bn_addi(3, 11, 2)
        asm.bg_jal(VA_HAL_SC_READ2BYTE)
        asm.bg_ori(6, 0, 0x0100)
        asm.bn_and(3, 3, 6)
        asm.bg_beqi(3, 0, "v2_poll_done")
        asm.bt_addi(12, -1)
        asm.bg_bnei(12, 0, "v2_poll_loop")
        asm.label("v2_poll_done")
        asm.bn_lwz(9, 0x00, 1)
        asm.bt_addi(1, 4)
        asm.bt_ret()

        # Helper 2: v2_bk23_write_nn
        # Input: r4 = 9-bit SRAM address (0x080|ph, 0x180|ph, or 0x040|ph)
        #        r11 = 0x23800080 + riu_offset
        # Writes 4-tap sign-mag (9,11,11,9) [0, 256, 0, 0] = 00 00 02 00 00
        # (reg 0x86=0x0000, reg 0x88=0x0002, reg 0x8A=0x00) and strobes 0x82.
        asm.label("v2_bk23_write_nn")
        asm.bt_addi(1, -8)
        asm.bn_sw(9, 0x04, 1)
        asm.bn_sw(4, 0x00, 1)
        asm.bg_jal("v2_poll_82")
        # 0x84 = addr (mask 0x01FF)
        asm.bn_addi(3, 11, 4)
        asm.bn_lwz(4, 0x00, 1)
        asm.bg_ori(5, 0, 0x01FF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # 0x86 = 0x0000 (mask 0xFFFF)
        asm.bn_addi(3, 11, 6)
        asm.bt_movi(4, 0)
        asm.bg_ori(5, 0, 0xFFFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # 0x88 = 0x0002 (c1 = 256 << 9 = bit 17 = bit 1 of 0x88; mask 0xFFFF)
        asm.bn_addi(3, 11, 8)
        asm.bt_movi(4, 2)
        asm.bg_ori(5, 0, 0xFFFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # 0x8A = 0x00 (mask 0x00FF)
        asm.bn_addi(3, 11, 10)
        asm.bt_movi(4, 0)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # 0x82 strobe = 0x0100 (mask 0x0100)
        asm.bn_addi(3, 11, 2)
        asm.bg_ori(4, 0, 0x0100)
        asm.bg_ori(5, 0, 0x0100)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        asm.bn_lwz(9, 0x04, 1)
        asm.bt_addi(1, 8)
        asm.bt_ret()

        # Main Stage B Hook: v2_hsp_integer_hook(win, eScaleType=2, ..., u16In, [sp+0]=u16Out)
        asm.label("v2_hsp_integer_hook")
        asm.bn_addi(1, 1, -32)
        asm.bn_sw(9, 0x1C, 1)
        asm.bn_sw(10, 0x18, 1)
        asm.bn_sw(11, 0x14, 1)
        asm.bn_sw(12, 0x10, 1)
        asm.bn_sw(13, 0x0C, 1)
        asm.bn_sw(14, 0x08, 1)
        asm.bn_sw(15, 0x04, 1)
        asm.bt_mov(10, 3)         # r10 = win (0 or 1)
        asm.bt_mov(11, 8)         # r11 = u16In
        asm.bn_lwz(12, 0x20, 1)   # r12 = u16Out (caller's 0x00(sp))
        asm.bn_sw(12, 0x00, 1)    # forward u16Out to stock 0x3DA814
        asm.bg_jal(VA_PQ_LOAD_SCALING_TABLE)
        asm.bt_mov(13, 3)         # r13 = stock return value

        # Strict gate: ONLY activate when u16In == 1920 AND u16Out == 3840
        asm.bg_ori(7, 0, 0x0780)  # 1920
        asm.bg_bne(11, 7, "v2_hsp_done")
        asm.bg_ori(7, 0, 0x0F00)  # 3840
        asm.bg_bne(12, 7, "v2_hsp_done")

        # Load current pipe's riu_offset from *(u32*)0x0022E54C
        hi_riu, lo_riu = split_hi_simm16(0x0022E54C)
        asm.bg_movhi(7, hi_riu)
        asm.bg_lwz(14, lo_riu, 7)

        # ---- PART 1: SC_BK23 (4-tap Y_SRAM2 both banks + C_SRAM2) ----
        asm.bg_movhi(11, 0x2380)
        asm.bn_ori(11, 11, 0x80)
        asm.bt_add(11, 14)        # r11 = 0x23800080 + riu_offset

        # Temporarily set BK23_16 (win=0) or BK23_56 (win=1) low byte = 0x03 (bilinear during SRAM load)
        asm.bn_addi(3, 11, -106)  # 0x23800016 + r14
        asm.bg_beqi(10, 0, "v2_bk23_pre_w")
        asm.bn_addi(3, 11, -42)   # 0x23800056 + r14
        asm.label("v2_bk23_pre_w")
        asm.bt_movi(4, 3)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Enable SC_BK23 Y SRAM write: 0x23800082 = 1 (mask 1)
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 1)
        asm.bt_movi(5, 1)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Write BOTH Y_SRAM2 ping-pong banks (0x080..0x0FF & 0x180..0x1FF) -> 100% immune to [0x569C00] toggle!
        asm.bt_movi(15, 0)
        asm.label("v2_bk23_y_loop")
        asm.bn_ori(4, 15, 0x80)
        asm.bg_jal("v2_bk23_write_nn")
        asm.bg_ori(4, 15, 0x0180)
        asm.bg_jal("v2_bk23_write_nn")
        asm.bt_addi(15, 1)
        asm.bn_ori(7, 0, 128)
        asm.bg_bne(15, 7, "v2_bk23_y_loop")

        # Disable SC_BK23 Y SRAM write: 0x23800082 = 0 (mask 0xFF)
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Enable SC_BK23 C SRAM write: 0x23800082 = 2 (mask 2)
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 2)
        asm.bt_movi(5, 2)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Write C_SRAM2 (0x040..0x07F, 64 phases)
        asm.bt_movi(15, 0)
        asm.label("v2_bk23_c_loop")
        asm.bn_ori(4, 15, 0x40)
        asm.bg_jal("v2_bk23_write_nn")
        asm.bt_addi(15, 1)
        asm.bn_ori(7, 0, 64)
        asm.bg_bne(15, 7, "v2_bk23_c_loop")

        # Disable SC_BK23 C SRAM write: 0x23800082 = 0 (mask 0xFF)
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Switch SC_BK23_16 (win=0) or SC_BK23_56 (win=1) low byte -> 0xC4 (4-tap Y_SRAM2 + 4-tap C_SRAM2)
        asm.bn_addi(3, 11, -106)
        asm.bg_beqi(10, 0, "v2_bk23_post_w")
        asm.bn_addi(3, 11, -42)
        asm.label("v2_bk23_post_w")
        asm.bn_ori(4, 0, 0xC4)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # ---- PART 2: SC_BK81 (10-tap Y_SRAM_2 + 4-tap C_SRAM_2) ----
        asm.bg_movhi(11, 0x8180)
        asm.bn_ori(11, 11, 0x80)
        asm.bt_add(11, 14)        # r11 = 0x81800080 + riu_offset

        # Temporarily set SC_BK81_16 low byte = 0x03 (bilinear during SRAM load)
        asm.bn_addi(3, 11, -106)  # 0x81800016 + r14
        asm.bt_movi(4, 3)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Enable SC_BK81 Y SRAM write: 0x81800082 = 1 (mask 1)
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 1)
        asm.bt_movi(5, 1)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Write SC_BK81 HSP Y_SRAM_2 (0x100..0x180, 129 phases):
        #   ph 0..127: Tap 4 = 1024 -> 0x8180008A = 0x8000, 0x81800092 = 0x0000
        #   ph 128:    Tap 5 = 1024 -> 0x8180008A = 0x0000, 0x81800092 = 0x1000
        #   all other coef regs (0x86, 0x88, 0x94, 0x9A, 0x9C) = 0
        asm.bt_movi(15, 0)
        asm.label("v2_bk81_y_loop")
        asm.bg_jal("v2_poll_82")
        # 0x84 = 0x100 | r15 (mask 0x01FF)
        asm.bn_addi(3, 11, 4)
        asm.bg_ori(4, 15, 0x0100)
        asm.bg_ori(5, 0, 0x01FF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # Clear 0x86, 0x88, 0x94, 0x9A (mask 0xFFFF) & 0x9C (mask 0x0F)
        for off_reg, mask_val in [(6, 0xFFFF), (8, 0xFFFF), (20, 0xFFFF), (26, 0xFFFF), (28, 0x000F)]:
            asm.bn_addi(3, 11, off_reg)
            asm.bt_movi(4, 0)
            if mask_val <= 15:
                asm.bt_movi(5, mask_val)
            else:
                asm.bg_ori(5, 0, mask_val)
            asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # 0x8A = (0x8000 if r15 != 128 else 0x0000)
        asm.bn_ori(7, 0, 128)
        asm.bg_ori(4, 0, 0x8000)
        asm.bg_bne(15, 7, "v2_bk81_w8a")
        asm.bt_movi(4, 0)
        asm.label("v2_bk81_w8a")
        asm.bn_addi(3, 11, 10)
        asm.bg_ori(5, 0, 0xFFFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # 0x92 = (0x0000 if r15 != 128 else 0x1000)
        asm.bn_ori(7, 0, 128)
        asm.bt_movi(4, 0)
        asm.bg_bne(15, 7, "v2_bk81_w92")
        asm.bg_ori(4, 0, 0x1000)
        asm.label("v2_bk81_w92")
        asm.bn_addi(3, 11, 18)
        asm.bg_ori(5, 0, 0xFFFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # Strobe 0x82 = 0x0100 (mask 0x0100)
        asm.bn_addi(3, 11, 2)
        asm.bg_ori(4, 0, 0x0100)
        asm.bg_ori(5, 0, 0x0100)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        asm.bt_addi(15, 1)
        asm.bn_ori(7, 0, 129)
        asm.bg_bne(15, 7, "v2_bk81_y_loop")

        # Disable SC_BK81 Y SRAM write: 0x81800082 = 0 (mask 0xFF)
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Enable SC_BK81 C SRAM write: 0x81800082 = 2 (mask 2)
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 2)
        asm.bt_movi(5, 2)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Write SC_BK81 HSP C_SRAM_2 (0x41..0x81, 65 phases):
        #   ph 0..63: Tap 1 = 256 -> 0x81800088 = 0x0002
        #   ph 64:    Tap 2 = 256 -> 0x81800088 = 0x1000
        asm.bt_movi(15, 0)
        asm.label("v2_bk81_c_loop")
        asm.bg_jal("v2_poll_82")
        # 0x84 = r15 + 0x41 (mask 0xFF)
        asm.bn_addi(3, 11, 4)
        asm.bn_addi(4, 15, 65)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # 0x86 = 0x0000 (mask 0xFFFF)
        asm.bn_addi(3, 11, 6)
        asm.bt_movi(4, 0)
        asm.bg_ori(5, 0, 0xFFFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # 0x88 = (0x0002 if r15 != 64 else 0x1000) (mask 0xFFFF)
        asm.bn_ori(7, 0, 64)
        asm.bt_movi(4, 2)
        asm.bg_bne(15, 7, "v2_bk81_cw88")
        asm.bg_ori(4, 0, 0x1000)
        asm.label("v2_bk81_cw88")
        asm.bn_addi(3, 11, 8)
        asm.bg_ori(5, 0, 0xFFFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # 0x8A = 0x00 (mask 0xFF)
        asm.bn_addi(3, 11, 10)
        asm.bt_movi(4, 0)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        # Strobe 0x82 = 0x0100 (mask 0x0100)
        asm.bn_addi(3, 11, 2)
        asm.bg_ori(4, 0, 0x0100)
        asm.bg_ori(5, 0, 0x0100)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)
        asm.bt_addi(15, 1)
        asm.bn_ori(7, 0, 65)
        asm.bg_bne(15, 7, "v2_bk81_c_loop")

        # Disable SC_BK81 C SRAM write: 0x81800082 = 0 (mask 0x0102)
        asm.bn_addi(3, 11, 2)
        asm.bt_movi(4, 0)
        asm.bg_ori(5, 0, 0x0102)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Switch SC_BK81_16 low byte -> 0xC4 (10-tap Y_SRAM_2 + 4-tap C_SRAM_2)
        asm.bn_addi(3, 11, -106)
        asm.bn_ori(4, 0, 0xC4)
        asm.bn_ori(5, 0, 0xFF)
        asm.bg_jal(VA_HAL_SC_WRITE2BYTEMASK)

        # Set SC_BK81_27 bit 5 (0x20) via Hal_SC_WriteByteMask (matches IP 0x5F Tab 2..5)
        asm.bn_addi(3, 11, -89)   # 0x81800027 + r14
        asm.bn_ori(4, 0, 0x20)
        asm.bn_ori(5, 0, 0x20)
        asm.bg_jal(VA_HAL_SC_WRITEBYTEMASK)

        # Clear SC_BK82_38 bits [3:2] (0x0C) via Hal_SC_WriteByteMask (zero BK82 ringing, matches IP 0x5F Tab 2)
        asm.bg_movhi(3, 0x8280)
        asm.bn_ori(3, 3, 0x38)
        asm.bt_add(3, 14)
        asm.bt_movi(4, 0)
        asm.bt_movi(5, 0x0C)
        asm.bg_jal(VA_HAL_SC_WRITEBYTEMASK)

        asm.label("v2_hsp_done")
        asm.bt_mov(3, 13)         # restore stock return value
        asm.bn_lwz(15, 0x04, 1)
        asm.bn_lwz(14, 0x08, 1)
        asm.bn_lwz(13, 0x0C, 1)
        asm.bn_lwz(12, 0x10, 1)
        asm.bn_lwz(11, 0x14, 1)
        asm.bn_lwz(10, 0x18, 1)
        asm.bn_lwz(9, 0x1C, 1)
        asm.bn_addi(1, 1, 32)
        asm.bt_ret()

    cave_bytes, labels = asm.assemble()
    assert CAVE_VA_START + len(cave_bytes) <= CAVE_VA_LIMIT, (
        f"Cave overflow: end=0x{CAVE_VA_START + len(cave_bytes):06X} > limit 0x{CAVE_VA_LIMIT:06X}"
    )
    return cave_bytes, labels


# ==============================================================================
# Build + Exhaustive Self-Verification Pipeline
# ==============================================================================

def verify_cave_disassembly(
    patched_ap: bytearray,
    cave_len: int,
    labels: dict[str, int],
    allowed_ext_targets: set[int],
    print_disasm: bool = True,
) -> None:
    """Independently disassemble every byte of every cave and assert static invariants."""
    rev_labels = {va: name for name, va in labels.items()}
    start_off = CAVE_VA_START - AP_RAM_BASE
    end_off = start_off + cave_len

    # Verify sentinel right after cave region is intact
    sent_off = CAVE_SENTINEL_VA - AP_RAM_BASE
    assert bytes(patched_ap[sent_off : sent_off + 4]) == CAVE_SENTINEL_BYTES, "Sentinel corrupted!"

    # Verify all remaining bytes between cave end and sentinel are still 0x00
    assert all(b == 0 for b in patched_ap[end_off:sent_off]), "Non-zero trailing bytes before sentinel!"

    # Pass 1: decode every instruction & record exact instruction boundaries
    insns: list[tuple[int, int, bytes, str, dict]] = []
    valid_pcs: set[int] = set()
    off = start_off
    va = CAVE_VA_START
    while off < end_off:
        valid_pcs.add(va)
        sz, text, info = ba2_decode_one(patched_ap, off, va)
        assert off + sz <= end_off, f"Instruction overruns cave end at 0x{va:06X}"
        raw = bytes(patched_ap[off : off + sz])
        insns.append((va, sz, raw, text, info))
        off += sz
        va += sz
    assert off == end_off

    # Pass 2: verify EVERY branch/call target and EVERY bg.beqi/bnei immediate
    for iva, sz, raw, text, info in insns:
        kind = info.get("kind")
        if kind in ("bg.beqi", "bg.bnei"):
            imm = info["simm5"]
            assert 0 <= imm <= 15, f"Unsafe signed immediate {imm} in {text} at 0x{iva:06X}!"
        if "target" in info:
            tgt = info["target"]
            if CAVE_VA_START <= tgt < CAVE_VA_START + cave_len:
                assert tgt in valid_pcs, f"Internal branch target 0x{tgt:06X} misaligned from 0x{iva:06X}!"
            else:
                assert tgt in allowed_ext_targets, (
                    f"Unexpected external target 0x{tgt:06X} from 0x{iva:06X} ({text})!"
                )

    # Pass 3: check stack balance per function (between top-level labels)
    func_starts = sorted(
        [(va, name) for name, va in labels.items() if not name.startswith(("v2_sdr_ppw_", "v2_hdr_ppw_", "v2_toast_", "v2_poll_l", "v2_poll_d", "v2_bk23_", "v2_bk81_", "v2_hsp_d"))]
    )
    for idx, (fva, fname) in enumerate(func_starts):
        fend = func_starts[idx + 1][0] if idx + 1 < len(func_starts) else (CAVE_VA_START + cave_len)
        sp_sum = sum(info.get("sp_delta", 0) for iva, _, _, _, info in insns if fva <= iva < fend)
        assert sp_sum == 0, f"Unbalanced stack in {fname}: net sp_delta={sp_sum}"

    if print_disasm:
        print(f"  --- Full Independent Disassembly of Cave (0x{CAVE_VA_START:06X}..0x{CAVE_VA_START+cave_len:06X}, {cave_len} B) ---")
        for iva, sz, raw, text, info in insns:
            if iva in rev_labels:
                print(f"  {rev_labels[iva]}:")
            note = ""
            if "target" in info and info["target"] in rev_labels:
                note = f"  ; -> {rev_labels[info['target']]}"
            print(f"    0x{iva:06X}: {raw.hex(' ').upper():11s}  {text}{note}")


def build_variant(
    stock: bytes,
    ap_raw: bytes,
    include_stage_b: bool,
    out_filename: str,
    out_dir: pathlib.Path,
    libdeflate_exe: pathlib.Path,
) -> dict:
    label = "Stage A + Stage B (Integer Scaling)" if include_stage_b else "Stage A Only (Fallback)"
    print("")
    print("=" * 84)
    print(f"BUILDING: {out_filename}  [{label}]")
    print("=" * 84)

    # 1. Assemble caves
    cave_bytes, cave_labels = build_caves(include_stage_b=include_stage_b)
    print(f"[OK] Assembled code caves: {len(cave_bytes)} B / {CAVE_VA_LIMIT - CAVE_VA_START} B "
          f"(0x{CAVE_VA_START:06X}..0x{CAVE_VA_START + len(cave_bytes):06X}, "
          f"{(CAVE_VA_LIMIT - CAVE_VA_START) - len(cave_bytes)} B free before sentinel).")

    # 2. UNCOMP flash patches (identical for both builds)
    uncomp_patches = [
        ("TPC = OFF ([0x248710])",     0x00079790, b"\x01", b"\x00"),
        ("ACL OTP = OFF ([0x247F88])", 0x00079008, b"\x01", b"\x00"),
    ]

    # 3. Direct AP patches (identical for both builds)
    ap_direct_patches = [
        ("HDR enable = ON (master @ 0x421728)",            0x00421728, bytes.fromhex("20 60 88"),             bytes.fromhex("20 60 0C")),
        ("HDR Gray Weight = ON (SDR+HDR @ 0x4216E0)",      0x004216E0, bytes.fromhex("18 01 07 E4 09 D2 6C"), bytes.fromhex("98 E1 18 E1 07 90 08")),
        ("Set_ACL2_Over = 0-frame/ACL2 Off/HalfBlk @ 42188B", 0x0042188B, bytes.fromhex("20 61 20 98 E5"),    bytes.fromhex("20 60 0C 98 E4")),
        ("HDR Gamer 2 -> PPW 8 (@ 0x40FD24)",              0x0040FD24, bytes.fromhex("98 66"),                bytes.fromhex("98 68")),
        ("Color Strength = 100 (@ 0x424044)",              0x00424044, bytes.fromhex("F1 83 03 43"),          bytes.fromhex("C9 80 00 64")),
        ("Un-gray HDR OSD Cal 1 (@ 0x45913E)",             0x0045913E, bytes.fromhex("48 C2 01"),             bytes.fromhex("50 C0 00")),
        ("Un-gray HDR OSD Cal 2 path 1 (@ 0x459177)",      0x00459177, bytes.fromhex("48 E2 01"),             bytes.fromhex("50 E0 00")),
        ("Un-gray HDR OSD Cal 2 path 2 (@ 0x459184)",      0x00459184, bytes.fromhex("48 E2 01"),             bytes.fromhex("50 E0 00")),
    ]

    # 4. AP Hook patches (branch/call redirects into code caves)
    ap_hook_patches = [
        ("Hook OLED Init (0x438098 -> v2_hook_438098)",      0x00438098, bytes.fromhex("E7 FD 30 8A"), enc_bg_jal(0x00438098, cave_labels["v2_hook_438098"])),
        ("Hook PicMode (0x425316 -> v2_hook_425316)",        0x00425316, bytes.fromhex("E7 FF 87 80"), enc_bg_jal(0x00425316, cave_labels["v2_hook_425316"])),
        ("Hook SDR Cal2 PPW (0x4116C8 -> v2_sdr_cal2_ppw)",  0x004116C8, bytes.fromhex("D1 A8 0E DA"), enc_bg_j(0x004116C8, cave_labels["v2_sdr_cal2_ppw"])),
        ("Hook HDR Cal2 PPW (0x40FD3A -> v2_hdr_cal2_ppw)",  0x0040FD3A, bytes.fromhex("D0 A8 FE 22"), enc_bg_j(0x0040FD3A, cave_labels["v2_hdr_cal2_ppw"])),
        ("Hook Cleaning Toast 1 (0x485C17 -> v2_filter)",    0x00485C17, bytes.fromhex("E7 F1 58 EC"), enc_bg_jal(0x00485C17, cave_labels["v2_filter_cleaning_toast"])),
        ("Hook Cleaning Toast 2 (0x485D9E -> v2_filter)",    0x00485D9E, bytes.fromhex("E7 F1 55 DE"), enc_bg_jal(0x00485D9E, cave_labels["v2_filter_cleaning_toast"])),
    ]
    if include_stage_b:
        ap_hook_patches.extend([
            ("Hook Stage B HSP win=0 (0x3DB992 -> v2_hsp_integer_hook)", 0x003DB992, bytes.fromhex("E7 FF DD 04"), enc_bg_jal(0x003DB992, cave_labels["v2_hsp_integer_hook"])),
            ("Hook Stage B HSP win=1 (0x3DBA20 -> v2_hsp_integer_hook)", 0x003DBA20, bytes.fromhex("E7 FF DB E8"), enc_bg_jal(0x003DBA20, cave_labels["v2_hsp_integer_hook"])),
        ])

    # Check zero overlap across all AP patches + cave
    occupied: list[tuple[int, int, str]] = []
    for name, va, old, new in ap_direct_patches + ap_hook_patches:
        assert len(old) == len(new)
        occupied.append((va, va + len(new), name))
    occupied.append((CAVE_VA_START, CAVE_VA_START + len(cave_bytes), "Code Caves"))
    occupied.sort()
    for i in range(len(occupied) - 1):
        assert occupied[i][1] <= occupied[i + 1][0], (
            f"Patch overlap between {occupied[i][2]} and {occupied[i+1][2]}!"
        )

    # 5. Apply UNCOMP patches
    patched_fw = bytearray(stock)
    for name, off, old, new in uncomp_patches:
        cur = bytes(patched_fw[off : off + len(old)])
        assert cur == old, f"Mismatch for {name} @ flash 0x{off:08X}: got {cur.hex()}, exp {old.hex()}"
        patched_fw[off : off + len(new)] = new
        print(f"  [UNCOMP] {name:46s} @ flash 0x{off:08X}: {old.hex().upper()} -> {new.hex().upper()}")

    # Explicitly assert boot fan duty at flash 0x0007DE44 remains stock 40% (0x28)
    assert patched_fw[BOOT_FAN_DUTY_FLASH_OFF] == 0x28, (
        f"Boot fan duty @ 0x{BOOT_FAN_DUTY_FLASH_OFF:08X} changed: 0x{patched_fw[BOOT_FAN_DUTY_FLASH_OFF]:02X}"
    )
    print(f"  [KEEP]   Boot fan duty untouched @ flash 0x{BOOT_FAN_DUTY_FLASH_OFF:08X}: 0x28 (40% stock)")

    # 6. Apply AP patches & caves
    patched_ap = bytearray(ap_raw)

    # Verify 0x425437 stays stock 98 61 (not regressed!)
    assert bytes(patched_ap[0x00425437 - AP_RAM_BASE : 0x00425439 - AP_RAM_BASE]) == bytes.fromhex("98 61")

    for name, va, old, new in ap_direct_patches + ap_hook_patches:
        ap_off = va - AP_RAM_BASE
        cur = bytes(patched_ap[ap_off : ap_off + len(old)])
        assert cur == old, f"Mismatch for {name} @ VA 0x{va:06X}: got {cur.hex()}, exp {old.hex()}"
        patched_ap[ap_off : ap_off + len(new)] = new
        print(f"  [AP]     {name:52s} @ VA 0x{va:06X}: {old.hex(' ').upper()} -> {new.hex(' ').upper()}")

    # Write cave bytes into pure-zero region
    cave_off = CAVE_VA_START - AP_RAM_BASE
    assert all(b == 0 for b in patched_ap[cave_off : cave_off + len(cave_bytes)]), "Cave region not pure zero!"
    patched_ap[cave_off : cave_off + len(cave_bytes)] = cave_bytes
    assert len(patched_ap) == AP_UNPACKED_LEN

    # 7. Independent round-trip disassembly verification of EVERY hook + direct patch + cave!
    print("")
    print("[VERIFY] Independent BA2 round-trip disassembly of all hooks & direct patches:")
    for name, va, _, new in ap_direct_patches + ap_hook_patches:
        off = va - AP_RAM_BASE
        end = off + len(new)
        parts = []
        p = off
        pva = va
        while p < end:
            sz, text, _ = ba2_decode_one(patched_ap, p, pva)
            parts.append(text)
            p += sz
            pva += sz
        assert p == end, f"Instruction boundary mismatch in patch {name} @ 0x{va:06X}"
        print(f"  0x{va:06X}: {'; '.join(parts)}")

    allowed_ext = {
        VA_OLED_WRITE_BY_NAME,
        VA_OLED_INIT,
        VA_HDR_GRAY_WEIGHT,
        VA_SET_CLEANING_TOAST,
        VA_GET_CLEANING_TOAST,
        0x004116CC,
        0x004118A3,
        0x0040FD3E,
        0x0040FCFE,
    }
    if include_stage_b:
        allowed_ext.update({
            VA_PQ_LOAD_SCALING_TABLE,
            VA_HAL_SC_WRITE2BYTEMASK,
            VA_HAL_SC_WRITEBYTEMASK,
            VA_HAL_SC_READ2BYTE,
        })

    verify_cave_disassembly(patched_ap, len(cave_bytes), cave_labels, allowed_ext, print_disasm=True)
    print("[OK] Independent disassembly, branch targets, unsigned comparisons, stack balance & sentinel ALL PASSED!")

    # 8. Compress with libdeflate -12 and zero-pad to exact stock stream length
    raw_def = compress_raw_deflate_libdeflate(bytes(patched_ap), libdeflate_exe)
    assert len(raw_def) <= AP_COMP_LEN, f"Compressed AP too large: {len(raw_def)} > {AP_COMP_LEN}"
    pad_len = AP_COMP_LEN - len(raw_def)
    padded_stream = raw_def + (b"\x00" * pad_len)
    print(f"[OK] libdeflate -12 size = {len(raw_def):,} B / {AP_COMP_LEN:,} B ({pad_len:,} B zero-pad headroom).")

    # 9. Simulate bootloader raw-deflate inflate on zero-padded stream
    vd = zlib.decompressobj(wbits=-15)
    v_out = vd.decompress(padded_stream) + vd.flush()
    assert vd.eof, "Inflate did not hit Z_STREAM_END!"
    assert v_out == bytes(patched_ap), "Round-trip decompressed AP mismatch!"
    assert len(vd.unused_data) == pad_len, f"Unexpected trailing bytes: {len(vd.unused_data)} != {pad_len}"
    print("[OK] Bootloader inflate simulation PASSED (Z_STREAM_END + bit-for-bit AP match).")

    # 10. Splice into firmware image (keeping trailer & all length headers 100% stock)
    patched_fw[AP_COMP_START:AP_COMP_END] = padded_stream
    assert bytes(patched_fw[AP_COMP_END:AP_SEG_END]) == bytes.fromhex("B0 B6 24 00 86 71")
    assert struct.unpack_from("<I", patched_fw, 0x00011008)[0] == 0x0041ED43
    assert struct.unpack_from("<I", patched_fw, 0x0001100C)[0] == 0x0024FDC3
    assert struct.unpack_from("<I", patched_fw, 0x000321CA)[0] == 0x0021ED43

    # 11. Recalculate AP LE CRC-32 and full-image BE CRC-32
    new_ap_crc = mstar_crc32(patched_fw[AP_SEG_START:AP_SEG_END])
    struct.pack_into("<I", patched_fw, AP_CRC_OFF, new_ap_crc)

    new_full_crc = mstar_crc32(patched_fw[:FULL_CRC_OFF])
    struct.pack_into(">I", patched_fw, FULL_CRC_OFF, new_full_crc)

    # 12. Final verification pass on complete output binary
    assert len(patched_fw) == STOCK_FW_SIZE
    assert mstar_crc32(patched_fw[AP_SEG_START:AP_SEG_END]) == new_ap_crc
    assert mstar_crc32(patched_fw) == 0, "Full-image CRC-32 zero-residue check FAILED!"
    n_bins = verify_bininfo_crc16(patched_fw)
    assert patched_fw[BOOT_FAN_DUTY_FLASH_OFF] == 0x28, "Post-splice boot fan duty assertion failed!"

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / out_filename
    out_path.write_bytes(patched_fw)

    sha256 = hashlib.sha256(patched_fw).hexdigest()
    md5 = hashlib.md5(patched_fw).hexdigest()
    byte_sum = sum(patched_fw) & 0xFFFFFFFF

    print("")
    print(f"=== VERIFIED OUTPUT: {out_filename} ===")
    print(f"  Path:            {out_path}")
    print(f"  Size:            {len(patched_fw):,} bytes (exact match to stock)")
    print(f"  Cave Size:       {len(cave_bytes)} bytes (0x{CAVE_VA_START:06X}..0x{CAVE_VA_START + len(cave_bytes):06X})")
    print(f"  Compressed AP:   {len(raw_def):,} B (+ {pad_len:,} B zero-pad = {AP_COMP_LEN:,} B)")
    print(f"  AP LE CRC-32:    0x{new_ap_crc:08X} (@ 0x00011014)")
    print(f"  Full BE CRC-32:  0x{new_full_crc:08X} (@ 0x00AA0D10, full-file residue = 0x00000000)")
    print(f"  32-bit Byte Sum: 0x{byte_sum:08X}")
    print(f"  BinInfo CRC-16:  {n_bins}/25 OK")
    print(f"  Boot Fan Duty:   0x28 (40% stock @ flash 0x0007DE44)")
    print(f"  SHA-256:         {sha256}")
    print(f"  MD5:             {md5}")

    return {
        "filename": out_filename,
        "path": str(out_path),
        "cave_len": len(cave_bytes),
        "comp_len": len(raw_def),
        "pad_len": pad_len,
        "ap_crc": new_ap_crc,
        "full_crc": new_full_crc,
        "byte_sum": byte_sum,
        "sha256": sha256,
        "md5": md5,
        "labels": cave_labels,
    }


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Build and exhaustively verify LG 32GS95UE MT9810 V3.9.0 v2 custom firmware images."
    )
    p.add_argument(
        "--stock-bin",
        type=pathlib.Path,
        required=True,
        help=f"Path to untouched stock firmware ({DEFAULT_STOCK_NAME}).",
    )
    p.add_argument(
        "--libdeflate",
        type=pathlib.Path,
        default=None,
        help="Optional explicit path to libdeflate-gzip executable (defaults to PATH lookup via shutil.which).",
    )
    p.add_argument(
        "--out-dir",
        type=pathlib.Path,
        default=pathlib.Path.cwd(),
        help="Directory where verified Stage A and Stage A+B .bin images will be written (default: current directory).",
    )
    return p.parse_args()


def main() -> None:
    args = parse_args()
    stock_path: pathlib.Path = args.stock_bin.resolve()
    out_dir: pathlib.Path = args.out_dir.resolve()
    libdeflate_exe = resolve_libdeflate(args.libdeflate)

    if not stock_path.is_file():
        raise FileNotFoundError(f"Stock firmware not found: {stock_path}")
    print(f"[INFO] Stock firmware: {stock_path}")
    print(f"[INFO] libdeflate:     {libdeflate_exe}")
    print(f"[INFO] Output dir:     {out_dir}")

    stock = stock_path.read_bytes()
    assert len(stock) == STOCK_FW_SIZE, f"Unexpected stock size: {len(stock)}"

    # 1. Self-test checksum math against untouched stock firmware
    assert mstar_crc32(stock[AP_SEG_START:AP_SEG_END]) == 0xDCA8A7AA, "Stock AP CRC-32 mismatch"
    assert mstar_crc32(stock[:FULL_CRC_OFF]) == 0x5DAF3EBD, "Stock Full CRC-32 mismatch"
    assert mstar_crc32(stock) == 0, "Stock zero-residue CRC-32 failed"
    assert (sum(stock) & 0xFFFFFFFF) == 0x3DED6053, "Stock byte-sum mismatch"
    assert stock[BOOT_FAN_DUTY_FLASH_OFF] == 0x28, "Stock boot fan duty != 0x28"
    print("[OK] Stock firmware pre-checks passed (0xDCA8A7AA / 0x5DAF3EBD / 0x3DED6053 / Fan=40%).")

    # 2. Decompress and verify stock AP
    d = zlib.decompressobj(wbits=-15)
    ap_raw = d.decompress(stock[AP_COMP_START:AP_COMP_END]) + d.flush()
    assert d.eof and len(d.unused_data) == 0 and len(ap_raw) == AP_UNPACKED_LEN
    assert hashlib.sha256(ap_raw).hexdigest() == "eb442b3180cb1b3ed128e4c3581ee140896420aa9c2911b85f58e0627fbc2620"
    print(f"[OK] Unpacked stock AP verified ({len(ap_raw):,} bytes, exact SHA-256 match).")

    # 3. Verify all 6 OLED T-CON string addresses in unpacked AP
    for key, (va, exp_bytes) in OLED_STRINGS.items():
        off = va - AP_RAM_BASE
        got = ap_raw[off : off + len(exp_bytes)]
        assert got == exp_bytes, f"OLED string {key} @ 0x{va:06X} mismatch: {got!r} != {exp_bytes!r}"
    print("[OK] All 6 OLED T-CON register name strings verified at exact VAs.")

    # 4. Build BOTH verified binaries
    res_a = build_variant(
        stock,
        ap_raw,
        include_stage_b=False,
        out_filename="32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageA.bin",
        out_dir=out_dir,
        libdeflate_exe=libdeflate_exe,
    )
    res_ab = build_variant(
        stock,
        ap_raw,
        include_stage_b=True,
        out_filename="32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageAB_integer.bin",
        out_dir=out_dir,
        libdeflate_exe=libdeflate_exe,
    )

    print("")
    print("=" * 84)
    print("SUMMARY — BOTH v2 BINARIES BUILT AND 100% VERIFIED (NO FLASHING PERFORMED)")
    print("=" * 84)
    for r in (res_a, res_ab):
        print(f"  {r['filename']}")
        print(f"    AP CRC-32: 0x{r['ap_crc']:08X} | Full CRC-32: 0x{r['full_crc']:08X} | Sum32: 0x{r['byte_sum']:08X}")
        print(f"    SHA-256:   {r['sha256']}")
        print(f"    MD5:       {r['md5']}")


if __name__ == "__main__":
    main()

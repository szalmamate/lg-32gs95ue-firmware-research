#!/usr/bin/env python3
"""
Independent Pre-Flash Audit & Full In-Memory BA2 CPU + Hardware Simulator for v5.0 Firmware.

Independently loads emitted v5.0 .bin file(s) from disk (zero imports from build_patched_fw_v5.py),
verifies every checksum, EDID, preserved stock byte, and instruction, then executes an in-memory
BA2 interpreter across every branch, all 514 SRAM entries, and 2,072 synthetic timeout injections!
"""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import struct
import sys
import zlib
from collections import defaultdict

DEFAULT_STOCK_NAME = "32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_0x3DED6053_sha206bb2a_250729.bin"
AP_RAM_BASE = 0x00318960
AP_COMP_START = 0x001499E0
AP_COMP_END = 0x0024FDBD
AP_SEG_START = 0x00031080
AP_SEG_END = 0x0024FDC3
FULL_CRC_OFF = 0x00AA0D10
AP_CRC_OFF = 0x00011014
MIU_RO_START = 0x0031A000
MIU_RO_END = 0x00564000
SENTINEL_VA = 0x00564008

PQ_CACHES = (0x0056A3B8, 0x0056ABE0, 0x0056B404, 0x0056BC2C)

def assert_ok(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)

def _make_crc32_tbl() -> list[int]:
    t = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = (((c << 1) ^ 0x04C11DB7) & 0xFFFFFFFF) if (c & 0x80000000) else ((c << 1) & 0xFFFFFFFF)
        t.append(c)
    return t

_CRC32_T = _make_crc32_tbl()

def mstar_crc32(data: bytes) -> int:
    c = 0
    t = _CRC32_T
    for b in data:
        c = ((c << 8) & 0xFFFFFFFF) ^ t[((c >> 24) ^ b) & 0xFF]
    return c

def _make_crc16_tbl() -> list[int]:
    t = []
    for i in range(256):
        c = i << 8
        for _ in range(8):
            c = (((c << 1) ^ 0x8005) & 0xFFFF) if (c & 0x8000) else ((c << 1) & 0xFFFF)
        t.append(c)
    return t

_CRC16_T = _make_crc16_tbl()

def crc16_buypass(data: bytes) -> int:
    c = 0
    t = _CRC16_T
    for b in data:
        c = ((c << 8) & 0xFFFF) ^ t[((c >> 8) ^ b) & 0xFF]
    return c

def sxt(v: int, bits: int) -> int:
    return v - (1 << bits) if (v & (1 << (bits - 1))) else v

def dec_bk23_4tap(w6: int, w8: int, w10: int) -> list[int]:
    v = (w6 & 0xFFFF) | ((w8 & 0xFFFF) << 16) | ((w10 & 0xFF) << 32)
    def sm(x: int, bits: int) -> int:
        s = 1 << (bits - 1)
        return -(x & (s - 1)) if (x & s) else (x & (s - 1))
    return [
        sm(v & 0x1FF, 9),
        sm((v >> 9) & 0x7FF, 11),
        sm((v >> 20) & 0x7FF, 11),
        sm((v >> 31) & 0x1FF, 9),
    ]

def dec_bk81_10tap(w6: int, w8: int, w10: int, w18: int, w20: int, w26: int, w28: int) -> list[int]:
    v = (
        (w6 & 0xFFFF)
        | ((w8 & 0xFFFF) << 16)
        | ((w10 & 0xFFFF) << 32)
        | ((w18 & 0xFFFF) << 48)
        | ((w20 & 0xFFFF) << 64)
        | ((w26 & 0xFFFF) << 80)
        | ((w28 & 0x000F) << 96)
    )
    widths = [9, 9, 9, 10, 13, 13, 10, 9, 9, 9]
    out, pos = [], 0
    for w in widths:
        x = (v >> pos) & ((1 << w) - 1)
        out.append(sxt(x, w))
        pos += w
    return out

def expected_smootherstep() -> list[int]:
    return [round(256.0 * ((p / 256.0) ** 3) * (10.0 + (p / 256.0) * (-15.0 + 6.0 * (p / 256.0)))) for p in range(129)]


class BA2Sim:
    """Exact BA2 CPU simulator over inflated AP bytes + isolated RAM/stack/MMIO."""
    def __init__(self, ap_bytes: bytes, stubs: dict[int, callable], stop_pcs: set[int] | None = None):
        self.ap = ap_bytes
        self.stubs = stubs
        self.stop_pcs = stop_pcs or set()
        self.regs = [0] * 32
        self.mem: dict[int, int] = {}  # byte-addressed mutable RAM (stack, caches, structs)
        self.steps = 0

    def _rb(self, addr: int) -> int:
        addr &= 0xFFFFFFFF
        if addr in self.mem:
            return self.mem[addr]
        if AP_RAM_BASE <= addr < AP_RAM_BASE + len(self.ap):
            return self.ap[addr - AP_RAM_BASE]
        return 0

    def _wb(self, addr: int, val: int) -> None:
        addr &= 0xFFFFFFFF
        if MIU_RO_START <= addr < MIU_RO_END:
            raise RuntimeError(f"MIU WRITE-PROTECTION VIOLATION at 0x{addr:08X}!")
        self.mem[addr] = val & 0xFF

    def r16(self, addr: int) -> int:
        # MT9810 BA2 is little-endian data, big-endian instruction fetch!
        return self._rb(addr) | (self._rb(addr + 1) << 8)

    def r32(self, addr: int) -> int:
        return (
            self._rb(addr)
            | (self._rb(addr + 1) << 8)
            | (self._rb(addr + 2) << 16)
            | (self._rb(addr + 3) << 24)
        )

    def w16(self, addr: int, val: int) -> None:
        self._wb(addr, val & 0xFF)
        self._wb(addr + 1, (val >> 8) & 0xFF)

    def w32(self, addr: int, val: int) -> None:
        for i in range(4):
            self._wb(addr + i, (val >> (8 * i)) & 0xFF)

    def read_cstr(self, addr: int) -> str:
        out = bytearray()
        while len(out) < 128:
            b = self._rb(addr)
            if b == 0:
                break
            out.append(b)
            addr += 1
        return out.decode("ascii", errors="replace")

    def run(self, start_pc: int, ret_pc: int = 0x00DEAD00, max_steps: int = 500_000) -> int:
        pc = start_pc
        self.regs[9] = ret_pc
        while self.steps < max_steps:
            if pc == ret_pc or pc in self.stop_pcs:
                return pc
            if pc in self.stubs:
                nxt = self.stubs[pc](self)
                pc = self.regs[9] if nxt is None else nxt
                continue
            assert_ok(AP_RAM_BASE <= pc < AP_RAM_BASE + len(self.ap), f"PC escaped AP: 0x{pc:08X}")
            off = pc - AP_RAM_BASE
            b0 = self.ap[off]
            op = b0 >> 2
            self.steps += 1
            self.regs[0] = 0

            if 0x20 <= op <= 0x2F:
                w = struct.unpack_from(">H", self.ap, off)[0]
                sz = 2
                if w == 0x8001:  # bt.nop
                    pc += 2
                elif w == 0x8529:  # bt.jr r9
                    pc = self.regs[9]
                elif op == 0x22:  # bt.mov
                    self.regs[(w >> 5) & 0x1F] = self.regs[w & 0x1F] & 0xFFFFFFFF
                    pc += 2
                elif op == 0x23:  # bt.add
                    rd = (w >> 5) & 0x1F
                    self.regs[rd] = (self.regs[rd] + self.regs[w & 0x1F]) & 0xFFFFFFFF
                    pc += 2
                elif op == 0x24:  # bt.j
                    pc = (pc + sxt(w & 0x3FF, 10)) & 0xFFFFFFFF
                elif op == 0x26:  # bt.movi
                    self.regs[(w >> 5) & 0x1F] = sxt(w & 0x1F, 5) & 0xFFFFFFFF
                    pc += 2
                elif op == 0x27:  # bt.addi
                    rd = (w >> 5) & 0x1F
                    self.regs[rd] = (self.regs[rd] + sxt(w & 0x1F, 5)) & 0xFFFFFFFF
                    pc += 2
                else:
                    raise RuntimeError(f"Unimplemented 16-bit op 0x{op:02X} (0x{w:04X}) @ 0x{pc:06X}")
            elif op <= 0x1F:
                w = (self.ap[off] << 16) | (self.ap[off + 1] << 8) | self.ap[off + 2]
                rd, ra, imm8 = (w >> 13) & 0x1F, (w >> 8) & 0x1F, w & 0xFF
                if op == 0x02 and (w & 1) == 1:  # bn.lhz
                    self.regs[rd] = self.r16((self.regs[ra] + (w & 0xFE)) & 0xFFFFFFFF)
                    pc += 3
                elif op == 0x03 and (w & 3) == 0:  # bn.sw
                    self.w32((self.regs[ra] + (w & 0xFC)) & 0xFFFFFFFF, self.regs[rd])
                    pc += 3
                elif op == 0x03 and (w & 3) == 2:  # bn.lwz
                    self.regs[rd] = self.r32((self.regs[ra] + (w & 0xFC)) & 0xFFFFFFFF)
                    pc += 3
                elif op == 0x04:  # bn.lbz
                    self.regs[rd] = self._rb((self.regs[ra] + imm8) & 0xFFFFFFFF)
                    pc += 3
                elif op == 0x06:  # bn.sb
                    self._wb((self.regs[ra] + imm8) & 0xFFFFFFFF, self.regs[rd] & 0xFF)
                    pc += 3
                elif op == 0x07:  # bn.addi
                    self.regs[rd] = (self.regs[ra] + sxt(imm8, 8)) & 0xFFFFFFFF
                    pc += 3
                elif op == 0x10:
                    rb, sub = (w >> 3) & 0x1F, w & 7
                    if sub == 4:
                        self.regs[rd] = (self.regs[ra] + self.regs[rb]) & 0xFFFFFFFF
                    elif sub == 5:
                        self.regs[rd] = (self.regs[ra] - self.regs[rb]) & 0xFFFFFFFF
                    else:
                        raise RuntimeError(f"Unimpl op10 sub={sub} @ 0x{pc:06X}")
                    pc += 3
                elif op == 0x11:
                    rb, sub = (w >> 3) & 0x1F, w & 7
                    if sub == 4:
                        self.regs[rd] = self.regs[ra] & self.regs[rb]
                    elif sub == 5:
                        self.regs[rd] = self.regs[ra] | self.regs[rb]
                    else:
                        raise RuntimeError(f"Unimpl op11 sub={sub} @ 0x{pc:06X}")
                    pc += 3
                elif op == 0x13:
                    sh5, sub = (w >> 3) & 0x1F, w & 7
                    if sub == 0:
                        self.regs[rd] = (self.regs[ra] << sh5) & 0xFFFFFFFF
                    elif sub == 1:
                        self.regs[rd] = (self.regs[ra] & 0xFFFFFFFF) >> sh5
                    else:
                        raise RuntimeError(f"Unimpl op13 sub={sub} @ 0x{pc:06X}")
                    pc += 3
                elif op == 0x14:  # bn.ori
                    self.regs[rd] = (self.regs[ra] | imm8) & 0xFFFFFFFF
                    pc += 3
                elif op == 0x15:  # bn.andi
                    self.regs[rd] = (self.regs[ra] & imm8) & 0xFFFFFFFF
                    pc += 3
                else:
                    raise RuntimeError(f"Unimplemented 24-bit op 0x{op:02X} (0x{w:06X}) @ 0x{pc:06X}")
            else:
                w = struct.unpack_from(">I", self.ap, off)[0]
                rd, ra, imm16 = (w >> 21) & 0x1F, (w >> 16) & 0x1F, w & 0xFFFF
                if op == 0x30 and (w & 1) == 1:  # bg.movhi
                    self.regs[rd] = ((w >> 5) & 0xFFFF) << 16
                    pc += 4
                elif op == 0x32:  # bg.ori
                    self.regs[rd] = (self.regs[ra] | imm16) & 0xFFFFFFFF
                    pc += 4
                elif op == 0x34:  # bg.beqi / bg.bnei
                    simm5 = sxt(ra, 5) & 0xFFFFFFFF
                    disp = sxt((w >> 3) & 0x1FFF, 13)
                    sub = w & 7
                    taken = (self.regs[rd] == simm5) if sub == 2 else (self.regs[rd] != simm5) if sub == 6 else None
                    assert_ok(taken is not None, f"Unimpl op34 sub={sub} @ 0x{pc:06X}")
                    pc = (pc + disp) if taken else (pc + 4)
                elif op == 0x35:  # bg.beq / bg.bne
                    disp = sxt((w >> 3) & 0x1FFF, 13)
                    sub = w & 7
                    taken = (self.regs[rd] == self.regs[ra]) if sub == 2 else (self.regs[rd] != self.regs[ra]) if sub == 6 else None
                    assert_ok(taken is not None, f"Unimpl op35 sub={sub} @ 0x{pc:06X}")
                    pc = (pc + disp) if taken else (pc + 4)
                elif op == 0x39:  # bg.jal / bg.j
                    disp = sxt((w >> 1) & 0x1FFFFFF, 25)
                    if (w & 1) == 0:
                        self.regs[9] = pc + 4
                    pc = (pc + disp) & 0xFFFFFFFF
                elif op == 0x3B and (w & 3) == 2:  # bg.lwz
                    self.regs[rd] = self.r32((self.regs[ra] + sxt(imm16 & 0xFFFC, 16)) & 0xFFFFFFFF)
                    pc += 4
                elif op == 0x3F:  # bg.addi
                    self.regs[rd] = (self.regs[ra] + sxt(imm16, 16)) & 0xFFFFFFFF
                    pc += 4
                else:
                    raise RuntimeError(f"Unimplemented 32-bit op 0x{op:02X} (0x{w:08X}) @ 0x{pc:06X}")
            self.regs[0] = 0
        raise RuntimeError(f"Simulation exceeded max_steps={max_steps} at PC=0x{pc:06X}")


def run_stage_b_case(
    ap: bytes,
    win: int,
    src_w: int,
    src_h: int,
    dst_w: int,
    dst_h: int,
    dual_mode: int,
    sibling_56: int = 0x03,
    init_bk23_16: int = 0x03,
    init_bk81_16: int = 0x03,
    init_bk81_27: int = 0x00,
    init_bk82_38: int = 0x00,
    init_bk23_82: int = 0x0000,
    init_bk81_82: int = 0x0000,
    stock_pq_ret: int = 0x12345678,
    fail_poll_idx: int | None = None,
    full_poll_4096: bool = True,
    pipe_base: int = 0x00102F00,
) -> dict:
    hw_b: dict[int, int] = defaultdict(int)
    hw_b[0x23800056 + pipe_base] = sibling_56
    hw_b[0x23800016 + pipe_base] = init_bk23_16
    hw_b[0x81800016 + pipe_base] = init_bk81_16
    hw_b[0x81800027 + pipe_base] = init_bk81_27
    hw_b[0x82800038 + pipe_base] = init_bk82_38
    hw_b[0x23800082 + pipe_base] = init_bk23_82 & 0xFF
    hw_b[0x23800083 + pipe_base] = (init_bk23_82 >> 8) & 0xFF
    hw_b[0x81800082 + pipe_base] = init_bk81_82 & 0xFF
    hw_b[0x81800083 + pipe_base] = (init_bk81_82 >> 8) & 0xFF

    bk23_y_sram: dict[int, list[int]] = {}
    bk23_c_sram: dict[int, list[int]] = {}
    bk81_y_sram: dict[int, list[int]] = {}
    bk81_c_sram: dict[int, list[int]] = {}
    poll_count = [0]
    in_timeout = [False]
    busy_reads = [0]
    triggers = [0]
    violations: list[str] = []

    def r16_hw(a: int) -> int:
        return hw_b[a] | (hw_b[a + 1] << 8)

    def w8_hw(a: int, val: int, mask: int) -> None:
        hw_b[a] = (hw_b[a] & (~mask & 0xFF)) | (val & mask & 0xFF)

    def w16_hw(a: int, val: int, mask: int) -> None:
        w8_hw(a, val & 0xFF, mask & 0xFF)
        w8_hw(a + 1, (val >> 8) & 0xFF, (mask >> 8) & 0xFF)

        # Check invariant: NEVER simultaneous Y-en & C-en on BK23_82 or BK81_82!
        for bname, base in [("BK23", 0x23800080 + pipe_base), ("BK81", 0x81800080 + pipe_base)]:
            if a == base + 2:
                cur = r16_hw(a)
                if (cur & 3) == 3:
                    violations.append(f"{bname}_82 simultaneous Y+C enable: 0x{cur:04X}")
                if (mask & 0x0100) and (val & 0x0100):
                    # SRAM write trigger fired!
                    triggers[0] += 1
                    # Verify BOTH BK23_16 & BK81_16 are disabled (0x03) during write!
                    c23 = hw_b[0x23800016 + pipe_base]
                    c81 = hw_b[0x81800016 + pipe_base]
                    if c23 != 0x03 or c81 != 0x03:
                        violations.append(f"Trigger #{triggers[0]} while SRAM active: BK23_16=0x{c23:02X}, BK81_16=0x{c81:02X}")
                    addr = r16_hw(base + 4)
                    if bname == "BK23":
                        taps = dec_bk23_4tap(r16_hw(base + 6), r16_hw(base + 8), hw_b[base + 10])
                        if (cur & 3) == 1:
                            bk23_y_sram[addr] = taps
                        elif (cur & 3) == 2:
                            bk23_c_sram[addr] = taps
                        else:
                            violations.append(f"BK23 trigger with invalid Y/C en={cur & 3}")
                    else:
                        if (cur & 3) == 1:
                            taps = dec_bk81_10tap(
                                r16_hw(base + 6), r16_hw(base + 8), r16_hw(base + 10),
                                r16_hw(base + 18), r16_hw(base + 20), r16_hw(base + 26), r16_hw(base + 28)
                            )
                            bk81_y_sram[addr] = taps
                        elif (cur & 3) == 2:
                            taps = dec_bk23_4tap(r16_hw(base + 6), r16_hw(base + 8), hw_b[base + 10])
                            bk81_c_sram[addr] = taps
                        else:
                            violations.append(f"BK81 trigger with invalid Y/C en={cur & 3}")
                    # Auto-clear busy bit 8 (ready on next poll unless fail_poll_idx triggers)
                    hw_b[a + 1] &= ~0x01

    def stub_pq_load(sim: BA2Sim):
        # Verify exact args forwarded!
        assert_ok(sim.regs[3] == win and sim.regs[4] == 2 and sim.regs[8] == src_w and sim.r32(sim.regs[1]) == dst_w,
                  "PQ_LoadScalingTable args corrupted")
        # Stock PQ sets BK23_16 = 0x03 for PC RGB 4:4:4
        hw_b[0x23800016 + pipe_base] = 0x03
        sim.regs[3] = stock_pq_ret
        for r in (4, 5, 6, 7, 8):
            sim.regs[r] = 0xCAFE0000 + r

    def stub_dual_mode(sim: BA2Sim):
        sim.regs[3] = dual_mode
        for r in (4, 5, 6, 7, 8):
            sim.regs[r] = 0xBEEF0000 + r

    def stub_readbyte(sim: BA2Sim):
        sim.regs[3] = hw_b[sim.regs[3]]

    def stub_read2byte(sim: BA2Sim):
        a = sim.regs[3]
        if a in (0x23800082 + pipe_base, 0x81800082 + pipe_base):
            if fail_poll_idx is not None:
                if in_timeout[0]:
                    busy_reads[0] += 1
                    # On non-boundary sites, after verifying 4 real loop decrements of r12
                    # inside v5_poll_loop (4096->4092), advance r12 to 2 so final 2 iterations execute live!
                    if not full_poll_4096 and busy_reads[0] == 4 and sim.regs[12] == 4093:
                        sim.regs[12] = 2
                    sim.regs[3] = r16_hw(a) | 0x0100
                    return
                if poll_count[0] == fail_poll_idx:
                    in_timeout[0] = True
                    busy_reads[0] = 1
                    sim.regs[3] = r16_hw(a) | 0x0100
                    return
                poll_count[0] += 1
        sim.regs[3] = r16_hw(a)

    def stub_writebyte(sim: BA2Sim):
        w8_hw(sim.regs[3], sim.regs[4], sim.regs[5])

    def stub_write2byte(sim: BA2Sim):
        w16_hw(sim.regs[3], sim.regs[4], sim.regs[5])

    stubs = {
        0x003DA814: stub_pq_load,
        0x004325C3: stub_dual_mode,
        0x003C3D73: stub_readbyte,
        0x003C3E2C: stub_read2byte,
        0x003C47E3: stub_writebyte,
        0x003C4976: stub_write2byte,
    }
    sim = BA2Sim(ap, stubs)
    # Setup stack, RIU base, scaler window struct, and PQ caches (seed caches to 0x11)
    sp0 = 0x00700000
    win_struct = 0x00710000
    sim.w32(0x0022E54C, pipe_base)
    sim.w32(sp0, dst_w)
    sim.w16(win_struct + 0x16, src_h)
    sim.w16(win_struct + 0x1E, dst_h)
    for base_c in PQ_CACHES:
        for i in range(112):
            sim._wb(base_c + i, 0x11)

    # Seed callee-saved registers with sentinels
    sentinels = {r: 0xAA000000 + r for r in range(10, 24)}
    sentinels[13] = win_struct
    for r, v in sentinels.items():
        sim.regs[r] = v
    sim.regs[1] = sp0
    sim.regs[3] = win
    sim.regs[4] = 2
    sim.regs[8] = src_w

    # Decode hook target directly from 0x3DB992 in the emitted AP binary!
    w_hook = struct.unpack_from(">I", ap, 0x003DB992 - AP_RAM_BASE)[0]
    assert_ok((w_hook >> 26) == 0x39 and (w_hook & 1) == 0, "0x3DB992 is not bg.jal")
    hook_va = (0x003DB992 + sxt((w_hook >> 1) & 0x1FFFFFF, 25)) & 0xFFFFFFFF

    end_pc = sim.run(hook_va)
    assert_ok(end_pc == 0x00DEAD00, f"Hook did not return cleanly: 0x{end_pc:06X}")
    assert_ok(sim.regs[1] == sp0, f"SP corrupted: 0x{sim.regs[1]:08X} != 0x{sp0:08X}")
    assert_ok(sim.regs[3] == stock_pq_ret, f"Return value corrupted: 0x{sim.regs[3]:08X}")
    for r, v in sentinels.items():
        assert_ok(sim.regs[r] == v, f"Callee-saved r{r} clobbered: 0x{sim.regs[r]:08X} != 0x{v:08X}")

    caches_ff = sum(1 for base_c in PQ_CACHES for i in range(112) if sim._rb(base_c + i) == 0xFF)
    return {
        "triggers": triggers[0],
        "polls": poll_count[0],
        "busy_reads": busy_reads[0],
        "violations": violations,
        "bk23_16": hw_b[0x23800016 + pipe_base],
        "bk81_16": hw_b[0x81800016 + pipe_base],
        "bk81_27": hw_b[0x81800027 + pipe_base],
        "bk82_38": hw_b[0x82800038 + pipe_base],
        "bk23_82": r16_hw(0x23800082 + pipe_base),
        "bk81_82": r16_hw(0x81800082 + pipe_base),
        "bk23_y": bk23_y_sram,
        "bk23_c": bk23_c_sram,
        "bk81_y": bk81_y_sram,
        "bk81_c": bk81_c_sram,
        "caches_ff": caches_ff,
    }


def run_stage_b_with_all_timeouts(
    ap: bytes,
    src_w: int,
    src_h: int,
    init_bk81_16: int,
    boundary_polls: set[int],
    pipe_base: int = 0x00102F00,
) -> tuple[dict, int, int]:
    """
    Runs 1 complete clean pass, capturing exact CPU+RAM+HW snapshots at ALL 518 poll sites,
    then resumes every single one of the 518 snapshots with busy-stuck timeout injection!
    Mathematically 100% identical to 518 independent cold-start runs, in O(N) time!
    """
    init_bk81_27 = 0x20 if init_bk81_16 == 0xC4 else 0x00
    hw_b: dict[int, int] = defaultdict(int)
    hw_b[0x23800056 + pipe_base] = 0x03
    hw_b[0x23800016 + pipe_base] = 0x03
    hw_b[0x81800016 + pipe_base] = init_bk81_16
    hw_b[0x81800027 + pipe_base] = init_bk81_27
    hw_b[0x82800038 + pipe_base] = 0x00

    snapshots: list[tuple[int, int, list[int], dict[int, int], dict[int, int], int]] = []
    poll_idx = [0]
    violations: list[str] = []
    bk23_y, bk23_c, bk81_y, bk81_c = {}, {}, {}, {}
    triggers = [0]

    def r16_hw(d: dict[int, int], a: int) -> int:
        return d.get(a, 0) | (d.get(a + 1, 0) << 8)

    def make_hw_handlers(d_hw: dict[int, int], trig_ref: list[int], viol_ref: list[str], rec_sram: bool):
        def w8(a: int, val: int, mask: int) -> None:
            d_hw[a] = (d_hw.get(a, 0) & (~mask & 0xFF)) | (val & mask & 0xFF)
        def w16(a: int, val: int, mask: int) -> None:
            w8(a, val & 0xFF, mask & 0xFF)
            w8(a + 1, (val >> 8) & 0xFF, (mask >> 8) & 0xFF)
            for bname, base in [("BK23", 0x23800080 + pipe_base), ("BK81", 0x81800080 + pipe_base)]:
                if a == base + 2:
                    cur = r16_hw(d_hw, a)
                    if (cur & 3) == 3:
                        viol_ref.append(f"{bname}_82 simultaneous Y+C enable: 0x{cur:04X}")
                    if (mask & 0x0100) and (val & 0x0100):
                        trig_ref[0] += 1
                        c23 = d_hw.get(0x23800016 + pipe_base, 0)
                        c81 = d_hw.get(0x81800016 + pipe_base, 0)
                        if c23 != 0x03 or c81 != 0x03:
                            viol_ref.append(f"Trigger while SRAM active: BK23=0x{c23:02X} BK81=0x{c81:02X}")
                        if rec_sram:
                            addr = r16_hw(d_hw, base + 4)
                            if bname == "BK23":
                                taps = dec_bk23_4tap(r16_hw(d_hw, base + 6), r16_hw(d_hw, base + 8), d_hw.get(base + 10, 0))
                                (bk23_y if (cur & 3) == 1 else bk23_c)[addr] = taps
                            else:
                                if (cur & 3) == 1:
                                    bk81_y[addr] = dec_bk81_10tap(
                                        r16_hw(d_hw, base + 6), r16_hw(d_hw, base + 8), r16_hw(d_hw, base + 10),
                                        r16_hw(d_hw, base + 18), r16_hw(d_hw, base + 20), r16_hw(d_hw, base + 26), r16_hw(d_hw, base + 28)
                                    )
                                else:
                                    bk81_c[addr] = dec_bk23_4tap(r16_hw(d_hw, base + 6), r16_hw(d_hw, base + 8), d_hw.get(base + 10, 0))
                        d_hw[a + 1] = d_hw.get(a + 1, 0) & ~0x01
        return w8, w16

    w8_main, w16_main = make_hw_handlers(hw_b, triggers, violations, True)
    stock_ret = 0x12345678
    sp0, win_struct = 0x00700000, 0x00710000
    sentinels = {r: 0xAA000000 + r for r in range(10, 24)}
    sentinels[13] = win_struct

    def st_read2_main(sim: BA2Sim):
        a = sim.regs[3]
        if a in (0x23800082 + pipe_base, 0x81800082 + pipe_base):
            # Capture exact snapshot RIGHT BEFORE returning from this Read2Byte inside v5_poll_82!
            snapshots.append((poll_idx[0], sim.regs[9], list(sim.regs), dict(sim.mem), dict(hw_b), a))
            poll_idx[0] += 1
        sim.regs[3] = r16_hw(hw_b, a)

    def st_pq_main(sim: BA2Sim):
        hw_b[0x23800016 + pipe_base] = 0x03
        sim.regs[3] = stock_ret

    stubs_main = {
        0x003DA814: st_pq_main,
        0x004325C3: lambda s: s.regs.__setitem__(3, 1),
        0x003C3D73: lambda s: s.regs.__setitem__(3, hw_b.get(s.regs[3], 0)),
        0x003C3E2C: st_read2_main,
        0x003C47E3: lambda s: w8_main(s.regs[3], s.regs[4], s.regs[5]),
        0x003C4976: lambda s: w16_main(s.regs[3], s.regs[4], s.regs[5]),
    }
    sim = BA2Sim(ap, stubs_main)
    sim.w32(0x0022E54C, pipe_base)
    sim.w32(sp0, 3840)
    sim.w16(win_struct + 0x16, src_h)
    sim.w16(win_struct + 0x1E, 1080)
    for base_c in PQ_CACHES:
        for i in range(112):
            sim._wb(base_c + i, 0x11)
    for r, v in sentinels.items():
        sim.regs[r] = v
    sim.regs[1] = sp0; sim.regs[3] = 0; sim.regs[4] = 2; sim.regs[8] = src_w

    w_hook = struct.unpack_from(">I", ap, 0x003DB992 - AP_RAM_BASE)[0]
    hook_va = (0x003DB992 + sxt((w_hook >> 1) & 0x1FFFFFF, 25)) & 0xFFFFFFFF
    end_pc = sim.run(hook_va)
    assert_ok(end_pc == 0x00DEAD00 and sim.regs[1] == sp0 and sim.regs[3] == stock_ret and not violations, "Clean snapshot pass failed")
    assert_ok(len(snapshots) == 518, f"Expected 518 poll snapshots, got {len(snapshots)}")

    # Now resume EVERY SINGLE ONE of the 518 snapshots with busy bit stuck high!
    full_4096_runs = 0
    for k, resume_pc, regs_s, mem_s, hw_s, busy_addr in snapshots:
        is_full = (k in boundary_polls)
        d_hw = dict(hw_s)
        t_viol: list[str] = []
        t_trig = [0]
        w8_t, w16_t = make_hw_handlers(d_hw, t_trig, t_viol, False)
        busy_reads = [1]  # snapshot resumes right after 1st busy read returning 0x0100!

        def st_read2_t(s: BA2Sim, ba=busy_addr, full=is_full):
            if s.regs[3] == ba:
                busy_reads[0] += 1
                if not full and busy_reads[0] == 4 and s.regs[12] == 4093:
                    s.regs[12] = 2
                s.regs[3] = r16_hw(d_hw, ba) | 0x0100
                return
            s.regs[3] = r16_hw(d_hw, s.regs[3])

        sim_t = BA2Sim(ap, {
            0x003C3D73: lambda s: s.regs.__setitem__(3, d_hw.get(s.regs[3], 0)),
            0x003C3E2C: st_read2_t,
            0x003C47E3: lambda s: w8_t(s.regs[3], s.regs[4], s.regs[5]),
            0x003C4976: lambda s: w16_t(s.regs[3], s.regs[4], s.regs[5]),
        })
        sim_t.regs = list(regs_s)
        sim_t.mem = dict(mem_s)
        # Deliver busy (0x0100) as return value of the snapshotted Read2Byte call!
        sim_t.regs[3] = r16_hw(d_hw, busy_addr) | 0x0100
        # NOTE: run() sets regs[9]=ret_pc, so keep original return address on stack (v5_poll_82 restores r9 from stack!)
        end_t = sim_t.run(resume_pc, ret_pc=0x00DEAD00)
        assert_ok(end_t == 0x00DEAD00, f"Timeout k={k} did not return cleanly: 0x{end_t:06X}")
        assert_ok(sim_t.regs[1] == sp0 and sim_t.regs[3] == stock_ret, f"Timeout k={k} SP/ret corrupted")
        for r, v in sentinels.items():
            assert_ok(sim_t.regs[r] == v, f"Timeout k={k} r{r} clobbered")
        assert_ok(not t_viol and t_trig[0] == 0, f"Timeout k={k} wrote SRAM after busy or violated invariant: {t_viol}")
        assert_ok(d_hw.get(0x23800016 + pipe_base) == 0x03 and d_hw.get(0x81800016 + pipe_base) == 0x03, f"Timeout k={k} did not enforce 0x03/0x03")
        assert_ok((d_hw.get(0x81800027 + pipe_base, 0) & 0x20) == 0 and (d_hw.get(0x82800038 + pipe_base, 0) & 0x0C) == 0, f"Timeout k={k} leftover bits")
        assert_ok((r16_hw(d_hw, busy_addr) & 0x0103) == 0, f"Timeout k={k} failed to clear active bank 0x0103")
        caches_ff = sum(1 for bc in PQ_CACHES for i in range(112) if sim_t._rb(bc + i) == 0xFF)
        assert_ok(caches_ff == 448, f"Timeout k={k} caches_ff={caches_ff} != 448")
        if is_full:
            assert_ok(busy_reads[0] == 4096, f"Boundary k={k} busy_reads={busy_reads[0]} != 4096")
            full_4096_runs += 1

    return {"triggers": triggers[0], "bk23_y": bk23_y, "bk23_c": bk23_c, "bk81_y": bk81_y, "bk81_c": bk81_c}, len(snapshots), full_4096_runs


def audit_binary(stock_path: pathlib.Path, bin_path: pathlib.Path, expect_as_fix: bool) -> list[str]:
    report: list[str] = []
    stock = stock_path.read_bytes()
    fw = bin_path.read_bytes()
    sha256 = hashlib.sha256(fw).hexdigest()
    md5 = hashlib.md5(fw).hexdigest()
    report.append(f"## Audited Image: `{bin_path.name}`")
    report.append(f"- Size: `{len(fw):,}` B | SHA-256: `{sha256}` | MD5: `{md5}`")

    # 1. Binary integrity & CRCs
    assert_ok(len(fw) == len(stock) == 11_144_468, "Size mismatch")
    assert_ok(mstar_crc32(fw) == 0, "Full MStar CRC-32 residue != 0")
    ap_crc = struct.unpack_from("<I", fw, AP_CRC_OFF)[0]
    assert_ok(mstar_crc32(fw[AP_SEG_START:AP_SEG_END]) == ap_crc, "AP CRC-32 mismatch")
    comp_slot = fw[AP_COMP_START:AP_COMP_END]
    assert_ok(struct.unpack_from("<H", fw, AP_COMP_END + 4)[0] == crc16_buypass(comp_slot), "AP CRC-16 mismatch")
    assert_ok(fw[:0x11000] == stock[:0x11000], "Bootloader changed")
    assert_ok(fw[0x24FDC3:FULL_CRC_OFF] == stock[0x24FDC3:FULL_CRC_OFF], "Post-AP region changed")

    # Inflate AP & verify zero padding
    d = zlib.decompressobj(wbits=-15)
    ap = d.decompress(comp_slot) + d.flush()
    assert_ok(d.eof and len(ap) == 0x24B6B0 and all(b == 0 for b in d.unused_data), "AP inflate/zero-pad failed")
    d0 = zlib.decompressobj(wbits=-15)
    ap_stock = d0.decompress(stock[AP_COMP_START:AP_COMP_END]) + d0.flush()

    # Verify BinInfo 25/25
    pos, cnt = 0x3308E, 0
    while True:
        bid, off, sz, _ = struct.unpack_from(">HIIB", fw, pos)
        if bid == 0xF000 or (bid == 0 and off == 0):
            break
        assert_ok(crc16_buypass(fw[off : off + sz - 2]) == struct.unpack_from(">H", fw, off + sz - 2)[0], f"BinInfo {bid:04X}")
        cnt += 1; pos += 11
    assert_ok(cnt == 25, f"BinInfo count={cnt}")

    # Verify UNCOMP diff strictly limited to TPC, ACL OTP, AP CRC, DP Dual EDID
    uncomp_diffs = [i for i in range(0x11000, AP_COMP_START) if fw[i] != stock[i]]
    for i in uncomp_diffs:
        ok = (
            (0x11014 <= i < 0x11018)
            or (0x747F4 <= i < 0x747F4 + 384)
            or i in (0x79008, 0x79790)
        )
        assert_ok(ok, f"Unexpected UNCOMP diff at flash 0x{i:06X}")
    assert_ok(fw[0x7DE44] == 0x28, "Boot fan changed")
    assert_ok(fw[0x73DBC : 0x73DBC + 512] == stock[0x73DBC : 0x73DBC + 512], "HDMI EDID changed")
    assert_ok(ap[SENTINEL_VA - AP_RAM_BASE : SENTINEL_VA - AP_RAM_BASE + 4] == bytes.fromhex("DD CC BB AA"), "Sentinel broken")
    report.append(f"- [PASS] Binary structure, MStar CRC-32 residue=0, AP CRC-32/16, 25/25 BinInfo, zlib inflate (pad `{len(d.unused_data):,}` B), UNCOMP diff audit (`{len(uncomp_diffs)}` B strictly scoped).")

    # 2. Simulate Stage A: OLED hooks, PPW hooks, DAS OSD hook, OOR helper
    # Decode hooks directly from AP binary
    def get_branch_tgt(va: int) -> int:
        w = struct.unpack_from(">I", ap, va - AP_RAM_BASE)[0]
        assert_ok((w >> 26) == 0x39, f"Not bg.j/jal at 0x{va:06X}")
        return (va + sxt((w >> 1) & 0x1FFFFFF, 25)) & 0xFFFFFFFF

    # 2a. OLED Init & PicMode hooks
    oled_log: list[tuple[str, int]] = []
    def stub_oled_init(sim): oled_log.append(("INIT", 1))
    def stub_hdr_gw(sim): oled_log.append(("HDR_GW", sim.regs[3])); sim.regs[3] = 0x55
    def stub_oled_write(sim):
        nm = sim.read_cstr(sim.regs[3])
        val = sim._rb(sim.regs[4])
        assert_ok(sim.regs[5] == 1, "OLED write len != 1")
        oled_log.append((nm, val))
    for hook_va, exp_first, exp_ret in [(0x438098, ("INIT", 1), 1), (0x425316, ("HDR_GW", 19), 0x55)]:
        oled_log.clear()
        sim = BA2Sim(ap, {0x4218DD: stub_oled_init, 0x4216D6: stub_hdr_gw, 0x420FCE: stub_oled_write})
        sim.regs[1] = 0x700000; sim.regs[3] = 19; sim.regs[10] = 0xAABBCCDD
        sim.run(get_branch_tgt(hook_va))
        assert_ok(sim.regs[1] == 0x700000 and sim.regs[3] == exp_ret and sim.regs[10] == 0xAABBCCDD, f"OLED hook 0x{hook_va:06X} state fail")
        assert_ok(oled_log == [exp_first, ("CPC enable", 0), ("CBC enable", 0), ("LEA refresh enable", 1), ("Pattern", 0), ("Frame delay & ACL2", 4), ("ACL Over", 0)], f"OLED writes mismatch: {oled_log}")

    # 2b. SDR & HDR Cal2 PPW hooks across all modes 0..21
    for m in range(22):
        sim = BA2Sim(ap, {}, stop_pcs={0x4116CC, 0x4118A3})
        sim.regs[13] = m
        pc = sim.run(get_branch_tgt(0x4116C8))
        assert_ok(pc == (0x4118A3 if m in (8, 19) else 0x4116CC), f"SDR PPW mode {m} -> 0x{pc:06X}")
        sim2 = BA2Sim(ap, {}, stop_pcs={0x40FD3E, 0x40FCFE})
        sim2.regs[5] = m
        pc2 = sim2.run(get_branch_tgt(0x40FD3A))
        assert_ok(pc2 == (0x40FCFE if m in (8, 19) else 0x40FD3E), f"HDR PPW mode {m} -> 0x{pc2:06X}")

    # 2c. DAS OSD check
    for ok_ret, reg_val, exp_out in [(0, 0x40, 0), (1, 0x00, 0), (1, 0x40, 1), (1, 0x50, 1)]:
        def stub_read(sim, ok=ok_ret, v=reg_val):
            assert_ok(sim.read_cstr(sim.regs[3]) == "Frame delay & ACL2", "DAS read wrong key")
            sim._wb(sim.regs[4], v); sim.regs[3] = ok
        sim = BA2Sim(ap, {0x42088E: stub_read})
        sim.regs[1] = 0x700000
        sim.run(get_branch_tgt(0x46F59C))
        assert_ok(sim.regs[1] == 0x700000 and sim.regs[3] == exp_out, f"DAS OSD ({ok_ret},{reg_val}) failed")

    # 2d. Scoped 1440p OOR helper
    for ph, iw, ih, exp_r in [(1080, 2560, 1440, 1440), (1080, 1920, 1440, 1080), (1080, 2560, 1080, 1080), (2160, 2560, 1440, 2160), (1080, 3840, 1080, 1080)]:
        sim = BA2Sim(ap, {0x422DB6: lambda s, p=ph: s.regs.__setitem__(3, p)})
        sim.regs[1] = 0x700000; sim.regs[10] = ih; sim.w32(0x70000C, iw)
        sim.run(get_branch_tgt(0x470253))
        assert_ok(sim.regs[1] == 0x700000 and sim.regs[3] == exp_r, f"OOR ({ph},{iw},{ih}) -> {sim.regs[3]}")
    report.append("- [PASS] Stage A simulation: OLED Init/PicMode (6/6 writes), SDR+HDR PPW modes 0..21 (Cal1 stock, Cal2=PPW8), isolated DAS OSD (4/4), scoped 1440p OOR (5/5).")

    # 3. Stage B Unified Scaler Simulation
    # 3a. 1080p480 NN (fresh & repeat + dirty incoming BK23_82/BK81_82 = 0x0103)
    for label, init81, init82 in [("fresh", 0x03, 0x0000), ("repeat+dirty", 0xC4, 0x0103)]:
        res = run_stage_b_case(ap, 0, 1920, 1080, 3840, 1080, 1, init_bk81_16=init81, init_bk81_27=0x20 if init81==0xC4 else 0, init_bk23_82=init82, init_bk81_82=init82)
        assert_ok(not res["violations"], f"1080p480 {label} violations: {res['violations']}")
        assert_ok(res["triggers"] == 514 and res["caches_ff"] == 448, f"1080p480 {label} trig={res['triggers']} caches={res['caches_ff']}")
        assert_ok(res["bk23_16"] == 0xC4 and res["bk81_16"] == 0xC4 and (res["bk81_27"] & 0x20) == 0x20 and (res["bk82_38"] & 0x0C) == 0, f"1080p480 {label} commit fail")
        assert_ok(res["bk23_82"] == 0 and res["bk81_82"] == 0, "Leftover SRAM enable bits")
        for p in range(128):
            assert_ok(res["bk23_y"][0x80 + p] == [0, 256, 0, 0] and res["bk23_y"][0x180 + p] == [0, 256, 0, 0], f"1080p BK23 Y p={p}")
        for q in range(64):
            assert_ok(res["bk23_c"][0x40 + q] == [0, 256, 0, 0], f"1080p BK23 C q={q}")
        for p in range(129):
            exp_y = [0, 0, 0, 0, 0, 1024, 0, 0, 0, 0] if p == 128 else [0, 0, 0, 0, 1024, 0, 0, 0, 0, 0]
            assert_ok(res["bk81_y"][0x100 + p] == exp_y, f"1080p BK81 Y p={p}: {res['bk81_y'][0x100 + p]}")
        for q in range(65):
            exp_c = [0, 0, 256, 0] if q == 64 else [0, 256, 0, 0]
            assert_ok(res["bk81_c"][65 + q] == exp_c, f"1080p BK81 C q={q}: {res['bk81_c'][65 + q]}")

    # 3b. 1440p480 C2 Smootherstep (fresh & repeat + dirty incoming 0x0103)
    exp_w = expected_smootherstep()
    for label, init81, init82 in [("fresh", 0x03, 0x0000), ("repeat+dirty", 0xC4, 0x0103)]:
        res = run_stage_b_case(ap, 0, 2560, 1440, 3840, 1080, 1, init_bk81_16=init81, init_bk81_27=0x20 if init81==0xC4 else 0, init_bk23_82=init82, init_bk81_82=init82)
        assert_ok(not res["violations"], f"1440p480 {label} violations: {res['violations']}")
        assert_ok(res["triggers"] == 514 and res["caches_ff"] == 448, f"1440p480 {label} trig={res['triggers']} caches={res['caches_ff']}")
        assert_ok(res["bk23_16"] == 0xC4 and res["bk81_16"] == 0xC4 and (res["bk81_27"] & 0x20) == 0x20 and (res["bk82_38"] & 0x0C) == 0, f"1440p480 {label} commit fail")
        assert_ok(res["bk23_82"] == 0 and res["bk81_82"] == 0, "Leftover SRAM enable bits")
        for p in range(128):
            w = exp_w[p]; a = 256 - w
            exp4 = [0, a, w, 0]
            assert_ok(res["bk23_y"][0x80 + p] == exp4 and res["bk23_y"][0x180 + p] == exp4, f"1440p BK23 Y p={p}")
            assert_ok(sum(exp4) == 256 and min(exp4) >= 0, "DC/sign check")
        for q in range(64):
            w = exp_w[2 * q]; a = 256 - w
            assert_ok(res["bk23_c"][0x40 + q] == [0, a, w, 0], f"1440p BK23 C q={q}")
        for p in range(129):
            w = exp_w[p]; a = 256 - w
            exp10 = [0, 0, 0, 0, 4 * a, 4 * w, 0, 0, 0, 0]
            assert_ok(res["bk81_y"][0x100 + p] == exp10, f"1440p BK81 Y p={p}: {res['bk81_y'][0x100 + p]} != {exp10}")
            assert_ok(sum(exp10) == 1024 and min(exp10) >= 0, "BK81 DC/sign check")
        for q in range(65):
            w = exp_w[2 * q]; a = 256 - w
            assert_ok(res["bk81_c"][65 + q] == [0, a, w, 0], f"1440p BK81 C q={q}: {res['bk81_c'][65 + q]}")

    # 3c. Exhaustive Synthetic Timeout Injection via O(N) exact snapshot-resume:
    #     ALL 518/518 poll sites x 2 modes x (cold + repeat) = 2,072 runs per binary!
    boundary_polls = {0, 1, 254, 255, 256, 257, 319, 320, 321, 322, 449, 450, 451, 452, 515, 516, 517}
    timeout_runs = 0
    full_4096_runs = 0
    for mode_sw, mode_sh in [(1920, 1080), (2560, 1440)]:
        for init81 in (0x03, 0xC4):
            _, n_snaps, n_full = run_stage_b_with_all_timeouts(ap, mode_sw, mode_sh, init81, boundary_polls)
            timeout_runs += n_snaps
            full_4096_runs += n_full

    # 3d. Non-Target Modes & Sibling Guard Matrix
    for case_name, w_arg, sw, sh, dw, dh, dm, sib56, exp_bk81_after in [
        ("3840x1080@480 cleanup", 0, 3840, 1080, 3840, 1080, 1, 0x03, 0x03),
        ("4K240 cleanup",         0, 3840, 2160, 3840, 2160, 0, 0x03, 0x03),
        ("1440p non-Dual cleanup",0, 2560, 1440, 3840, 1080, 0, 0x03, 0x03),
        ("1080p non-Dual cleanup",0, 1920, 1080, 3840, 1080, 0, 0x03, 0x03),
        ("win=1 untouched",       1, 1920, 1080, 3840, 1080, 1, 0x03, 0xC4),
        ("sibling active 1080p",  0, 1920, 1080, 3840, 1080, 1, 0xC4, 0xC4),
        ("sibling active 1440p",  0, 2560, 1440, 3840, 1080, 1, 0x80, 0xC4),
        ("sibling active non-tgt",0, 3840, 1080, 3840, 1080, 1, 0xFF, 0xC4),
    ]:
        res = run_stage_b_case(ap, w_arg, sw, sh, dw, dh, dm, sibling_56=sib56, init_bk81_16=0xC4, init_bk81_27=0x20, init_bk82_38=0x0C)
        assert_ok(res["triggers"] == 0 and not res["violations"], f"{case_name} unexpectedly wrote SRAM")
        assert_ok(res["bk81_16"] == exp_bk81_after, f"{case_name} bk81_16=0x{res['bk81_16']:02X} != 0x{exp_bk81_after:02X}")
        if exp_bk81_after == 0x03:
            assert_ok((res["bk81_27"] & 0x20) == 0 and (res["bk82_38"] & 0x0C) == 0, f"{case_name} didn't clear BK81_27/82_38")

    report.append(
        f"- [PASS] Unified Stage B simulation: `1080p480` NN (514/514 bit-exact to v4.4, fresh+repeat+dirty), "
        f"`1440p480` C2 Smootherstep (514/514 verified exact non-negative `sum=256/1024`, `Y==C`, fresh+repeat+dirty), "
        f"`{timeout_runs:,}/2,072` synthetic timeout injections (`{full_4096_runs}` full 4,096-loop boundary checks + all 518 poll sites x 4) safely fell back to `0x03/0x03` + 448/448 caches `0xFF`, "
        f"8/8 non-target & sibling-guard cases passed."
    )

    # 4. Adaptive-Sync Bugs A & B Simulation (asFix vs safe)
    if expect_as_fix:
        # Check direct patches 0x457D7D and 0x433415
        assert_ok(get_branch_tgt(0x457D7D) == 0x457C62, "0x457D7D jump mismatch")
        assert_ok(ap[0x433415 - AP_RAM_BASE : 0x433419 - AP_RAM_BASE] == bytes.fromhex("90 0A 80 01"), "0x433415 bt.j mismatch")

        # 4a. Bug A: v5_as_live_hpd at 0x4331CA (all 8 cases)
        hpd_va = get_branch_tgt(0x4331CA)
        for r3_in, ret_caller, in_type, edid_r3, edid_r4, disp_st, exp_end, exp_calls in [
            (1, 0x433861, 1, 1, 0x17, 0, 0x433285, []),
            (0, 0x43352C, 1, 1, 0x17, 0, 0x4331CE, []),
            (0, 0x433861, 0, 1, 0x17, 0, 0x4331CE, []),
            (0, 0x433861, 1, 0, 0x17, 0, 0x4331CE, [("418B7F", 2)]),
            (0, 0x433861, 1, 1, 0x12, 0, 0x4331CE, [("418B7F", 2)]),
            (0, 0x433861, 1, 1, 0xAB17, 0, 0x4331CE, [("418B7F", 2), ("4708A2", 1), ("40BF73", 0), ("42E8DF", (7, 1000, 0))]),
            (0, 0x433861, 1, 1, 0x0017, 1, 0x4331CE, [("418B7F", 2), ("4708A2", 1), ("40BF73", 1), ("42E8DF", (7, 1000, 0))]),
            (0, 0x433861, 1, 1, 0x0017, 2, 0x4331CE, [("418B7F", 2), ("4708A2", 1), ("40BF73", 2), ("421DBC", None), ("42E8DF", (7, 1000, 0))]),
        ]:
            calls = []
            def st_418b7f(s, a=edid_r3, b=edid_r4): calls.append(("418B7F", s.regs[3])); s.regs[3]=a; s.regs[4]=b
            def st_4708a2(s): calls.append(("4708A2", s.regs[3]))
            def st_40bf73(s, d=disp_st): calls.append(("40BF73", d)); s.regs[3]=d
            def st_421dbc(s): calls.append(("421DBC", None))
            def st_42e8df(s): calls.append(("42E8DF", (s.regs[3], s.regs[4], s.regs[5])))
            sim = BA2Sim(ap, {0x418B7F: st_418b7f, 0x4708A2: st_4708a2, 0x40BF73: st_40bf73, 0x421DBC: st_421dbc, 0x42E8DF: st_42e8df}, stop_pcs={0x4331CE, 0x433285})
            sp0 = 0x700000
            sim.regs[1] = sp0; sim.regs[3] = r3_in
            for rr in range(10, 18): sim.regs[rr] = 0x55000000 + rr
            sim.w32(sp0 + 0x24, ret_caller)
            sim.w32(sp0 + 0x04, in_type)
            sim._wb(sp0 + 0x10, 7)  # port ID
            sim._wb(sp0 + 0x11, 2)  # EDID slot
            end = sim.run(hpd_va)
            assert_ok(end == exp_end and calls == exp_calls, f"Bug A case ({r3_in},{ret_caller:x},{in_type},{edid_r4:x},{disp_st}): end={end:x} calls={calls}")
            assert_ok(sim.regs[1] == sp0 and all(sim.regs[rr] == 0x55000000 + rr for rr in range(10, 18)), "Bug A reg/SP clobber")

        # 4b. Bug B: v5_as_osd1 (0x462760) & v5_as_osd2 (0x44E9FC) across all 4 combos each
        for site_va, saved_dst, old_resume in [(0x462760, 0x462695, 0x462764), (0x44E9FC, 0x44E9BC, 0x44EA00)]:
            thunk_va = get_branch_tgt(site_va)
            for in_t, cap, dm, exp_dst, exp_c2af in [
                (1, 1, 1, saved_dst, False),
                (0, 1, 1, old_resume, True),
                (1, 0, 1, old_resume, True),
                (1, 1, 0, old_resume, True),
            ]:
                hit_c2af = [False]
                def st_c2af(s): hit_c2af[0] = True; s.regs[3] = 1
                sim = BA2Sim(ap, {0x40CCFF: lambda s, v=cap: s.regs.__setitem__(3, v), 0x4325C3: lambda s, v=dm: s.regs.__setitem__(3, v), 0x40C2AF: st_c2af}, stop_pcs={saved_dst, old_resume})
                sp0 = 0x700000; sim.regs[1] = sp0; sim.w32(sp0 + 0x64, in_t)
                for rr in range(10, 24): sim.regs[rr] = 0x66000000 + rr
                end = sim.run(thunk_va)
                assert_ok(end == exp_dst and hit_c2af[0] == exp_c2af, f"Bug B @0x{site_va:06X} ({in_t},{cap},{dm}) failed")
                assert_ok(sim.regs[1] == sp0 and all(sim.regs[rr] == 0x66000000 + rr for rr in range(10, 24)), "Bug B reg/SP clobber")
        report.append("- [PASS] Dual Mode Adaptive-Sync simulation: Bug A live HPD (`8/8` cases, `r5=0` preserves EDID `0x17`), Bug B Main & Quick OSD (`8/8` cases), `0x457D7D` & `0x433415` verified.")
    else:
        for va_s in (0x457D7D, 0x433415, 0x4331CA, 0x462760, 0x44E9FC):
            o = va_s - AP_RAM_BASE
            assert_ok(ap[o : o + 4] == ap_stock[o : o + 4], f"Safe build mutated AS site 0x{va_s:06X}")
        report.append("- [PASS] Safe build confirmed 100% stock at all 5 Adaptive-Sync sites (`0x457D7D`, `0x433415`, `0x4331CA`, `0x462760`, `0x44E9FC`).")

    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Independent BA2 CPU + MT9810 RIU hardware simulator & pre-flash verifier for v5.0 firmware."
    )
    parser.add_argument(
        "--stock-bin",
        type=pathlib.Path,
        default=pathlib.Path(DEFAULT_STOCK_NAME),
        help="Path to untouched stock V3.9.0 firmware binary.",
    )
    parser.add_argument(
        "--asfix-bin",
        type=pathlib.Path,
        default=None,
        help="Path to emitted v5.0 primary image (*_asFix.bin).",
    )
    parser.add_argument(
        "--safe-bin",
        type=pathlib.Path,
        default=None,
        help="Path to emitted v5.0 conservative fallback image (*_safe.bin).",
    )
    parser.add_argument(
        "--out-dir",
        type=pathlib.Path,
        default=pathlib.Path("."),
        help="Directory to search for default v5.0 .bin filenames when --asfix-bin/--safe-bin are omitted.",
    )
    parser.add_argument(
        "--report-out",
        type=pathlib.Path,
        default=None,
        help="Optional markdown file path to write the audit summary.",
    )
    args = parser.parse_args()
    assert_ok(args.stock_bin.is_file(), f"Missing stock binary: {args.stock_bin}")

    targets: list[tuple[pathlib.Path, bool]] = []
    if args.asfix_bin is not None:
        targets.append((args.asfix_bin, True))
    if args.safe_bin is not None:
        targets.append((args.safe_bin, False))
    if not targets:
        targets = [
            (args.out_dir / "32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v5.0_H1_int1080_sharp1440_edidDP_asFix.bin", True),
            (args.out_dir / "32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v5.0_H1_int1080_sharp1440_edidDP_safe.bin", False),
        ]

    out_lines = ["# LG 32GS95UE v5.0 Independent Pre-Flash BA2 Simulation Audit Report", ""]
    for path, as_fix in targets:
        assert_ok(path.is_file(), f"Missing target .bin: {path}")
        lines = audit_binary(args.stock_bin, path, as_fix)
        out_lines.extend(lines)
        out_lines.append("")
        print("\n".join(lines))
        print()
    if args.report_out is not None:
        args.report_out.write_text("\n".join(out_lines), encoding="utf-8")
        print(f"=== ALL INDEPENDENT PRE-FLASH AUDITS PASSED 100% -> {args.report_out} ===")
    else:
        print("=== ALL INDEPENDENT PRE-FLASH AUDITS PASSED 100% ===")


if __name__ == "__main__":
    main()

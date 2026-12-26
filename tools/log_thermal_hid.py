#!/usr/bin/env python3
"""
LG UltraGear 32GS95UE — Strictly READ-ONLY USB HID Thermal & Fan Telemetry Logger

Safety guarantees (enforced unconditionally at runtime — never via assert):
  - Uses ONLY read-only NXP MCU HID Interrupt opcodes:
      * 0xD1 (sub=0, len=0): Get Scaler + NXP firmware versions (auto-detects interface)
      * 0xDE (sub=0, len=0): Read Fan Telemetry (board I2C 0x48 temp_C, cur_duty,
        derived LUT metric, auto/manual byte, fan_en, fixed tag 0x09)
  - Contains ZERO write opcodes (no 0xDF fan write, no 0xC7/0xCD LED write,
    no Feature SET_REPORT 'save'/'reset', zero EEPROM/flash writes).
  - Enforces strict 65-byte Windows unnumbered HID report validation (Report ID 0x00)
    and full packet whitelist verification inside both packet builder and transport.
  - Note: NXP 0xDE byte 2 (rpm_metric) is derived from cur_duty via LUT at 0x1725C
    (600 // LUT[duty // 5]); it is NOT a tachometer measurement of rotor rotation.
  - Pure Python standard library + Windows Win32 SetupAPI/HID via ctypes.

Usage examples (run by user on Windows with monitor USB upstream cable connected):
  python log_thermal_hid.py --probe-only
  python log_thermal_hid.py --interval 2 --duration 600 --csv thermal_baseline.csv
"""

from __future__ import annotations

import argparse
import csv
import ctypes
from ctypes import wintypes
import datetime as dt
import pathlib
import sys
import time

VID_LG = 0x043E
PID_32GS95UE = 0x9A8A
USAGE_PAGES = (0xFF00, 0xFF01)  # MI_00 & MI_01 vendor-defined HID interfaces
EXPECTED_WIN_REPORT_LEN = 65    # Report ID 0x00 + 64-byte unnumbered HID payload
ALLOWED_OPCODES = frozenset((0xD1, 0xDE))
HIDP_STATUS_SUCCESS = 0x00110000

# Verified NXP 0xDE lookup table at 0x0001725C (indexed by cur_duty // 5)
NXP_DE_LUT = (
    0, 0, 291, 200, 112, 90, 71, 60, 53, 50, 42,
    40, 33, 30, 29, 28, 28, 26, 25, 24, 23,
)

# Commissioning reference bands (advisory display only — NEVER sent to hardware!)
COMMISSIONING_BANDS = (
    (65, 95), (60, 88), (55, 78), (50, 68),
    (45, 58), (40, 50), (35, 45), (0, 40),
)


def advisory_duty(temp_c: int) -> int:
    if temp_c == 0 or temp_c >= 85:
        return 95
    for thresh, duty in COMMISSIONING_BANDS:
        if temp_c >= thresh:
            return duty
    return 40


def expected_lut_rpm_metric(cur_duty: int) -> int | None:
    """Compute exact NXP 0xDE derived metric: 600 // NXP_DE_LUT[cur_duty // 5]."""
    idx = cur_duty // 5
    if 0 <= idx < len(NXP_DE_LUT):
        denom = NXP_DE_LUT[idx]
        return (600 // denom) if denom > 0 else 0
    return None


def validate_readonly_report(report_out: bytes) -> None:
    """Unconditional transport-level guard: permits ONLY read-only 0xD1 / 0xDE queries."""
    if not isinstance(report_out, (bytes, bytearray)):
        raise TypeError("report_out must be bytes")
    if len(report_out) != EXPECTED_WIN_REPORT_LEN:
        raise ValueError(f"Expected {EXPECTED_WIN_REPORT_LEN}-byte Windows HID report, got {len(report_out)}")
    if report_out[0] != 0x00:
        raise ValueError(f"Expected Report ID 0x00, got 0x{report_out[0]:02X}")
    raw = report_out[1:]
    if raw[0:2] != b"SC":
        raise ValueError("Invalid NXP packet header (expected 'SC')")
    op, sub, plen = raw[2], raw[3], raw[4]
    if op not in ALLOWED_OPCODES:
        raise ValueError(f"Blocked non-read-only opcode: 0x{op:02X}")
    if sub != 0x00 or plen != 0x00:
        raise ValueError(f"Unexpected telemetry query parameters: sub=0x{sub:02X}, len={plen}")
    chk = 0
    for b in raw[:5]:
        chk ^= b
    if raw[5] != chk or raw[6:8] != b"ED" or any(b != 0 for b in raw[8:]):
        raise ValueError("Invalid NXP packet checksum/terminator/padding")


def build_nxp_packet(opcode: int, sub: int = 0x00, payload: bytes = b"") -> bytes:
    """
    Build a 65-byte Windows HID Interrupt OUT report (Report ID 0x00 + 64-byte payload)
    using verified NXP FUN_0000d3f0 framing:
      'S' 'C' <op> <sub> <len> <payload...> <xor(0..4+len)> 'E' 'D'
    """
    if opcode not in ALLOWED_OPCODES:
        raise ValueError(f"Blocked non-read-only opcode: 0x{opcode:02X}")
    if sub != 0x00 or payload:
        raise ValueError(f"Read-only telemetry queries require sub=0 and empty payload (got sub={sub}, len={len(payload)})")
    body = bytearray([0x53, 0x43, opcode & 0xFF, 0x00, 0x00])
    chk = 0
    for b in body:
        chk ^= b
    body.extend([chk, 0x45, 0x44])
    body.extend(b"\x00" * (64 - len(body)))
    report = bytes([0x00]) + bytes(body)
    validate_readonly_report(report)
    return report


def parse_nxp_reply(
    buf: bytes,
    expected_op: int,
    expected_sub: int = 0x00,
    expected_len: int = 6,
) -> bytes | None:
    """
    Parse 65-byte (Report ID 0x00 + 64B) or 64-byte NXP FUN_0000e344 response:
      'R' <op> <sub> <len> <data...> <xor(0..3+len)>
    """
    if len(buf) == EXPECTED_WIN_REPORT_LEN and buf[0] == 0x00:
        raw = buf[1:65]
    elif len(buf) == 64:
        raw = buf
    else:
        return None
    if raw[0] != 0x52 or raw[1] != (expected_op & 0xFF) or raw[2] != (expected_sub & 0xFF):
        return None
    mlen = raw[3]
    if mlen != expected_len or (4 + mlen >= len(raw)):
        return None
    chk = 0
    for b in raw[: 4 + mlen]:
        chk ^= b
    if chk != raw[4 + mlen]:
        return None
    return bytes(raw[4 : 4 + mlen])


# ==============================================================================
# Pure-Win32 ctypes HID Transport (No external packages required on Windows)
# ==============================================================================

if sys.platform == "win32":
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    hid_dll = ctypes.WinDLL("hid", use_last_error=True)

    DIGCF_PRESENT = 0x00000002
    DIGCF_DEVICEINTERFACE = 0x00000010
    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    OPEN_EXISTING = 3
    FILE_FLAG_OVERLAPPED = 0x40000000
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    ERROR_IO_PENDING = 997
    WAIT_OBJECT_0 = 0x00000000

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("InterfaceClassGuid", GUID),
            ("Flags", wintypes.DWORD),
            ("Reserved", ctypes.c_size_t),
        ]

    class HIDD_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("Size", wintypes.ULONG),
            ("VendorID", wintypes.USHORT),
            ("ProductID", wintypes.USHORT),
            ("VersionNumber", wintypes.USHORT),
        ]

    class HIDP_CAPS(ctypes.Structure):
        _fields_ = [
            ("Usage", wintypes.USHORT),
            ("UsagePage", wintypes.USHORT),
            ("InputReportByteLength", wintypes.USHORT),
            ("OutputReportByteLength", wintypes.USHORT),
            ("FeatureReportByteLength", wintypes.USHORT),
            ("Reserved", wintypes.USHORT * 17),
            ("NumberLinkCollectionNodes", wintypes.USHORT),
            ("NumberInputButtonCaps", wintypes.USHORT),
            ("NumberInputValueCaps", wintypes.USHORT),
            ("NumberInputDataIndices", wintypes.USHORT),
            ("NumberOutputButtonCaps", wintypes.USHORT),
            ("NumberOutputValueCaps", wintypes.USHORT),
            ("NumberOutputDataIndices", wintypes.USHORT),
            ("NumberFeatureButtonCaps", wintypes.USHORT),
            ("NumberFeatureValueCaps", wintypes.USHORT),
            ("NumberFeatureDataIndices", wintypes.USHORT),
        ]

    class OVERLAPPED(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t),
            ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    hid_dll.HidD_GetHidGuid.argtypes = [ctypes.POINTER(GUID)]
    hid_dll.HidD_GetAttributes.argtypes = [wintypes.HANDLE, ctypes.POINTER(HIDD_ATTRIBUTES)]
    hid_dll.HidD_GetAttributes.restype = wintypes.BOOLEAN
    hid_dll.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    hid_dll.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
    hid_dll.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
    hid_dll.HidD_FreePreparsedData.restype = wintypes.BOOLEAN
    hid_dll.HidD_FlushQueue.argtypes = [wintypes.HANDLE]
    hid_dll.HidD_FlushQueue.restype = wintypes.BOOLEAN
    hid_dll.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
    hid_dll.HidP_GetCaps.restype = wintypes.LONG

    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID),
        wintypes.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
    ]
    setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CancelIo.argtypes = [wintypes.HANDLE]
    kernel32.CancelIo.restype = wintypes.BOOL
    if hasattr(kernel32, "CancelIoEx"):
        kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(OVERLAPPED)]
        kernel32.CancelIoEx.restype = wintypes.BOOL
    kernel32.GetOverlappedResult.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
    ]
    kernel32.GetOverlappedResult.restype = wintypes.BOOL
    kernel32.WriteFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(OVERLAPPED),
    ]
    kernel32.WriteFile.restype = wintypes.BOOL
    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(OVERLAPPED),
    ]
    kernel32.ReadFile.restype = wintypes.BOOL


class Win32HidDevice:
    def __init__(self, path: str, usage_page: int, in_len: int, out_len: int) -> None:
        if in_len != EXPECTED_WIN_REPORT_LEN or out_len != EXPECTED_WIN_REPORT_LEN:
            raise ValueError(
                f"Unexpected LG HID report lengths (in={in_len}, out={out_len}; expected {EXPECTED_WIN_REPORT_LEN})"
            )
        self.path = path
        self.usage_page = usage_page
        self.in_len = in_len
        self.out_len = out_len
        self.handle = kernel32.CreateFileW(
            path,
            GENERIC_READ | GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_OVERLAPPED,
            None,
        )
        if self.handle == INVALID_HANDLE_VALUE:
            raise OSError(f"CreateFileW failed for {path} (err={ctypes.get_last_error()})")

    def close(self) -> None:
        if self.handle and self.handle != INVALID_HANDLE_VALUE:
            kernel32.CloseHandle(self.handle)
            self.handle = None

    def _cancel_and_drain(self, ov: OVERLAPPED) -> None:
        cancelled = False
        if hasattr(kernel32, "CancelIoEx"):
            cancelled = bool(kernel32.CancelIoEx(self.handle, ctypes.byref(ov)))
        if not cancelled:
            kernel32.CancelIo(self.handle)
        xfer = wintypes.DWORD(0)
        # Drain IRP completion before releasing overlapped buffers
        kernel32.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(xfer), True)

    def _io_wait(self, ov: OVERLAPPED, timeout_ms: int) -> int:
        wr = kernel32.WaitForSingleObject(ov.hEvent, timeout_ms)
        if wr != WAIT_OBJECT_0:
            self._cancel_and_drain(ov)
            return -1
        xfer = wintypes.DWORD(0)
        if not kernel32.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(xfer), False):
            return -1
        return xfer.value

    def xfer(self, report_out: bytes, timeout_ms: int = 500) -> bytes | None:
        # Unconditional transport-level read-only enforcement
        validate_readonly_report(report_out)
        if self.out_len != EXPECTED_WIN_REPORT_LEN or self.in_len != EXPECTED_WIN_REPORT_LEN:
            raise ValueError("Invalid HID report dimensions on open handle")

        out_buf = ctypes.create_string_buffer(report_out, EXPECTED_WIN_REPORT_LEN)
        ev_w = kernel32.CreateEventW(None, True, False, None)
        ev_r = kernel32.CreateEventW(None, True, False, None)
        if not ev_w or not ev_r:
            if ev_w:
                kernel32.CloseHandle(ev_w)
            if ev_r:
                kernel32.CloseHandle(ev_r)
            return None
        try:
            # Flush any stale queued input reports before sending our query
            hid_dll.HidD_FlushQueue(self.handle)

            ov_w = OVERLAPPED(hEvent=ev_w)
            written = wintypes.DWORD(0)
            ok = kernel32.WriteFile(
                self.handle, out_buf, EXPECTED_WIN_REPORT_LEN, ctypes.byref(written), ctypes.byref(ov_w)
            )
            if not ok:
                if ctypes.get_last_error() != ERROR_IO_PENDING:
                    return None
                n_w = self._io_wait(ov_w, timeout_ms)
                if n_w != EXPECTED_WIN_REPORT_LEN:
                    return None
            elif written.value != EXPECTED_WIN_REPORT_LEN:
                return None

            in_buf = ctypes.create_string_buffer(EXPECTED_WIN_REPORT_LEN)
            ov_r = OVERLAPPED(hEvent=ev_r)
            read_n = wintypes.DWORD(0)
            ok = kernel32.ReadFile(
                self.handle, in_buf, EXPECTED_WIN_REPORT_LEN, ctypes.byref(read_n), ctypes.byref(ov_r)
            )
            if not ok:
                if ctypes.get_last_error() != ERROR_IO_PENDING:
                    return None
                n_r = self._io_wait(ov_r, timeout_ms)
                if n_r != EXPECTED_WIN_REPORT_LEN:
                    return None
                return in_buf.raw[:n_r]
            if read_n.value != EXPECTED_WIN_REPORT_LEN:
                return None
            return in_buf.raw[: read_n.value]
        finally:
            kernel32.CloseHandle(ev_w)
            kernel32.CloseHandle(ev_r)


def enumerate_lg_hid_interfaces() -> list[tuple[str, int, int, int]]:
    if sys.platform != "win32":
        raise RuntimeError("Win32 HID transport requires Windows.")
    hid_guid = GUID()
    hid_dll.HidD_GetHidGuid(ctypes.byref(hid_guid))
    hdev = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(hid_guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if hdev == INVALID_HANDLE_VALUE:
        raise OSError("SetupDiGetClassDevsW failed")

    found: list[tuple[str, int, int, int]] = []
    try:
        idx = 0
        cb_detail_hdr = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        while True:
            did = SP_DEVICE_INTERFACE_DATA(cbSize=ctypes.sizeof(SP_DEVICE_INTERFACE_DATA))
            if not setupapi.SetupDiEnumDeviceInterfaces(hdev, None, ctypes.byref(hid_guid), idx, ctypes.byref(did)):
                break
            idx += 1
            req = wintypes.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(did), None, 0, ctypes.byref(req), None)
            if req.value <= cb_detail_hdr:
                continue
            buf = ctypes.create_string_buffer(req.value)
            ctypes.memmove(buf, ctypes.byref(wintypes.DWORD(cb_detail_hdr)), 4)
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdev, ctypes.byref(did), buf, req.value, None, None
            ):
                continue
            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)

            h = kernel32.CreateFileW(path, 0, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
            if h == INVALID_HANDLE_VALUE:
                continue
            try:
                attr = HIDD_ATTRIBUTES(Size=ctypes.sizeof(HIDD_ATTRIBUTES))
                if not hid_dll.HidD_GetAttributes(h, ctypes.byref(attr)):
                    continue
                if attr.VendorID != VID_LG or attr.ProductID != PID_32GS95UE:
                    continue
                ppd = ctypes.c_void_p()
                if not hid_dll.HidD_GetPreparsedData(h, ctypes.byref(ppd)):
                    continue
                try:
                    caps = HIDP_CAPS()
                    status = hid_dll.HidP_GetCaps(ppd, ctypes.byref(caps))
                    if (status & 0xFFFFFFFF) != HIDP_STATUS_SUCCESS:
                        continue
                    if (
                        caps.UsagePage in USAGE_PAGES
                        and caps.InputReportByteLength == EXPECTED_WIN_REPORT_LEN
                        and caps.OutputReportByteLength == EXPECTED_WIN_REPORT_LEN
                    ):
                        found.append((path, caps.UsagePage, caps.InputReportByteLength, caps.OutputReportByteLength))
                finally:
                    hid_dll.HidD_FreePreparsedData(ppd)
            finally:
                kernel32.CloseHandle(h)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)
    return found


def open_nxp_telemetry_interface(usage_page_filter: int | None = None) -> tuple[Win32HidDevice, bytes]:
    cands = enumerate_lg_hid_interfaces()
    if not cands:
        raise RuntimeError(
            "No LG 32GS95UE HID interfaces (VID_043E&PID_9A8A, 65B reports) found. "
            "Check the USB-B upstream cable to your PC."
        )
    pkt_d1 = build_nxp_packet(0xD1)
    for path, up, in_len, out_len in cands:
        if usage_page_filter is not None and up != usage_page_filter:
            continue
        try:
            dev = Win32HidDevice(path, up, in_len, out_len)
        except (OSError, ValueError):
            continue
        resp = dev.xfer(pkt_d1, timeout_ms=400)
        if resp:
            payload = parse_nxp_reply(resp, expected_op=0xD1, expected_sub=0x00, expected_len=6)
            if payload is not None:
                return dev, payload
        dev.close()
    raise RuntimeError(
        "Found VID_043E&PID_9A8A HID interfaces, but none answered read-only 0xD1 version query. "
        "Close OnScreen Control / LG UltraGear Control Center if holding the interface exclusively."
    )


def parse_de_telemetry_payload(pl: bytes) -> dict | None:
    """Decode validated 6-byte NXP 0xDE telemetry payload (requires fixed tag == 0x09)."""
    if len(pl) != 6:
        return None
    temp_c, cur_duty, rpm_metric, auto_manual, fan_en, tag = pl
    if tag != 0x09:
        return None
    exp_rpm = expected_lut_rpm_metric(cur_duty)
    return {
        "temp_c": temp_c,
        "cur_duty": cur_duty,
        "rpm_metric": rpm_metric,
        "expected_lut_rpm": exp_rpm,
        "lut_match": (exp_rpm is not None and rpm_metric == exp_rpm),
        "auto_manual": auto_manual,
        "fan_en": fan_en,
        "tag": tag,
        "advisory_v3_duty": advisory_duty(temp_c),
    }


def read_fan_telemetry(dev: Win32HidDevice) -> dict | None:
    resp = dev.xfer(build_nxp_packet(0xDE), timeout_ms=500)
    if not resp:
        return None
    pl = parse_nxp_reply(resp, expected_op=0xDE, expected_sub=0x00, expected_len=6)
    if pl is None:
        return None
    return parse_de_telemetry_payload(pl)


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Read-only USB HID thermal & fan telemetry logger for LG 32GS95UE (opcodes 0xD1/0xDE only)."
    )
    ap.add_argument("--probe-only", action="store_true", help="Read FW versions + 1 telemetry sample and exit.")
    ap.add_argument("--interval", type=float, default=2.0, help="Polling interval in seconds (default: 2.0).")
    ap.add_argument("--duration", type=float, default=0.0, help="Duration in seconds (0 = until Ctrl+C).")
    ap.add_argument("--csv", type=pathlib.Path, default=None, help="Optional CSV output path.")
    ap.add_argument("--overwrite", action="store_true", help="Allow overwriting an existing --csv file.")
    ap.add_argument("--append", action="store_true", help="Append to an existing --csv file instead of creating new.")
    ap.add_argument("--usage-page", type=lambda s: int(s, 0), default=None, help="Optional filter (0xFF00 or 0xFF01).")
    args = ap.parse_args()

    if args.csv and args.csv.exists() and not (args.overwrite or args.append):
        raise SystemExit(
            f"Refusing to overwrite existing CSV: {args.csv} (pass --append or --overwrite explicitly)."
        )

    dev, ver = open_nxp_telemetry_interface(args.usage_page)
    probe_ok = False
    try:
        print(
            f"[OK] Connected read-only on UsagePage 0x{dev.usage_page:04X} | "
            f"Scaler v{ver[0]}.{ver[1]:02d} | NXP v{ver[4]}.{ver[5]:02d}"
        )
        print("Timestamp               | Temp(C) | CurDuty | RPM_LUT (Exp) | Mode   | FanEn | Tag  | Advisory")
        print("-" * 96)

        csv_f = None
        writer = None
        if args.csv:
            args.csv.parent.mkdir(parents=True, exist_ok=True)
            need_hdr = (not args.append) or (not args.csv.exists()) or (args.csv.stat().st_size == 0)
            csv_f = args.csv.open("a" if args.append else "w", newline="", encoding="utf-8")
            writer = csv.writer(csv_f)
            if need_hdr:
                writer.writerow([
                    "timestamp", "elapsed_s", "temp_c", "cur_duty_pct",
                    "rpm_metric", "expected_lut_rpm", "lut_match",
                    "auto_manual", "fan_en", "tag_hex", "advisory_duty_pct",
                ])

        t0 = time.monotonic()
        t_cnt = 0
        t_min = 999
        t_max = -999
        t_sum = 0
        try:
            while True:
                now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                elapsed = time.monotonic() - t0
                sample = read_fan_telemetry(dev)
                if sample is None:
                    print(f"{now_str} | [WARN] 0xDE timeout / bad checksum / invalid tag")
                else:
                    probe_ok = True
                    mode_s = "MANUAL" if sample["auto_manual"] == 1 else "AUTO"
                    exp_s = str(sample["expected_lut_rpm"]) if sample["expected_lut_rpm"] is not None else "?"
                    rpm_col = f"{sample['rpm_metric']:3d} ({exp_s:>3s}{' ' if sample['lut_match'] else '!'})"
                    print(
                        f"{now_str} | {sample['temp_c']:5d} C | {sample['cur_duty']:6d}% | "
                        f"{rpm_col:13s} | {mode_s:6s} | {sample['fan_en']:5d} | "
                        f"0x{sample['tag']:02X} | {sample['advisory_v3_duty']:7d}%"
                    )
                    tc = sample["temp_c"]
                    if 1 <= tc <= 120:
                        t_cnt += 1
                        t_sum += tc
                        if tc < t_min:
                            t_min = tc
                        if tc > t_max:
                            t_max = tc
                    if writer:
                        writer.writerow([
                            now_str, f"{elapsed:.1f}", tc, sample["cur_duty"],
                            sample["rpm_metric"], sample["expected_lut_rpm"], int(sample["lut_match"]),
                            sample["auto_manual"], sample["fan_en"], f"0x{sample['tag']:02X}",
                            sample["advisory_v3_duty"],
                        ])
                        csv_f.flush()
                if args.probe_only or (args.duration > 0 and elapsed >= args.duration):
                    break
                time.sleep(max(0.5, args.interval))
        except KeyboardInterrupt:
            pass
        finally:
            if csv_f:
                csv_f.close()
            if t_cnt > 0:
                print("-" * 96)
                print(f"Summary ({t_cnt} valid samples): min={t_min} C, avg={t_sum / t_cnt:.1f} C, max={t_max} C")
    finally:
        dev.close()

    if args.probe_only and not probe_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()

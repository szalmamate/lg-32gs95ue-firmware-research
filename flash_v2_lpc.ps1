[CmdletBinding()]
param(
    [ValidateSet("StageAB","StageA")]
    [string]$Variant = "StageAB",
    [string]$FirmwareDir = $PSScriptRoot,
    [string]$LpcDllPath = "C:\Program Files (x86)\LG Electronics\OnScreen Control\bin\lpcusbsio.dll",
    [switch]$CheckOnly,
    [switch]$TestKeepAlive,
    [switch]$Flash,
    [int]$ChunkKB = 64,
    [int]$PauseMs = 0,
    [int]$PollMs  = 2000
)

$ErrorActionPreference = "Stop"

# lpcusbsio.dll is 32-bit x86; automatically re-run inside 32-bit PowerShell if launched in 64-bit
if ([IntPtr]::Size -ne 4) {
    $fwd = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $PSCommandPath, "-Variant", $Variant,
             "-FirmwareDir", $FirmwareDir, "-LpcDllPath", $LpcDllPath,
             "-ChunkKB", $ChunkKB, "-PauseMs", $PauseMs, "-PollMs", $PollMs)
    if ($CheckOnly)     { $fwd += "-CheckOnly" }
    if ($TestKeepAlive) { $fwd += "-TestKeepAlive" }
    if ($Flash)         { $fwd += "-Flash" }
    & "$env:WINDIR\SysWOW64\WindowsPowerShell\v1.0\powershell.exe" @fwd
    exit $LASTEXITCODE
}

if (-not $CheckOnly -and -not $TestKeepAlive -and -not $Flash) {
    Write-Host "Specify -CheckOnly, -TestKeepAlive (30s zero-write mount test), or -Flash." -ForegroundColor Yellow
    exit 1
}

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    throw "Please run this script from an Administrator Windows PowerShell window."
}

if ($Variant -eq "StageA") {
    $ExpectedFile = Join-Path $FirmwareDir "32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageA.bin"
    $ExpectedSha  = "78A98AA56C95020F67F5B6B4FFAF3F44B284DC934E463221180E87C88D406396"
} else {
    $ExpectedFile = Join-Path $FirmwareDir "32GS95UE_MTK_MT9810_V3.9.0(Res1.2)_v2_stageAB_integer.bin"
    $ExpectedSha  = "E5DAEF6860BCCC372ED2F808807931456DDFA2CEA28DF878439356FBEB361232"
}
$ExpectedSize = 11144468

if (-not (Test-Path -LiteralPath $LpcDllPath)) {
    throw "lpcusbsio.dll not found at: $LpcDllPath (install LG OnScreen Control or pass -LpcDllPath)"
}
$LpcDllPath = (Resolve-Path -LiteralPath $LpcDllPath).Path
$OscBinDir  = Split-Path -Parent $LpcDllPath

$oscSvc = Get-Service -Name "OnScreen Control Control Service" -ErrorAction SilentlyContinue
if ($oscSvc -and $oscSvc.Status -ne "Stopped") {
    Write-Host "[INFO] Stopping OnScreen Control Control Service..." -ForegroundColor Yellow
    Stop-Service -Name "OnScreen Control Control Service" -Force
    Start-Sleep -Seconds 2
}
Write-Host "[OK] OnScreen Control Control Service is stopped" -ForegroundColor Green

$lpcDllEsc = $LpcDllPath.Replace('"', '""')
$lpcDirEsc = $OscBinDir.Replace('"', '""')
$csSource = @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;
using Microsoft.Win32.SafeHandles;

public static class LgLpcFlashV3
{
    private const string LpcDll = @"__LPC_DLL_PATH__";

    [StructLayout(LayoutKind.Sequential)]
    public struct I2C_PORTCONFIG
    {
        public uint ClockRate;
        public uint Options;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct PHYSICAL_MONITOR
    {
        public IntPtr hPhysicalMonitor;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]
        public string szPhysicalMonitorDescription;
    }

    private delegate bool MonitorEnumProc(IntPtr hMon, IntPtr hdc, IntPtr lprc, IntPtr dwData);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool SetDllDirectoryW(string lpPathName);

    [DllImport(LpcDll, CallingConvention = CallingConvention.Cdecl)]
    public static extern int I2C_GetDevice(ushort vid, ushort pid, ushort usagePage);

    [DllImport(LpcDll, CallingConvention = CallingConvention.Cdecl)]
    public static extern IntPtr I2C_Open(int index);

    [DllImport(LpcDll, CallingConvention = CallingConvention.Cdecl)]
    public static extern int I2C_Init(IntPtr handle, ref I2C_PORTCONFIG config);

    [DllImport(LpcDll, CallingConvention = CallingConvention.Cdecl)]
    public static extern int I2C_DeviceWrite(IntPtr handle, byte deviceAddress, byte[] txBuff, ushort txSize, byte options);

    [DllImport(LpcDll, CallingConvention = CallingConvention.Cdecl)]
    public static extern int I2C_DeviceRead(IntPtr handle, byte deviceAddress, byte[] rxBuff, ushort rxSize, byte options);

    [DllImport(LpcDll, CallingConvention = CallingConvention.Cdecl)]
    public static extern int I2C_Close(IntPtr handle);

    [DllImport("user32.dll")]
    private static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr lprc, MonitorEnumProc cb, IntPtr data);

    [DllImport("dxva2.dll", SetLastError = true)]
    private static extern bool GetNumberOfPhysicalMonitorsFromHMONITOR(IntPtr hMon, out uint count);

    [DllImport("dxva2.dll", SetLastError = true)]
    private static extern bool GetPhysicalMonitorsFromHMONITOR(IntPtr hMon, uint size, [Out] PHYSICAL_MONITOR[] arr);

    [DllImport("dxva2.dll", SetLastError = true)]
    private static extern bool DestroyPhysicalMonitor(IntPtr hMon);

    [DllImport("dxva2.dll", SetLastError = true)]
    private static extern bool GetVCPFeatureAndVCPFeatureReply(IntPtr hMon, byte code, out uint vct, out uint cur, out uint max);

    [DllImport("dxva2.dll", SetLastError = true)]
    private static extern bool SetVCPFeature(IntPtr hMon, byte code, uint val);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateFileW(
        string name, uint access, uint share, IntPtr sec, uint disp, uint flags, IntPtr tmpl);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool FlushFileBuffers(SafeFileHandle hFile);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool DeviceIoControl(
        SafeFileHandle hDev, uint code, IntPtr inBuf, uint inSz, IntPtr outBuf, uint outSz, out uint ret, IntPtr ovl);

    private static readonly object _ddcLock = new object();
    private static bool _hasDdcMonitor = false;
    private static IntPtr _hDdcMonitor = IntPtr.Zero;
    private static volatile bool _pollActive = false;
    private static Thread _pollThread = null;

    public static IntPtr OpenNxpI2C(out int devIndex, out int initRc)
    {
        SetDllDirectoryW(@"__LPC_DLL_DIR__");
        devIndex = I2C_GetDevice(0x043E, 0x9A8A, 0xFF00);
        initRc = -999;
        if (devIndex < 0) return IntPtr.Zero;

        IntPtr h = I2C_Open(devIndex);
        if (h == IntPtr.Zero) return IntPtr.Zero;

        var cfg = new I2C_PORTCONFIG { ClockRate = 400000, Options = 0 };
        initRc = I2C_Init(h, ref cfg);
        if (initRc < 0)
        {
            I2C_Close(h);
            return IntPtr.Zero;
        }
        return h;
    }

    public static byte[] ReadFwVersionVcpC9(IntPtr h, out int wrRc, out int rdRc)
    {
        byte[] req = new byte[] { 0x51, 0x82, 0x01, 0xC9, 0x75 };
        byte[] rx  = new byte[11];
        wrRc = -1;
        rdRc = -1;
        for (int attempt = 0; attempt < 5; attempt++)
        {
            Array.Clear(rx, 0, rx.Length);
            Thread.Sleep(100);
            wrRc = I2C_DeviceWrite(h, 0x37, req, (ushort)req.Length, 3);
            Thread.Sleep(150);
            rdRc = I2C_DeviceRead(h, 0x37, rx, (ushort)rx.Length, 11);
            if (rx[4] == 0xC9) break;
            Thread.Sleep(200);
        }
        return rx;
    }

    public static int SendVcpF2(IntPtr h, byte lowVal)
    {
        byte chk = (byte)(0x6E ^ 0x51 ^ 0x84 ^ 0x03 ^ 0xF2 ^ 0x00 ^ lowVal);
        byte[] pkt = new byte[] { 0x51, 0x84, 0x03, 0xF2, 0x00, lowVal, chk };
        Thread.Sleep(50);
        int rc = I2C_DeviceWrite(h, 0x37, pkt, (ushort)pkt.Length, 3);
        Thread.Sleep(50);
        return rc;
    }

    public static bool OpenDdcMonitor(out uint fwVer, out uint f2Cur)
    {
        CloseDdcMonitor();
        fwVer = 0;
        f2Cur = 0;
        var all = new List<IntPtr>();
        var descs = new List<string>();

        EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, (hMon, hdc, rect, data) =>
        {
            uint count;
            if (GetNumberOfPhysicalMonitorsFromHMONITOR(hMon, out count) && count > 0)
            {
                var arr = new PHYSICAL_MONITOR[count];
                if (GetPhysicalMonitorsFromHMONITOR(hMon, count, arr))
                {
                    foreach (var pm in arr)
                    {
                        all.Add(pm.hPhysicalMonitor);
                        descs.Add(pm.szPhysicalMonitorDescription ?? "");
                    }
                }
            }
            return true;
        }, IntPtr.Zero);

        for (int idx = 0; idx < all.Count; idx++)
        {
            IntPtr hMon = all[idx];
            if (!_hasDdcMonitor)
            {
                bool okC9 = false, okF2 = false;
                uint curC9 = 0, curF2 = 0;
                for (int attempt = 0; attempt < 5; attempt++)
                {
                    uint vct, cur, max;
                    if (!okC9)
                    {
                        okC9 = GetVCPFeatureAndVCPFeatureReply(hMon, 0xC9, out vct, out cur, out max);
                        if (okC9) curC9 = cur;
                        Thread.Sleep(150);
                    }
                    if (okC9 && !okF2)
                    {
                        okF2 = GetVCPFeatureAndVCPFeatureReply(hMon, 0xF2, out vct, out cur, out max);
                        if (okF2) curF2 = cur;
                        Thread.Sleep(150);
                    }
                    if (okC9 && okF2) break;
                    Thread.Sleep(250);
                }

                if (okC9 && okF2)
                {
                    _hDdcMonitor = hMon;
                    _hasDdcMonitor = true;
                    fwVer = curC9;
                    f2Cur = curF2;
                    Console.WriteLine(string.Format("  [DDC] Mon #{0} ({1}, handle=0x{2:X}): C9=0x{3:X4} F2=0x{4:X4}",
                        idx, descs[idx], hMon.ToInt64(), curC9, curF2));
                    continue;
                }
            }
            try { DestroyPhysicalMonitor(hMon); } catch { }
        }
        return _hasDdcMonitor;
    }

    public static void CloseDdcMonitor()
    {
        lock (_ddcLock)
        {
            if (_hasDdcMonitor)
            {
                try { DestroyPhysicalMonitor(_hDdcMonitor); } catch { }
                _hDdcMonitor = IntPtr.Zero;
                _hasDdcMonitor = false;
            }
        }
    }

    public static void StartVcpF2Polling(int intervalMs)
    {
        StopVcpF2Polling();
        if (!_hasDdcMonitor) return;
        _pollActive = true;
        var sw = Stopwatch.StartNew();
        _pollThread = new Thread(() =>
        {
            uint lastVal = 0xFFFFFFFF;
            int n = 0;
            while (_pollActive)
            {
                uint vct = 0, cur = 0, max = 0;
                bool ok = false;
                int err = 0;
                lock (_ddcLock)
                {
                    if (_hasDdcMonitor)
                    {
                        ok = GetVCPFeatureAndVCPFeatureReply(_hDdcMonitor, 0xF2, out vct, out cur, out max);
                        if (!ok) err = Marshal.GetLastWin32Error();
                    }
                }
                n++;
                if (!ok)
                {
                    Console.WriteLine(string.Format("  [KeepAlive #{0} t={1:N1}s] DDC GetVCP(0xF2) FAIL (err=0x{2:X8})", n, sw.Elapsed.TotalSeconds, err));
                }
                else if (cur != lastVal || n == 1 || (n % 5 == 0))
                {
                    Console.WriteLine(string.Format("  [KeepAlive #{0} t={1:N1}s] DDC GetVCP(0xF2) = 0x{2:X4} (max=0x{3:X4})", n, sw.Elapsed.TotalSeconds, cur, max));
                    lastVal = cur;
                }
                int slept = 0;
                while (_pollActive && slept < intervalMs)
                {
                    Thread.Sleep(100);
                    slept += 100;
                }
            }
        });
        _pollThread.IsBackground = true;
        _pollThread.Start();
    }

    public static void StopVcpF2Polling()
    {
        _pollActive = false;
        if (_pollThread != null)
        {
            try { _pollThread.Join(3000); } catch { }
            _pollThread = null;
        }
    }

    public static bool SendVcpF2OverDdc(uint val, out int win32Err)
    {
        win32Err = 0;
        if (!_hasDdcMonitor) return false;
        lock (_ddcLock)
        {
            for (int attempt = 0; attempt < 3; attempt++)
            {
                if (SetVCPFeature(_hDdcMonitor, 0xF2, val)) return true;
                win32Err = Marshal.GetLastWin32Error();
                Thread.Sleep(150);
            }
            return false;
        }
    }

    public static void FlushAndDismount(string driveRoot)
    {
        string volPath = "\\\\.\\" + driveRoot.TrimEnd('\\');
        const uint GENERIC_READ = 0x80000000;
        const uint GENERIC_WRITE = 0x40000000;
        const uint FILE_SHARE_READ = 1;
        const uint FILE_SHARE_WRITE = 2;
        const uint OPEN_EXISTING = 3;
        const uint FSCTL_LOCK_VOLUME = 0x00090018;
        const uint FSCTL_DISMOUNT_VOLUME = 0x00090020;

        using (var h = CreateFileW(volPath, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, IntPtr.Zero, OPEN_EXISTING, 0, IntPtr.Zero))
        {
            if (h.IsInvalid)
                throw new Exception("Failed to open volume " + volPath + " (Win32 error " + Marshal.GetLastWin32Error() + ")");
            FlushFileBuffers(h);
            uint br;
            bool locked = false;
            for (int i = 0; i < 8; i++)
            {
                if (DeviceIoControl(h, FSCTL_LOCK_VOLUME, IntPtr.Zero, 0, IntPtr.Zero, 0, out br, IntPtr.Zero))
                {
                    locked = true;
                    break;
                }
                Thread.Sleep(500);
            }
            if (!locked)
                throw new Exception("Could not lock volume " + volPath + " (close any Explorer windows showing it).");
            if (!DeviceIoControl(h, FSCTL_DISMOUNT_VOLUME, IntPtr.Zero, 0, IntPtr.Zero, 0, out br, IntPtr.Zero))
                throw new Exception("FSCTL_DISMOUNT_VOLUME failed on " + volPath + " (Win32 error " + Marshal.GetLastWin32Error() + ")");
        }
    }
}
'@.Replace('__LPC_DLL_PATH__', $lpcDllEsc).Replace('__LPC_DLL_DIR__', $lpcDirEsc)
Add-Type -TypeDefinition $csSource

function Find-LgMscDrive {
    $disks = Get-CimInstance Win32_DiskDrive -ErrorAction SilentlyContinue
    foreach ($d in $disks) {
        if ($null -eq $d.Size -or $d.Size -le 0 -or $d.Size -gt 64MB) { continue }
        $matched = $false
        $curId = $d.PNPDeviceID
        for ($hop = 0; $hop -lt 3; $hop++) {
            if ($curId -match 'VID_043E' -and $curId -match 'PID_9C29') { $matched = $true; break }
            $p = Get-PnpDeviceProperty -InstanceId $curId -KeyName 'DEVPKEY_Device_Parent' -ErrorAction SilentlyContinue
            if (-not $p -or -not $p.Data) { break }
            $curId = [string]$p.Data
        }
        if ($matched) {
            $parts = Get-CimAssociatedInstance -InputObject $d -ResultClassName Win32_DiskPartition -ErrorAction SilentlyContinue
            foreach ($part in $parts) {
                $lds = Get-CimAssociatedInstance -InputObject $part -ResultClassName Win32_LogicalDisk -ErrorAction SilentlyContinue
                foreach ($ld in $lds) {
                    if ($ld.DeviceID) {
                        return [pscustomobject]@{
                            Drive  = $ld.DeviceID
                            Size   = $d.Size
                            Free   = $ld.FreeSpace
                            Parent = $curId
                            PnpId  = $d.PNPDeviceID
                        }
                    }
                }
            }
        }
    }
    return $null
}

# 1. Verify patched v2 binary integrity
if (-not (Test-Path -LiteralPath $ExpectedFile)) {
    throw "Patched firmware file not found: $ExpectedFile"
}
$fi = Get-Item -LiteralPath $ExpectedFile
if ($fi.Length -ne $ExpectedSize) {
    throw "Unexpected firmware size: $($fi.Length) (expected $ExpectedSize)"
}
$srcSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $ExpectedFile).Hash.ToUpperInvariant()
$srcMd5 = (Get-FileHash -Algorithm MD5    -LiteralPath $ExpectedFile).Hash.ToUpperInvariant()
if ($srcSha -ne $ExpectedSha) {
    throw "Firmware SHA-256 mismatch! Got $srcSha, expected $ExpectedSha"
}
Write-Host "[OK] v2 ($Variant) firmware verified ($($fi.Name), $($fi.Length) B, SHA-256 OK)" -ForegroundColor Green

# 2. Open DisplayPort/HDMI DDC/CI handle (dxva2.dll) for VCP 0xF2 keepalive
[uint32]$ddcFw = 0
[uint32]$ddcF2 = 0
if (-not [LgLpcFlashV3]::OpenDdcMonitor([ref]$ddcFw, [ref]$ddcF2)) {
    throw "Failed to open DDC/CI handle for VCP 0xC9/0xF2 via dxva2.dll."
}
Write-Host ("[OK] DDC/CI monitor opened (VCP 0xC9=0x{0:X4}, VCP 0xF2=0x{1:X4})" -f $ddcFw, $ddcF2) -ForegroundColor Green

# 3. Open NXP I2C bridge via lpcusbsio.dll and verify VCP 0xC9
[int]$devIdx = -1
[int]$initRc = -999
$h = [LgLpcFlashV3]::OpenNxpI2C([ref]$devIdx, [ref]$initRc)
if ($h -eq [IntPtr]::Zero) {
    [LgLpcFlashV3]::CloseDdcMonitor()
    throw "Failed to open/init NXP I2C bridge (VID_043E&PID_9A8A). devIndex=$devIdx initRc=$initRc."
}
Write-Host "[OK] lpcusbsio.dll opened NXP I2C bridge (index=$devIdx, initRc=$initRc, 400 kHz)" -ForegroundColor Green

try {
    [int]$wrRc = 0; [int]$rdRc = 0
    $rx = [LgLpcFlashV3]::ReadFwVersionVcpC9($h, [ref]$wrRc, [ref]$rdRc)
    $hexStr = ($rx | ForEach-Object { "{0:X2}" -f $_ }) -join " "
    $chk = 0x50
    for ($i = 0; $i -lt 10; $i++) { $chk = $chk -bxor $rx[$i] }
    if ($chk -ne $rx[10] -or $rx[4] -ne 0xC9) {
        throw ("NXP I2C VCP 0xC9 mismatch: Raw=[$hexStr]")
    }
    $fwMajor = $rx[8]
    $fwMinor = $rx[9]
    Write-Host ("[OK] Live MT9810 FW over NXP I2C (0x37): v{0}.{1:X2} (0x{0:X2}{1:X2})" -f $fwMajor, $fwMinor) -ForegroundColor Green

    if ($CheckOnly) {
        Write-Host "`n[CHECK-ONLY COMPLETE] Both DDC/CI and NXP I2C verified. Zero writes were sent." -ForegroundColor Green
        return
    }

    if ($TestKeepAlive) {
        Write-Host "`n=== ZERO-WRITE 30s KEEPALIVE TEST (PollMs=$PollMs) ===" -ForegroundColor Cyan
        Write-Host "[0/3] Starting background DDC/CI VCP 0xF2 keepalive thread..." -ForegroundColor Cyan
        [LgLpcFlashV3]::StartVcpF2Polling($PollMs)
        Start-Sleep -Milliseconds 1000

        $tMount = [System.Diagnostics.Stopwatch]::StartNew()
        Write-Host "[1/3] Sending VCP 0xF2 = 0x0007 then 0x0005..." -ForegroundColor Cyan
        [LgLpcFlashV3]::SendVcpF2($h, 0x07) | Out-Null
        Start-Sleep -Milliseconds 1000
        [LgLpcFlashV3]::SendVcpF2($h, 0x05) | Out-Null
        Start-Sleep -Milliseconds 5000

        $msc = $null
        for ($t = 0; $t -lt 20; $t++) {
            $msc = Find-LgMscDrive
            if ($msc) { break }
            Start-Sleep -Seconds 1
        }
        if (-not $msc) { throw "PID_9C29 did not mount during keepalive test." }
        $drive = $msc.Drive
        Write-Host ("[2/3] Mounted {0} at t={1:N1}s. Monitoring drive stability for 30s (zero writes)..." -f $drive, $tMount.Elapsed.TotalSeconds) -ForegroundColor Green

        $stayed = $true
        for ($s = 1; $s -le 30; $s++) {
            Start-Sleep -Seconds 1
            $alive = Test-Path -LiteralPath "$drive\"
            if (-not $alive) {
                Write-Host ("  [FAIL] {0} vanished at t={1:N1}s (after {2}s mounted)" -f $drive, $tMount.Elapsed.TotalSeconds, $s) -ForegroundColor Red
                $stayed = $false
                break
            }
            if ($s % 5 -eq 0) {
                Write-Host ("  [OK] {0} still mounted at t={1:N1}s ({2}s mounted)" -f $drive, $tMount.Elapsed.TotalSeconds, $s) -ForegroundColor Green
            }
        }
        [LgLpcFlashV3]::StopVcpF2Polling()
        if ($stayed) {
            Write-Host "[3/3] SUCCESS! Drive stayed mounted past 30s with keepalive active. Sending F2=6 to return to normal mode..." -ForegroundColor Green
            [int]$wErr = 0
            $ok6 = [LgLpcFlashV3]::SendVcpF2OverDdc(6, [ref]$wErr)
            Write-Host "  DDC SetVCPFeature(0xF2, 6) ok=$ok6 err=$wErr"
        }
        return
    }

    Write-Host "`n================ READY TO FLASH v2 ($Variant) (WITH 2s VCP 0xF2 KEEPALIVE) ================" -ForegroundColor Yellow
    Write-Host ("Live FW (NXP I2C) : v{0}.{1:X2}" -f $fwMajor, $fwMinor)
    Write-Host ("New Firmware      : {0}" -f $fi.Name)
    $ans = Read-Host "Type FLASH to begin (anything else aborts)"
    if ($ans -cne "FLASH") {
        Write-Host "Aborted by user." -ForegroundColor Cyan
        return
    }

    # Step 0: Start LG's 2-second VCP 0xF2 polling thread BEFORE switching to MSC mode (matches OSC 0x440)
    Write-Host "`n[0/5] Starting 2,000 ms DDC/CI VCP 0xF2 keepalive thread (matching OnScreen Control 0x440)..." -ForegroundColor Cyan
    [LgLpcFlashV3]::StartVcpF2Polling($PollMs)
    Start-Sleep -Milliseconds 1000

    # Step A: Mount internal NXP storage (VID_043E&PID_9C29)
    $tMount = [System.Diagnostics.Stopwatch]::StartNew()
    Write-Host "[1/5] Sending VCP 0xF2 = 0x0007 over NXP I2C (0x37)..." -ForegroundColor Cyan
    $rc7 = [LgLpcFlashV3]::SendVcpF2($h, 0x07)
    Write-Host "  I2C_DeviceWrite(F2=7) rc = $rc7"
    if ($rc7 -lt 0) { throw "I2C_DeviceWrite(F2=7) failed (rc=$rc7)" }
    Start-Sleep -Milliseconds 1000

    Write-Host "[2/5] Sending VCP 0xF2 = 0x0005 over NXP I2C (0x37)..." -ForegroundColor Cyan
    $rc5 = [LgLpcFlashV3]::SendVcpF2($h, 0x05)
    Write-Host "  I2C_DeviceWrite(F2=5) rc = $rc5"
    if ($rc5 -lt 0) { throw "I2C_DeviceWrite(F2=5) failed (rc=$rc5)" }
    Start-Sleep -Milliseconds 5000

    Write-Host "[3/5] Waiting for LG internal storage drive (VID_043E&PID_9C29, <=64 MB)..." -ForegroundColor Cyan
    $msc = $null
    for ($t = 0; $t -lt 25; $t++) {
        $msc = Find-LgMscDrive
        if ($msc) { break }
        Start-Sleep -Seconds 1
    }
    if (-not $msc) {
        throw "VID_043E&PID_9C29 did not mount within 25s. Nothing was written or flashed."
    }
    $drive = $msc.Drive
    Write-Host ("  Mounted verified LG storage: {0} at t={1:N1}s (Size={2:N0} B)" -f $drive, $tMount.Elapsed.TotalSeconds, $msc.Size) -ForegroundColor Green

    # Step B: Clean drive (or quick-format FAT if needed) + LG's 4-second settle wait
    Write-Host "[4/5] Cleaning $drive and streaming v2 ($Variant) .bin in $ChunkKB KB WriteThrough chunks..." -ForegroundColor Cyan
    $needFormat = $false
    try {
        Get-ChildItem -LiteralPath "$drive\" -Force -ErrorAction Stop | Remove-Item -Recurse -Force -ErrorAction Stop
    } catch {
        Write-Host "  Cleanup warning ($($_.Exception.Message)); will quick-format $drive..." -ForegroundColor Yellow
        $needFormat = $true
    }
    Start-Sleep -Seconds 4

    $ldInfo = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$drive'"
    if ($needFormat -or $null -eq $ldInfo -or $ldInfo.FreeSpace -lt 12MB) {
        Write-Host "  Quick-formatting $drive as FAT..." -ForegroundColor Yellow
        & cmd.exe /c "format $drive /FS:FAT /Q /Y"
        if ($LASTEXITCODE -ne 0) { throw "FAT format failed on $drive" }
        Start-Sleep -Seconds 3
    }

    $destDir = "$drive\LG_MNT"
    New-Item -ItemType Directory -Path $destDir -Force | Out-Null
    $destPath = Join-Path $destDir $fi.Name

    $srcBytes = [System.IO.File]::ReadAllBytes($ExpectedFile)
    $chunkSize = $ChunkKB * 1024
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $dst = New-Object System.IO.FileStream(
        $destPath,
        [System.IO.FileMode]::Create,
        [System.IO.FileAccess]::Write,
        [System.IO.FileShare]::None,
        $chunkSize,
        [System.IO.FileOptions]::WriteThrough
    )
    try {
        $dst.SetLength($srcBytes.Length)
        $offset = 0
        $nextReport = 524288
        while ($offset -lt $srcBytes.Length) {
            $toWrite = [Math]::Min($chunkSize, $srcBytes.Length - $offset)
            $dst.Write($srcBytes, $offset, $toWrite)
            $offset += $toWrite
            if ($PauseMs -gt 0) { Start-Sleep -Milliseconds $PauseMs }
            if ($offset -ge $nextReport -or $offset -eq $srcBytes.Length) {
                $elapsed = [Math]::Max(0.01, $sw.Elapsed.TotalSeconds)
                $kbps = ($offset / 1024.0) / $elapsed
                Write-Host ("  Written {0,6:N2} / {1:N2} MB ({2,5:N1}%) | copy={3:N1}s | total={4:N1}s | {5:N0} KB/s" -f `
                    ($offset / 1MB), ($srcBytes.Length / 1MB), (100.0 * $offset / $srcBytes.Length), `
                    $elapsed, $tMount.Elapsed.TotalSeconds, $kbps)
                $nextReport += 524288
            }
        }
        $dst.Flush($true)
    }
    finally {
        $dst.Dispose()
    }

    Write-Host "  Flushing & dismounting $drive to commit final SPI sectors..."
    [LgLpcFlashV3]::FlushAndDismount($drive)
    Start-Sleep -Seconds 2

    # Fresh read-back hash verification directly from NXP SPI flash
    $dstSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $destPath).Hash.ToUpperInvariant()
    $dstMd5 = (Get-FileHash -Algorithm MD5    -LiteralPath $destPath).Hash.ToUpperInvariant()
    if ($dstSha -ne $srcSha -or $dstMd5 -ne $srcMd5) {
        throw "POST-COPY HASH MISMATCH! Aborting BEFORE handoff (monitor NOT flashed). Src=$srcSha Dst=$dstSha"
    }
    Write-Host "  [OK] Fresh read-back SHA-256 & MD5 match 100% ($dstMd5)" -ForegroundColor Green

    [LgLpcFlashV3]::FlushAndDismount($drive)
    Start-Sleep -Seconds 3

    # Step C: Stop keepalive polling and hand storage back to MT9810 (VCP 0xF2 = 6)
    Write-Host "[5/5] Stopping keepalive and sending VCP 0xF2 = 0x0006 to start update..." -ForegroundColor Yellow
    [LgLpcFlashV3]::StopVcpF2Polling()
    Start-Sleep -Milliseconds 500

    [int]$wErr = 0
    $ddcOk = [LgLpcFlashV3]::SendVcpF2OverDdc(6, [ref]$wErr)
    Write-Host "  DDC/CI SetVCPFeature(0xF2, 6) ok=$ddcOk err=$wErr" -ForegroundColor Yellow

    if (-not $ddcOk) {
        $rc6 = [LgLpcFlashV3]::SendVcpF2($h, 0x06)
        Write-Host "  NXP I2C fallback SendVcpF2(6) rc=$rc6" -ForegroundColor Yellow
    }

    Write-Host "`n=========================================================" -ForegroundColor Green
    Write-Host "COPY VERIFIED & HANDOFF SENT! Watch your monitor screen." -ForegroundColor Green
    Write-Host "DO NOT unplug power, DisplayPort/HDMI, or USB until it finishes and reboots!" -ForegroundColor Red
    Write-Host "=========================================================" -ForegroundColor Green
}
finally {
    [LgLpcFlashV3]::StopVcpF2Polling()
    [LgLpcFlashV3]::CloseDdcMonitor()
    if ($h -ne [IntPtr]::Zero) {
        [LgLpcFlashV3]::I2C_Close($h) | Out-Null
    }
}


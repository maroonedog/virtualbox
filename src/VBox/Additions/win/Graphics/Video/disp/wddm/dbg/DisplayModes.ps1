# SPDX-License-Identifier: GPL-3.0-only
# Windows PowerShell 5.1 or newer. No admin privileges or writes to display settings.
param([switch]$CompareX86)
$ErrorActionPreference = 'Stop'
if (-not ("VBoxProbe.Modes" -as [type])) {
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
namespace VBoxProbe {
 [StructLayout(LayoutKind.Sequential)]
 public struct Mode { public uint Width, Height, Hz, Format; }

 // D3DADAPTER_IDENTIFIER9 has four-byte packing on x86 and native packing on ARM64.
 [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Ansi)]
 public struct Identifier {
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst=512)] public string Driver;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst=512)] public string Description;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string DeviceName;
  public long DriverVersion;
  public uint VendorId, DeviceId, SubSysId, Revision;
  public Guid DeviceIdentifier;
  public uint WHQLLevel;
 }

 [ComImport, Guid("81BDCBCA-64D4-426D-AE8D-AD0147F4275C"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
 interface D3D9 {
  [PreserveSig] int RegisterSoftwareDevice(IntPtr proc);
  [PreserveSig] uint GetAdapterCount();
  [PreserveSig] int GetAdapterIdentifier(uint index, uint flags, out Identifier id);
  [PreserveSig] uint GetAdapterModeCount(uint index, uint fmt);
  [PreserveSig] int EnumAdapterModes(uint index, uint fmt, uint number, out Mode mode);
  [PreserveSig] int GetAdapterDisplayMode(uint index, out Mode mode);
  [PreserveSig] int CheckDeviceType(uint index, uint dev, uint desktop, uint target, int windowed);
 }
 [UnmanagedFunctionPointer(CallingConvention.StdCall)]
 delegate int ModeCallback(IntPtr description, IntPtr context);
 [ComImport, Guid("15E65EC0-3B9C-11D2-B92F-00609797EA5B"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
 interface DirectDraw7 {
  [PreserveSig] int Compact();
  [PreserveSig] int CreateClipper(uint flags, IntPtr clipper, IntPtr unk);
  [PreserveSig] int CreatePalette(uint flags, IntPtr colors, IntPtr palette, IntPtr unk);
  [PreserveSig] int CreateSurface(IntPtr desc, IntPtr surface, IntPtr unk);
  [PreserveSig] int DuplicateSurface(IntPtr a, IntPtr b);
  [PreserveSig] int EnumDisplayModes(uint flags, IntPtr filter, IntPtr ctx, IntPtr callback);
 }
 public static class Modes {
  [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
  [DllImport("d3d9.dll", ExactSpelling=true)]
  [return: MarshalAs(UnmanagedType.Interface)]
  static extern D3D9 Direct3DCreate9(uint sdk);
  [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
  [DllImport("ddraw.dll", ExactSpelling=true)]
  static extern int DirectDrawCreateEx(IntPtr guid, [MarshalAs(UnmanagedType.Interface)] out DirectDraw7 dd,
                                      ref Guid iid, IntPtr outer);
  static string Hex(int hr) {return "0x"+hr.ToString("X8");}
  static void Probe9(StringBuilder log) {
   D3D9 api = Direct3DCreate9(32);
   if(api==null){ log.AppendLine("Direct3DCreate9 returned NULL"); return; }
   try {
    uint adapters=api.GetAdapterCount();
    log.AppendLine("D3D9 adapters="+adapters);
    for(uint i=0;i<adapters;i++){
     Identifier id;
     int result=api.GetAdapterIdentifier(i,0,out id);
     log.AppendLine("adapter="+i+" GetAdapterIdentifier hr="+Hex(result)+
       (result<0 ? "" : " description=["+id.Description+"] driver=["+id.Driver+
       "] display=["+id.DeviceName+"] PCI="+id.VendorId.ToString("X4")+":"+id.DeviceId.ToString("X4")));
     Mode m;
     int hr=api.GetAdapterDisplayMode(i,out m);
     log.AppendLine("adapter="+i+" desktop="+Hex(hr)+" "+m.Width+"x"+m.Height+" Hz="+m.Hz+" fmt="+m.Format);
     foreach(uint fmt in new uint[]{22,23,24,35}) {
      uint n=api.GetAdapterModeCount(i,fmt), ok=0;
      int firstError=0;
      HashSet<string> sizes=new HashSet<string>();
      HashSet<string> eligible=new HashSet<string>();
      for(uint j=0;j<n;j++) {
       Mode e;
       int r=api.EnumAdapterModes(i,fmt,j,out e);
       if(r<0){if(firstError==0) firstError=r; continue;}
       ok++; sizes.Add(e.Width+"x"+e.Height);
       if(fmt==22 && e.Height>=664) eligible.Add(e.Width+"x"+e.Height);
      }
      log.AppendLine("  fmt="+fmt+" count="+n+" enumerated="+ok+
          (fmt==22?" uniqueHeightAtLeast664="+eligible.Count:"")+" 1024x768="+sizes.Contains("1024x768")+
          " 1280x720="+sizes.Contains("1280x720")+(firstError==0?"":" error="+Hex(firstError)));
     }
     if(hr>=0) foreach(uint target in new uint[]{22,21,23})
       log.AppendLine("  CheckDeviceType HAL windowed target="+target+" hr="+Hex(api.CheckDeviceType(i,1,m.Format,target,1)));
    }
   } finally {Marshal.ReleaseComObject(api);}
  }
  static void Probe7(StringBuilder log) {
   Guid iid=typeof(DirectDraw7).GUID;
   DirectDraw7 api;
   int hr=DirectDrawCreateEx(IntPtr.Zero,out api,ref iid,IntPtr.Zero);
   log.AppendLine("DirectDrawCreateEx="+Hex(hr));
   if(hr<0 || api==null) return;
   try {
    int count=0;
    ModeCallback cb=delegate(IntPtr desc,IntPtr ctx){count++;return 1;};
    hr=api.EnumDisplayModes(0,IntPtr.Zero,IntPtr.Zero,Marshal.GetFunctionPointerForDelegate(cb));
    GC.KeepAlive(cb);
    log.AppendLine("DirectDraw7 EnumDisplayModes="+Hex(hr)+" count="+count);
   } finally {Marshal.ReleaseComObject(api);}
  }
  public static string Run(bool directDraw) {
   StringBuilder log=new StringBuilder();
   if (directDraw) {
     try { Probe7(log); } catch(Exception e) { log.AppendLine("DDraw7 "+e.Message); }
   } else {
     log.AppendLine("Process bits="+(IntPtr.Size*8)+" arch="+Environment.GetEnvironmentVariable("PROCESSOR_ARCHITECTURE"));
     try { Probe9(log); } catch(Exception e) { log.AppendLine("D3D9 "+e.Message); }
   }
   return log.ToString();
  }
 }
}
'@
}
[VBoxProbe.Modes]::Run($false)
[VBoxProbe.Modes]::Run($true)

if ($CompareX86 -and [Environment]::Is64BitProcess) {
    $x86 = Join-Path $env:SystemRoot 'SysWOW64\WindowsPowerShell\v1.0\powershell.exe'
    & $x86 -NoProfile -NonInteractive -File $PSCommandPath
    if ($LASTEXITCODE) { throw "x86 display probe failed ($LASTEXITCODE)" }
}

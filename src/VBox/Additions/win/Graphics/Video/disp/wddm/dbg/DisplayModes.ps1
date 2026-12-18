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
     if(result<0) log.AppendLine("  D3D9 identifier query failed");
     else if(String.IsNullOrWhiteSpace(id.Description)) log.AppendLine("  D3D9 returned a blank description");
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
    ReportModules(log);
   } finally {Marshal.ReleaseComObject(api);}
  }
  // Keep the OS display name separate from the runtime's D3D9 description.
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  struct Display {
   public int Size;
   [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string Name;
   [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string Description;
   public uint Flags;
   [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string Id;
   [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string Key;
  }
  [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
  [DllImport("user32.dll", ExactSpelling=true, CharSet=CharSet.Unicode)]
  static extern bool EnumDisplayDevicesW(string device, uint index, ref Display display, uint flags);
  [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
  [DllImport("kernel32.dll", ExactSpelling=true, CharSet=CharSet.Unicode)]
  static extern IntPtr GetModuleHandleW(string module);
  static void ReportModules(StringBuilder log) {
   foreach(string name in new string[]{"VBoxDispD3D","VBoxNine","VBoxDX","d3d9on12"}) {
    string dll=name+(IntPtr.Size==4 && name.StartsWith("VBox") ? "-x86" : "")+".dll";
    if(GetModuleHandleW(dll)!=IntPtr.Zero) log.AppendLine("  loaded during probe: "+dll);
   }
  }
  static void ProbeDisplays(StringBuilder log) {
   for(uint i=0;;i++) {
    Display d=new Display();
    d.Size=Marshal.SizeOf(typeof(Display));
    if(!EnumDisplayDevicesW(null,i,ref d,0)) break;
    if((d.Flags & 1)!=0)
     log.AppendLine("GDI display=["+d.Name+"] description=["+d.Description+"] primary="+((d.Flags & 4)!=0));
   }
  }
  [ComImport, Guid("F5049E77-4861-11D2-A407-00A0C90629A8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface Direct3D7 {
   [PreserveSig] int EnumDevices(IntPtr callback, IntPtr context);
  }
  [UnmanagedFunctionPointer(CallingConvention.StdCall)]
  delegate int DeviceCallback(IntPtr description, IntPtr name, IntPtr caps, IntPtr context);
  [UnmanagedFunctionPointer(CallingConvention.StdCall)]
  delegate int DisplayCallback(IntPtr guid, IntPtr description, IntPtr name, IntPtr context, IntPtr monitor);
  [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
  [DllImport("ddraw.dll", ExactSpelling=true)]
  static extern int DirectDrawEnumerateExA(IntPtr callback, IntPtr context, uint flags);

  static void ProbeDrawAdapter(StringBuilder log, IntPtr guid) {
   Guid iid=typeof(DirectDraw7).GUID;
   DirectDraw7 api;
   int hr=DirectDrawCreateEx(guid,out api,ref iid,IntPtr.Zero);
   log.AppendLine("DirectDrawCreateEx="+Hex(hr));
   if(hr<0 || api==null) return;
   try {
    int count=0, modes16=0, modes32=0;
    ModeCallback cb=delegate(IntPtr desc,IntPtr ctx){
     // SDK DDSURFACEDESC2: ddpfPixelFormat.dwRGBBitCount follows a pointer.
     int bppOffset=IntPtr.Size==4 ? 84 : 92;
     if(desc!=IntPtr.Zero && Marshal.ReadInt32(desc)>=bppOffset+4) {
      count++;
      int height=Marshal.ReadInt32(desc,8), width=Marshal.ReadInt32(desc,12);
      int bpp=Marshal.ReadInt32(desc,bppOffset);
      if(width>0 && width<=2048 && height>=664 && height<=1440) {
       if(bpp==16) modes16++;
       if(bpp==32) modes32++;
      }
     }
     return 1;
    };
    hr=api.EnumDisplayModes(0,IntPtr.Zero,IntPtr.Zero,Marshal.GetFunctionPointerForDelegate(cb));
    GC.KeepAlive(cb);
    log.AppendLine("DirectDraw7 EnumDisplayModes="+Hex(hr)+" count="+count+
                   " inRange16="+modes16+" inRange32="+modes32);
    // Record the native HRESULT rather than the CLR's InvalidCastException.
    IntPtr unknown=Marshal.GetIUnknownForObject(api), pointer=IntPtr.Zero;
    Guid iid3d=typeof(Direct3D7).GUID;
    try {
     int qi=Marshal.QueryInterface(unknown,ref iid3d,out pointer);
     log.AppendLine("QueryInterface IDirect3D7="+Hex(qi));
     if(qi<0 || pointer==IntPtr.Zero) return;
    } finally {
     if(pointer!=IntPtr.Zero) Marshal.Release(pointer);
     Marshal.Release(unknown);
    }
    Direct3D7 d3d=(Direct3D7)api;
    int devices=0, hardware=0, hw16=0, hw32=0;
    DeviceCallback device=delegate(IntPtr description,IntPtr name,IntPtr caps,IntPtr ctx) {
     if(caps!=IntPtr.Zero) {
      // SDK D3DDEVICEDESC7: DWORD followed by two 56-byte D3DPRIMCAPS.
      int flags=Marshal.ReadInt32(caps,0), depth=Marshal.ReadInt32(caps,116);
      bool hw=(flags & 0x80000)!=0;
      devices++;
      if(hw) {
       hardware++;
       if((depth & 0x400)!=0) hw16++;
       if((depth & 0x100)!=0) hw32++;
      }
      log.AppendLine("  D3D7 description=["+Marshal.PtrToStringAnsi(description)+"] name=["+
                     Marshal.PtrToStringAnsi(name)+"] hardware="+hw+" renderDepth="+Hex(depth));
     }
     return 1;
    };
    int result=d3d.EnumDevices(Marshal.GetFunctionPointerForDelegate(device),IntPtr.Zero);
    GC.KeepAlive(device);
    log.AppendLine("IDirect3D7 EnumDevices="+Hex(result)+" count="+devices+" hardware="+hardware+
                   " hardware16="+hw16+" hardware32="+hw32);
    ReportModules(log);
   } finally {Marshal.ReleaseComObject(api);}
  }
  static void Probe7(StringBuilder log) {
   // Copy GUIDs while valid. Open the adapters only after enumeration has returned.
   List<Guid?> adapters=new List<Guid?>();
   DisplayCallback cb=delegate(IntPtr guid,IntPtr description,IntPtr name,IntPtr context,IntPtr monitor) {
    Guid? id=guid==IntPtr.Zero ? (Guid?)null : (Guid)Marshal.PtrToStructure(guid,typeof(Guid));
    adapters.Add(id);
    log.AppendLine("DirectDraw adapter="+(adapters.Count-1)+" display=["+Marshal.PtrToStringAnsi(name)+
                   "] description=["+Marshal.PtrToStringAnsi(description)+"]");
    return 1;
   };
   int hr=DirectDrawEnumerateExA(Marshal.GetFunctionPointerForDelegate(cb),IntPtr.Zero,7);
   GC.KeepAlive(cb);
   log.AppendLine("DirectDrawEnumerateExA flags=7 hr="+Hex(hr)+" count="+adapters.Count);
   if(hr<0 || adapters.Count==0) {
    log.AppendLine("Independent primary display check");
    ProbeDrawAdapter(log,IntPtr.Zero);
    return;
   }
   for(int i=0;i<adapters.Count;i++) {
    log.AppendLine("DirectDraw adapter="+i);
    IntPtr p=IntPtr.Zero;
    try {
     if(adapters[i].HasValue) {
      p=Marshal.AllocHGlobal(16);
      Marshal.StructureToPtr(adapters[i].Value,p,false);
     }
     ProbeDrawAdapter(log,p);
    } catch(Exception e) {log.AppendLine("DirectDraw adapter error: "+e.Message);}
    finally {if(p!=IntPtr.Zero) Marshal.FreeHGlobal(p);}
   }
  }
  public static string Run(bool directDraw) {
   StringBuilder log=new StringBuilder();
   if (directDraw) {
     try { Probe7(log); } catch(Exception e) { log.AppendLine("DDraw7 "+e.Message); }
   } else {
     log.AppendLine("Process bits="+(IntPtr.Size*8)+" arch="+Environment.GetEnvironmentVariable("PROCESSOR_ARCHITECTURE"));
     try { ProbeDisplays(log); } catch(Exception e) { log.AppendLine("GDI "+e.Message); }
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

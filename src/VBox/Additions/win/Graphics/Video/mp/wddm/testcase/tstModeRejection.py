# SPDX-License-Identifier: GPL-3.0-only
"""Regression tests for WDDM mode registration (MSVC or C++17 compiler).
Build two isolated tests from the local source. No driver installation or VM access.
A nonzero result means at least one case returned an unexpected success or failure.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile


root = Path(__file__).resolve().parents[1]


def check(name, code):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / (name + '.cpp')
        f.write_text(code, encoding='utf-8')
        if shutil.which('cl'):
            cmd = ['cl', '/nologo', '/utf-8', '/std:c++17', '/EHsc', str(f)]
        else:
            cmd = ['c++', '-std=c++17', str(f), '-o', str(f.with_suffix('.exe'))]
        subprocess.run(cmd, cwd=d, check=True)
        return subprocess.run([str(f.with_suffix('.exe'))], cwd=d).returncode


p=(root / 'VBoxMPVModes.cpp').read_text(encoding='utf-8')
s="""
#include <cstdint>
#include <cstdio>
#define LOG(x) ((void)0)
#define WARN(x) ((void)0)
#define TRUE true
#define FALSE false
#define VINF_SUCCESS 0
#define NO_ERROR 0
#define VBOXMP_WARN_VPS_NOBP(x) ((void)0)
#define VBOXMP_WARN_VPS(x) ((void)0)
#define VBOXMP_CHECK_VPS_BREAK(x) if(x) break
#define RT_ELEMENTS(x) (sizeof(x)/sizeof(x[0]))
#define RTUtf16Printf(...) ((void)0)
#define VBoxCommonFromDeviceExt(x) (x)
struct RTRECTSIZE {uint32_t cx, cy;};
struct Device {struct {RTRECTSIZE Size;} aTargets[1]; bool fAnyX;};
using PVBOXMP_DEVEXT=Device*;
#define VERR_NOT_SUPPORTED (-2)
struct CR_SORTARRAY {int count;};
#define CrSaGetSize(a) ((a)->count)
struct VBOXWDDM_VMODES {
 int calls,added,eligible;
 struct { CR_SORTARRAY aTargets[1]; } Modes;
};
using VP_STATUS=int;
using VBOXMPCMNREGISTRY=int;
int openError,limit;
int VBoxMPCmnRegInit(Device *,int* reg){*reg=0;return openError;}
int VBoxMPCmnRegFini(int){return 0;}
int VBoxMPCmnRegQueryDword(int,const wchar_t*,uint32_t *v){*v=0;return 1;}
int vboxWddmVModesAdd(Device*,VBOXWDDM_VMODES *a,uint32_t,const RTRECTSIZE *s,bool){
 ++a->calls;
 if(s->cy>unsigned(limit))return -1;
 ++a->Modes.aTargets[0].count; ++a->added; if(s->cy>=664) ++a->eligible;return 0;
}
"""
start=p.index('static const RTRECTSIZE g_VBoxBuiltinResolutions')
s+=p[start:p.index('\n};',start)+3]+'\n'
start=p.index('int vboxWddmVModesInitForTarget(')
s+=p[start:p.index('\n}',start)+2]+'\n'
s+=r"""
int main(){
 Device d{};
 int errors=0; int limits[]={0,600,768};
 for(openError=0;openError<=1;openError++) for(auto h:limits){
  limit=h;
  VBOXWDDM_VMODES a{};
  int rc=vboxWddmVModesInitForTarget(&d,&a,0);
  printf("regOpenError=%d maxHeight=%d calls=%d accepted=%d height664plus=%d rc=%d\n",openError,limit,a.calls,a.added,a.eligible,rc);
  if(rc != (h ? VINF_SUCCESS : VERR_NOT_SUPPORTED)) ++errors;
  if(a.eligible != (h==768 ? 2 : 0)) ++errors;
 }
 return errors;
}
"""

init = check('init', s)

p=(root / 'VBoxMPVidPn.cpp').read_text(encoding='utf-8')
s="""
#include <cstdint>
#include <cstdio>
using NTSTATUS=int;
#define NT_SUCCESS(a) ((a)>=0)
#define STATUS_SUCCESS 0
#define STATUS_GRAPHICS_MODE_ALREADY_IN_MODESET (-43)
#define LOGF(x) ((void)0)
#define WARN(a) ((void)0)
#define AssertNtStatusSuccess(a) ((void)(a))
#define D3DDDIFMT_A8R8G8B8 1
#define D3DDDIFMT_A8B8G8R8 2
#define VBoxVidPnDumpSourceMode(...) ((void)0)
#define VBoxVidPnDumpTargetMode(...) ((void)0)
struct RTRECTSIZE {unsigned cx,cy;};
struct CR_SORTARRAY {unsigned n;};
#define CrSaGetSize(a) ((a)->n)
#define CrSaGetVal(a,i) RTRECTSIZE{1024,768}
#define CR_U642RSIZE(a) a
struct Info {};
int accepted,released,attempts,acceptAt;
struct Calls {
 int pfnCreateNewModeInfo(int,Info **info) const {static Info m;*info=&m; return 0;}
 int pfnAddMode(int,Info*) const {if(++attempts==acceptAt){++accepted;return 0;}return acceptAt==-1 ? -43 : -42;}
 int pfnReleaseModeInfo(int,Info*) const {++released;return 0;}
};
"""
for kind in ['Source','Target','Monitor']:
    name=kind.upper()
    if kind != "Monitor":
        s+=f"""
using D3DKMDT_HVIDPN{name}MODESET=int;
using DXGK_VIDPN{name}MODESET_INTERFACE=Calls;
using D3DKMDT_VIDPN_{name}_MODE=Info;
"""
    if kind == 'Monitor':
        s += """
using D3DKMDT_HMONITORSOURCEMODESET=int;
using DXGK_MONITORSOURCEMODESET_INTERFACE=Calls;
using D3DKMDT_MONITOR_SOURCE_MODE=Info;
"""
    s+=f"#define vboxVidPnPopulate{kind}ModeInfo(...) ((void)size)\n"
    start=p.index('static NTSTATUS vboxVidPn'+kind+'ModeSetFromArray(')
    s+=p[start:p.index('\n}',start)+2]+'\n'
s+=r"""
int main(){
Calls iface; int errors=0;
for (int j=0;j<3;++j) for(int n=0;n<=2;++n) for(acceptAt=0;acceptAt<=2;++acceptAt){
 if(!n && acceptAt) continue;
 CR_SORTARRAY a{(unsigned)n};
 attempts=accepted=released=0;
 int status=j==2 ? vboxVidPnMonitorModeSetFromArray(1,&iface,&a) : (j?vboxVidPnTargetModeSetFromArray:vboxVidPnSourceModeSetFromArray)(1,&iface,&a);
 printf("%s input=%d acceptAt=%d attempts=%d accepted=%d released=%d status=%d\n",j==2?"monitor":j?"target":"source",n,acceptAt,attempts,accepted,released,status);
 if(attempts!=accepted+released) ++errors;
 // Only flag non-empty inputs. Empty intersections may be intentional.
 if(status != (n && !accepted ? -42 : 0)) ++errors;
}
// Existing supported monitor modes and duplicates count as usable.
CR_SORTARRAY diff{1};
acceptAt=0;
if(vboxVidPnMonitorModeSetFromArray(1,&iface,&diff,true)!=0) ++errors;
acceptAt=-1;
if(vboxVidPnMonitorModeSetFromArray(1,&iface,&diff)!=0) ++errors;
return errors;
}
"""

vidpn = check('vidpn', s)
print('Unexpected results: init=%d, vidpn=%d' % (init, vidpn))
raise SystemExit(int(bool(init or vidpn)))

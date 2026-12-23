"""Exercise adapter init and format queries with a mock DDI and C++17.

Run from the VirtualBox root with Python 3, optionally passing a source root.
DirectDraw detection is stubbed. The 3D backend has not yet been opened at
the point under test, so normal D3D9 opens should still have no formats here.
"""
# SPDX-License-Identifier: GPL-3.0-only
import os
import subprocess
import sys
import tempfile
from pathlib import Path

root = (Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()) / 'src/VBox/Additions/win/Graphics/Video/disp/wddm'
def function(file, signature):
    text = (root / file).read_text(encoding='utf-8')
    start = text.index(signature)
    return text[start:text.index('\n}', start)+2]

init = function('VBoxDispD3D.cpp', 'static HRESULT vboxDispAdapterInit(')
has_helper = 'VBoxDispD3DInitDDrawFormats(' in init
helper = function('VBoxDispD3DIf.cpp', 'void VBoxDispD3DInitDDrawFormats(') if has_helper else ''
ddi = (root / 'gallium/GaDdi.cpp').read_text(encoding='utf-8')
caps = ddi[ddi.index('case D3DDDICAPS_GETFORMATCOUNT:'):ddi.index('case D3DDDICAPS_GETD3DQUERYCOUNT:')]
assert 'GETFORMATDATA' in caps
src = r"""
#include <cstdint>
#include <cassert>
#include <cstring>
#define Assert assert
#define AssertPtrReturn(p,rc) do {if (!(p)) return rc;} while(0)
#define RT_ELEMENTS(a) (sizeof(a)/sizeof((a)[0]))
#define RT_BOOL(x) (!!(x))
#define RTMemAllocZ(x) new VBOXWDDMDISP_ADAPTER{}
enum {S_OK=0,E_INVALIDARG=-2,E_FAIL=-3,E_OUTOFMEMORY=-1,VBOXVIDEO_HWTYPE_VBOX=1,VBOXVIDEO_HWTYPE_VMSVGA=2,
      VBOXWDDM_QAI_CAP_3D=4,FORMATOP_DISPLAYMODE=8,D3DDDIFMT_X8R8G8B8=22,D3DDDIFMT_R5G6B5=23,
      D3DDDICAPS_GETFORMATCOUNT=100,D3DDDICAPS_GETFORMATDATA=101};
using HRESULT=int;
struct FORMATOP {unsigned Format, Operations, a,b,c;};
struct Formats { unsigned cFormatOps; const FORMATOP *paFormatOps; };
using PVBOXWDDMDISP_FORMATS=Formats*;
struct D3DDDIARG_OPENADAPTER {int hAdapter,Interface,Version; int *pAdapterCallbacks; bool dd;};
bool vboxDispIsDDraw(const D3DDDIARG_OPENADAPTER *p){return p->dd;}
struct VBOXWDDM_QAI {int cInfos,enmHwType,u32AdapterCaps; struct {struct {int u32VBox3DCaps;} vbox;} u;};
struct Adapter {int hAdapter,uIfVersion,uRtVersion,RtCallbacks,enmHwType,u32VBox3DCaps;
    VBOXWDDM_QAI AdapterInfo; bool f3D; struct Formats Formats;};
using VBOXWDDMDISP_ADAPTER=Adapter;
using PVBOXWDDMDISP_ADAPTER=Adapter*;
struct Query {int Type; unsigned DataSize; void *pData;};
HRESULT query(Adapter *pAdapter, Query *pData) {switch(pData->Type){
""" + caps + "\n} return S_OK;}\n" + helper + "\n" + init + r"""
int main() {
  int cb=0;
  for(int hw: {1,2}) for(int flag: {0,4}) for(bool dd: {false,true}) {
    VBOXWDDM_QAI info{}; info.enmHwType=hw; info.u32AdapterCaps=flag;
    D3DDDIARG_OPENADAPTER data{1,dd?7:9,1,&cb,dd};
    Adapter *p=nullptr;
    assert(vboxDispAdapterInit(&data,&info,&p)==S_OK);
    assert(p->f3D == (flag!=0 && !dd));
    unsigned count=99;
    Query q{D3DDDICAPS_GETFORMATCOUNT,sizeof(count),&count};
    Query shortCount{D3DDDICAPS_GETFORMATCOUNT,1,&count};
    assert(query(p,&shortCount)==E_INVALIDARG && count==99);
    assert(query(p,&q)==S_OK);
    const bool expect = hw==VBOXVIDEO_HWTYPE_VMSVGA && flag!=0 && dd;
    assert(count==(expect?2u:0u));
    if(expect){
      FORMATOP out[2]{};
      Query get{D3DDDICAPS_GETFORMATDATA,sizeof(out),out};
      Query truncated{D3DDDICAPS_GETFORMATDATA,sizeof(out)-1,out};
      assert(query(p,&truncated)==E_INVALIDARG && !out[0].Format);
      assert(query(p,&get)==S_OK);
      assert(out[0].Format==D3DDDIFMT_X8R8G8B8 && out[1].Format==D3DDDIFMT_R5G6B5);
      for(auto &f:out) assert(f.Operations==FORMATOP_DISPLAYMODE);
    } else {
      assert(!p->Formats.paFormatOps);
      Query empty{D3DDDICAPS_GETFORMATDATA,0,nullptr};
      assert(query(p,&empty)==S_OK);
    }
    delete p;
  }
}
"""
with tempfile.TemporaryDirectory() as tmp:
    cc = Path(tmp) / "test.cpp"
    cc.write_text('#include <initializer_list>\n'+src,encoding='utf-8')
    exe = Path(tmp) / 'test'
    subprocess.run([os.environ.get('CXX','g++'),'-std=c++17','-Wall','-Wextra','-Werror',
                    str(cc),'-o',str(exe)],check=True)
    subprocess.run([str(exe)],check=True)
print('8 adapter initialization cases passed (mock DDI, before backend open)')

"""Race real DXMT cache lookups, task completion and retries on a worker pool."""
from pathlib import Path
import shutil
import subprocess
import tempfile

from tstDxmtTaskFailures import between, source


def probe():
    tasks = source("dxmt/dxmt_tasks.hpp").split('#include "thread.hpp"', 1)[1]
    tasks = tasks.replace("dxmt::thread::hardware_concurrency() * 2", "4")
    trait = between(source("d3d11/d3d11_device.cpp"), "template<>\nstruct task_trait<IMTLThreadpoolWork*>",
                    "const GUID kRenderdocUUID")
    cache = source("d3d11/d3d11_pipeline_cache.cpp")
    lookup = between(cache, "  template <typename Cache, typename Create>", "  void GetTessellationPipeline(")
    shader = between(cache, "  virtual Com<CompiledShader> get_shader", "  virtual const Sha1Hash &hash")
    failed = between(source("d3d11/d3d11_pipeline.cpp"), "  bool CompilationFailed()", "  void SetIsDone(")
    com = source("util/com/com_pointer.hpp").split("#include <cassert>", 1)[1]
    assert cache.count("inserted || it->second->CompilationFailed()") == 3
    for name in ("device", "pipeline_tess"):
        assert "inserted || it->second->CompilationFailed()" in source("d3d11/d3d11_" + name + ".cpp")
    return r"""
#include <atomic>
#include <cassert>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <variant>
struct IUnknown { int QueryInterface(int, void **); };
#define SUCCEEDED(x) ((x) >= 0)
#define __uuidof(x) 0
namespace dxmt {
using namespace std;
using MTLD3DError = runtime_error;
}
""" + com + tasks + r"""
namespace dxmt {
atomic<int> shaders, pipelines, waiting, live;
atomic<bool> release_shader, publishing, resume;
struct IMTLThreadpoolWork {
    atomic<int> refs{0};
    atomic<bool> ready_{false};
    bool state_ = false;
    bool fail, pause;
    Com<IMTLThreadpoolWork> dependency;
    IMTLThreadpoolWork(bool f, bool p = false) : fail(f), pause(p) { ++live; }
    ~IMTLThreadpoolWork() { --live; }
    void AddRef() { ++refs; }
    void Release() { if (!--refs) delete this; }
    IMTLThreadpoolWork *RunThreadpoolWork() {
        if (dependency && !dependency->GetIsDone()) {
            ++waiting;
            return dependency.ptr();
        }
        if (fail) {
            while (!release_shader) this_thread::yield();
            throw bad_alloc();
        }
        state_ = !dependency || !dependency->CompilationFailed();
        return this;
    }
    bool GetIsDone() { return ready_.load(); }
""" + failed.replace(" override", "") + r"""
    void SetIsDone(bool value) {
        assert(value && !ready_.exchange(true));
        if (pause) {
            publishing = true;
            while (!resume) this_thread::yield();
            assert(refs > 0);
        }
    }
};
""" + trait + r"""
using CompiledShader = IMTLThreadpoolWork;
using IMTLCompiledGraphicsPipeline = IMTLThreadpoolWork;
using MTL_GRAPHICS_PIPELINE_DESC = int;
using ShaderVariant = variant<int>;
struct Device {
    task_scheduler<IMTLThreadpoolWork *> workers;
    void SubmitThreadgroupWork(IMTLThreadpoolWork *work) { workers.submit(work); }
};
struct Shader {
    Device *device;
    mutex variants_mutex;
    unordered_map<ShaderVariant, Com<CompiledShader>> variants;
    unique_ptr<CompiledShader> CreateVariantShader(Device *, Shader *, int) {
        return make_unique<CompiledShader>(++shaders == 1);
    }
""" + shader + r"""
};
Com<IMTLThreadpoolWork> CreateGraphicsPipeline(Shader *device, int *desc) {
    ++pipelines;
    Com<IMTLThreadpoolWork> task = new IMTLThreadpoolWork(false, *desc == 0 && shaders == 1);
    task->dependency = device->get_shader(0);
    device->device->SubmitThreadgroupWork(task.ptr());
    return task;
}
struct Cache {
    Shader *device;
    mutex mutex_;
    unordered_map<int, Com<IMTLCompiledGraphicsPipeline>> pipelines_;
""" + lookup.replace(" override", "") + r"""
    Com<IMTLThreadpoolWork> get(int key) {
        IMTLThreadpoolWork *out = nullptr;
        GetGraphicsPipeline(&key, &out);
        return Com<IMTLThreadpoolWork>::transfer(out);
    }
};

template<class F> void race(F fn) {
    vector<thread> callers;
    atomic<int> arrived{0};
    for (int i = 0; i < 16; ++i)
        callers.emplace_back([&, i] {
            ++arrived;
            while (arrived < 16) this_thread::yield();
            fn(i);
        });
    for (auto &t : callers) t.join();
}

void exercise() {
    shaders = pipelines = waiting = 0;
    release_shader = publishing = resume = false;
    // Join workers before dropping cache references, as on device shutdown.
    Shader shader;
    Cache cache;
    Device device;
    shader.device = &device;
    cache.device = &shader;
    race([&](int i) {
        auto s = shader.get_shader(0);
        auto p = cache.get(i % 8);
        assert(p->dependency == s && !p->CompilationFailed());
    });
    while (waiting < 8) this_thread::yield();
    assert(shaders == 1 && pipelines == 8);
    auto old = cache.get(1);
    release_shader = true;
    // Replace the old PSO between publishing ready and finishing notification.
    while (!publishing) this_thread::yield();
    race([&](int) {
        auto fresh = shader.get_shader(0);
        auto p = cache.get(0);
        assert(fresh != old->dependency && p->dependency == fresh);
    });
    assert(shaders == 2 && pipelines == 9 && live == 11);
    resume = true;
    while (!old->GetIsDone()) this_thread::yield();
    assert(old->CompilationFailed() && old->dependency->CompilationFailed());
    race([&](int i) {
        auto p = cache.get(i % 8);
        while (!p->GetIsDone()) this_thread::yield();
        if (p->CompilationFailed()) p = cache.get(i % 8);
        while (!p->GetIsDone()) this_thread::yield();
        assert(!p->CompilationFailed() && p == cache.get(i % 8));
    });
    assert(shaders == 2 && pipelines == 16);
}
}
int main() {
    for (int i = 0; i < 10; ++i) {
        dxmt::exercise();
        assert(dxmt::live == 0);
    }
    puts("DXMT: parallel variant, PSO, dependency and lifetime retries passed");
}
"""


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "parallel.cpp"
        path.write_text(probe(), encoding="utf-8")
        exe = path.with_suffix(".exe")
        compiler = (["cl", "/nologo", "/std:c++20", "/EHsc", str(path)] if shutil.which("cl")
                    else ["c++", "-std=c++20", "-pthread", str(path), "-o", str(exe)])
        subprocess.run(compiler, cwd=work, check=True)
        subprocess.run([str(exe)], cwd=work, timeout=30, check=True)

"""Exercise the DXMT shader cache and task scheduler with deterministic allocation failures."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[4] / "libs/dxmt-0.60/src"


def source(name):
    return (ROOT / name).read_text(encoding="utf-8")


def between(text, start, stop):
    a = text.index(start)
    return text[a:text.index(stop, a)]


def scheduler():
    # A single worker gives deterministic dependency insertion and handoff order.
    tasks = source("dxmt/dxmt_tasks.hpp").split('#include "thread.hpp"', 1)[1]
    tasks = tasks.replace("dxmt::thread::hardware_concurrency() * 2", "1")
    tasks = tasks.replace("threads < 2", "threads < 1")
    for point, statement in enumerate((
        "task_queue_.push(task);",
        "task_continuation_.insert({continuation, task});",
        "dependents.push_back(itr->second);",
        "task_continuation_queue_.push(dependents[i]);",
    ), 1):
        assert tasks.count(statement) == 1
        tasks = tasks.replace(statement, "{ inject(%d); %s }" % (point, statement))
    trait = between(source("d3d11/d3d11_device.cpp"), "template<>\nstruct task_trait<IMTLThreadpoolWork*>", "const GUID kRenderdocUUID")
    return r"""
#include <cassert>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <thread>
namespace dxmt {
using namespace std;
using MTLD3DError = runtime_error;
int failure, remaining;
void inject(int point) {
    if (failure == point && --remaining == 0)
        throw bad_alloc();
}
struct IMTLThreadpoolWork {
    IMTLThreadpoolWork *dependency = nullptr;
    int completions = 0;
    int pins = 0;
    void AddRef() { ++pins; }
    void Release() { assert(pins == 1); --pins; }
    bool success = false;
    IMTLThreadpoolWork *RunThreadpoolWork() {
        if (dependency && !dependency->GetIsDone())
            return dependency;
        inject(5);
        success = !dependency || dependency->success;
        return this;
    }
    bool GetIsDone() { return completions != 0; }
    void SetIsDone(bool done) { assert(done && pins && !completions); ++completions; }
};
}
""" + tasks + "\nnamespace dxmt {\n" + trait + r"""
void exercise(int point, int countdown) {
    failure = point;
    remaining = countdown;
    IMTLThreadpoolWork shader, mesh{&shader}, a{&mesh}, b{&mesh}, c{&mesh}, unrelated;
    {
        task_scheduler<IMTLThreadpoolWork *> workers;
        for (auto work : {&a, &b, &c, &mesh, &shader, &unrelated})
            workers.submit(work);
    }
    for (auto work : {&a, &b, &c, &mesh, &shader, &unrelated})
        assert(work->completions == 1 && !work->pins);
    assert(unrelated.success);
    assert(!point || remaining <= 0);
    int count = int(a.success) + int(b.success) + int(c.success);
    assert(count == (point == 0 ? 3 : point == 4 ? 2 : 0));
}
}
"""


def pipelines():
    cache = source("d3d11/d3d11_pipeline_cache.cpp")
    device = source("d3d11/d3d11_device.cpp")
    populate = between(cache, "  template <typename Cache, typename Create>", "  void GetGraphicsPipeline(")
    boundary = between(device, "  template <typename Pipeline, typename Create>", "  HRESULT\n  CreateGraphicsPipeline(")
    mesh = source("d3d11/d3d11_pipeline_tess.cpp")
    for fragment, marker, erase in (
        (cache, "variants.try_emplace(", "variants.erase(c.first)"),
        (mesh, "meshes.try_emplace(", "meshes.erase(it)"),
        (device, "pipelines_cs_.try_emplace(", "pipelines_cs_.erase(it)"),
    ):
        rollback = fragment.split(marker, 1)[1].split("catch (...)", 1)[1].split("}", 1)[0]
        assert erase in rollback and "throw;" in rollback
    for table in ("pipelines_", "pipelines_ts_", "pipelines_gs_"):
        assert "PopulatePipeline(" + table + ", it," in cache
    assert device.count("return TryCreatePipeline(ppPipeline,") == 4
    creation = source("d3d11/d3d11.cpp")
    assert creation.count("return TryCreateDevice([&]") == 2
    guard = between(creation, "template <typename Create>\nstatic HRESULT TryCreateDevice", "static HRESULT\nCreateCoreDevice")
    diagnostic = between(source("util/log/log.cpp"), "void Logger::deviceCreationFailed(", "void Logger::log(")
    return r"""
namespace dxmt {
struct Logger { static void deviceCreationFailed(const char *) noexcept; };
static char diagnostic[128];
static unsigned messages;
void capture(const char *format, const char *reason) {
    ++messages;
    std::snprintf(diagnostic, sizeof(diagnostic), format, reason);
}
#define LogRel(args) capture args
#define VBOX
""" + diagnostic + r"""
#undef VBOX
#undef LogRel
""" + guard + r"""
constexpr int E_POINTER = -3;
struct PipelineProbe {
""" + populate + boundary + r"""
    void test() {
        unordered_map<int, unique_ptr<int>> cache;
        int sentinel = -1;
        int *out = &sentinel;
        for (int mode = 0; mode < 4; ++mode) {
            int result = TryCreatePipeline(&out, [&] {
                auto [it, inserted] = cache.try_emplace(31);
                assert(inserted);
                PopulatePipeline(cache, it, [&]() -> unique_ptr<int> {
                    if (mode == 0) throw bad_alloc();
                    if (mode == 1) throw runtime_error("shader variant");
                    if (mode == 2) return nullptr;
                    return make_unique<int>(42);
                });
                out = it->second.get();
            });
            if (mode < 3) {
                assert(!out && cache.empty());
                assert(result == (mode == 1 ? E_FAIL : E_OUTOFMEMORY));
            } else {
                assert(result == S_OK && *out == 42 && cache.size() == 1);
            }
        }
    }
};
}
"""


def shader_cache():
    text = source("d3d11/d3d11_pipeline_cache.cpp")
    cached = between(text, "class CachedSM50Shader final", "  virtual Com<CompiledShader> get_shader")
    create = between(text, "  CachedSM50Shader *CreateShader(", "  virtual HRESULT AddVertexShader(")
    return r"""
#include <shared_mutex>
namespace dxmt {
using HRESULT = int;
constexpr int E_OUTOFMEMORY = -1, E_FAIL = -2, S_OK = 0, S_FALSE = 1;
using sm50_shader_t = int *;
using sm50_error_t = void *;
struct Shader {};
struct MTLD3D11Device {};
using ShaderVariant = int;
struct CompiledShader {};
template <class T> using Com = shared_ptr<T>;
struct Sha1Hash { static int compute(const void *, uint32_t) { return 1; } Sha1Hash(int) {} };
struct MTL_SHADER_REFLECTION { uint32_t NumConstantBuffers, NumArguments; };
bool reject;
int releases = 0, fills = 0;
struct MTL_SM50_SHADER_ARGUMENT {
    int slot;
    static void *operator new[](size_t n) {
        if (reject) throw bad_alloc();
        return ::operator new[](n);
    }
    static void operator delete[](void* p) { ::operator delete[](p); }
};
int SM50Initialize(const void*, uint32_t, int** shader, MTL_SHADER_REFLECTION *reflection, void**) {
    *reflection = {2, 1};
    *shader = new int(42);
    return 0;
}
void SM50Destroy(int *s) { assert(*s == 42); ++releases; delete s; }
void SM50GetArgumentsInfo(int*, MTL_SM50_SHADER_ARGUMENT* cb, MTL_SM50_SHADER_ARGUMENT* args) {
    assert(cb && args == cb + 2);
    cb[1].slot = 7;
    args[0].slot = 3;
    ++fills;
}
void SM50FreeError(void*) {}
#define ERR(...)
template<class T> T* ref(T* p) { return p; }
""" + cached + r"""
};
struct Wrapper {
    Wrapper(MTLD3D11Device *, CachedSM50Shader *shader) {
        assert(shader->constant_buffers_info()[1].slot == 7 && shader->arguments_info()[0].slot == 3);
    }
};
struct PipelineCache {
    MTLD3D11Device *device = nullptr;
    shared_mutex mutex_shares;
    unordered_map<int, unique_ptr<CachedSM50Shader>> shaders_;
""" + create + r"""
};
void exercise_cache() {
    PipelineCache cache;
    Wrapper *out = reinterpret_cast<Wrapper*>(&cache);
    reject = true;
    assert(cache.AddShader<Wrapper>("a", 1, &out) == E_OUTOFMEMORY);
    assert(!out && cache.shaders_.empty() && releases == 1 && !fills);
    reject = false;
    assert(cache.AddShader<Wrapper>("a", 1, &out) == S_OK);
    delete out;
    assert(cache.AddShader<Wrapper>("a", 1, static_cast<Wrapper**>(nullptr)) == S_FALSE);
    assert(cache.shaders_.size() == 1 && fills == 1);
}
}
""" + pipelines() + r"""
int main() {
    using namespace dxmt;
    assert(TryCreateDevice([] { return S_OK; }) == S_OK && !messages);
    assert(TryCreateDevice([]() -> HRESULT { throw bad_alloc(); }) == E_OUTOFMEMORY);
    assert(string(diagnostic) == "DXMT: device creation failed: out of memory\n");
    assert(TryCreateDevice([]() -> HRESULT { throw MTLD3DError("queue: 100%"); }) == E_FAIL);
    assert(string(diagnostic) == "DXMT: device creation failed: queue: 100%\n");
    assert(TryCreateDevice([]() -> HRESULT { throw 1; }) == E_FAIL);
    assert(string(diagnostic) == "DXMT: device creation failed: unknown exception\n");
    assert(TryCreateDevice([] { return S_FALSE; }) == S_FALSE && messages == 3);
    dxmt::PipelineProbe{}.test();
    dxmt::exercise_cache();
    assert(dxmt::releases == 2);
    dxmt::exercise(0, 0);
    dxmt::exercise(1, 5); // shader submission rejected
    dxmt::exercise(2, 4); // mesh cannot register on the shader
    dxmt::exercise(3, 3); // only part of the waiting set copied
    dxmt::exercise(4, 2); // only one sibling queued
    dxmt::exercise(5, 1); // exception in the compiler itself
    puts("DXMT: shader retry, pipeline rollback and all task failure cases passed");
}
"""


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "probe.cpp"
        path.write_text(scheduler() + shader_cache(), encoding="utf-8")
        exe = path.with_suffix(".exe")
        compiler = (["cl", "/nologo", "/std:c++20", "/EHsc", str(path)] if shutil.which("cl")
                    else ["c++", "-std=c++20", "-pthread", str(path), "-o", str(exe)])
        subprocess.run(compiler, cwd=work, check=True)
        subprocess.run([str(exe)], cwd=work, timeout=15, check=True)

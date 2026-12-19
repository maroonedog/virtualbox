"""DXMT compile and dispatch checks. Use --native for the macOS bridge probe."""
from collections import Counter, defaultdict, deque
from itertools import permutations, product
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


NATIVE = __name__ == "__main__" and "--native" in sys.argv
SRC = Path(__file__).resolve().parents[4] / "libs/dxmt-0.60/src"


def read(name):
    return (SRC / name).read_text(encoding="utf-8")


CTX = read("d3d11/d3d11_context_impl.cpp")
ENC = read("dxmt/dxmt_context.cpp")
TASKS = read("dxmt/dxmt_tasks.hpp")


class CompileChecks(unittest.TestCase):
    def test_cold_commands_retain_pipeline_and_slot(self):
        bind = CTX.split("EncodeRenderPipeline(ArgumentEncodingContext", 1)[1].split("\n  }", 1)[0]
        self.assertEqual(CTX.count("EncodeRenderPipeline(enc, pso);"), 2)
        self.assertLess(bind.index("WMTRenderCommandSetPSO"), bind.index("if (pso->IsReady())"))
        self.assertLess(bind.index("cmd.pso = 0;"), bind.index("if (pso->IsReady())"))
        self.assertLess(bind.index("if (result.PipelineState)"), bind.index("cmd.pso = result.PipelineState;"))
        self.assertIn("[pso, slot = &cmd, resolve]", bind)
        self.assertIn("resolve(pso.ptr(), *slot)", bind)
        # Patch sizes come from reflection, so both PSOs can wait until flush.
        tess = CTX.split("FinalizeTessellationRenderPipeline() {", 1)[1].split("\n  }", 1)[0]
        self.assertIn("threads = reflection.ThreadsPerPatch", tess)
        self.assertLess(tess.index("enc.tess_threads_per_patch"), tess.index("GetPipeline("))
        self.assertIn("render_encoder->pending_pipelines.emplace_back", tess)
        self.assertIn("result.MeshPipelineState && result.RasterizationPipelineState", tess)

    def test_failed_pipeline_skips_only_draws(self):
        self.assertIn("mesh.pso = raster.pso = 0;", CTX)
        native = read("winemetal/unix/winemetal_unix.c")
        encoder = native.split("_MTLRenderCommandEncoder_encodeCommands(void *obj)", 1)[1].split("return STATUS_SUCCESS;", 1)[0]
        self.assertIn("pipelineFailed = !body->pso;", encoder)
        self.assertIn("if (!pipelineFailed)\n        [encoder setRenderPipelineState:", encoder)
        cases = encoder.split("case WMTRenderCommand")[1:]
        self.assertGreaterEqual(sum("[encoder draw" in case for case in cases), 13)
        for case in cases:
            self.assertEqual("[encoder draw" in case, "if (pipelineFailed)\n        break;" in case)

    def test_failed_compute_does_not_reuse_previous_pipeline(self):
        bind = CTX.split("FinalizeCurrentComputePipeline() {", 1)[1].split("PreDispatch() {", 1)[0]
        self.assertNotIn("if (!ComputePipeline.PipelineState)", bind)
        self.assertIn("cmd.pso = ComputePipeline.PipelineState;", bind)
        self.assertIn("!ThreadGroupCountX || !ThreadGroupCountY || !ThreadGroupCountZ", CTX)
        native = read("winemetal/unix/winemetal_unix.c")
        compute = native.split("_MTLComputeCommandEncoder_encodeCommands(void *obj)", 1)[1].split("return STATUS_SUCCESS;", 1)[0]
        self.assertIn("BOOL pipelineReady = NO;", compute)
        self.assertIn("pipelineReady = body->pso &&", compute)
        for axis in ("width", "height", "depth"):
            self.assertIn("body->threadgroup_size." + axis, compute)
        for case in compute.split("case WMTComputeCommand")[1:]:
            guarded = case.startswith(("Dispatch", "SetPSO"))
            self.assertEqual("if (!pipelineReady)" in case, guarded)

    def test_error_lifetime_and_conversion(self):
        native = read("winemetal/unix/winemetal_unix.c")
        for name in ("_MTLDevice_newLibrary", "_MTLDevice_newRenderPipelineState", "_MTLDevice_newComputePipelineState",
                     "_MTLDevice_newMeshRenderPipelineState", "_MTLLibrary_newFunctionWithConstants"):
            body = native.split(name + "(void *obj) {", 1)[1].split("return STATUS_SUCCESS;", 1)[0]
            native_error = body.partition("#ifdef DXMT_NATIVE")[2].partition("#else")[0]
            self.assertIn("params->ret_error = (obj_handle_t)[err retain];", native_error, name)
        string = read("winemetal/Metal.hpp").split("getUTF8String() {", 1)[1].split("return str;", 1)[0]
        self.assertIn("if (!len)", string)
        self.assertIn("if (!getCString(", string)
        self.assertNotIn("char str[", string)

    def test_startup_failure_and_chunk_accounting(self):
        cmd = read("dxmt/dxmt_command.cpp")
        self.assertIn("if (!library_)", cmd)
        self.assertIn("throw MTLD3DError", cmd)
        self.assertNotIn("abort();", cmd)
        self.assertIn("catch (const MTLD3DError", read("d3d11/d3d11.cpp"))
        queue = read("dxmt/dxmt_command_queue.cpp")
        start = queue.split("CommandQueue::~CommandQueue()", 1)[0]
        self.assertLess(start.index("cmd_library(device)"), start.index("encodeThread = dxmt::thread"))
        self.assertLess(start.index("finishThread = dxmt::thread"), start.index("encodeThread.join();"))
        self.assertLess(start.index("ready_for_encode.notify_one()"), start.index("encodeThread.join();"))
        submit = queue.split("CommitCurrentChunk() {", 1)[1].split("#else", 1)[0]
        self.assertLess(submit.index("chunk_ongoing.fetch_add("), submit.index("ready_for_encode.fetch_add("))
        self.assertIn("if (!threads)", TASKS)
        self.assertIn("max_threads = threads;", TASKS)

    def test_unavailable_drawable_skips_presentation_but_releases_pass(self):
        present = read("dxmt/dxmt_presenter.cpp").split("Presenter::encodeCommands(", 1)[1]
        before_encoder, marker, after_encoder = present.partition("cmdbuf.renderCommandEncoder(")
        self.assertTrue(marker)
        for guard in ("!drawable", "!target", "!pipeline", "!width || !height"):
            self.assertIn("if (" + guard + ")", before_encoder)
        self.assertIn("if (!encoder)", after_encoder)
        flush = ENC.split("auto drawable = data->presenter->encodeCommands", 1)[1].split("break;", 1)[0]
        self.assertLess(flush.index("if (drawable)"), flush.index("cmdbuf.presentDrawable"))
        self.assertIn("}\n      data->~PresentData();", flush)

    def test_clear_pipeline_keys_and_geometry_setup(self):
        clear = read("dxmt/dxmt_command.cpp").split("ClearRenderTargetContext::begin(", 1)[1]
        self.assertIn("(uint64_t(samples) << 32) | uint32_t(format)", clear)
        self.assertIn("pso_cache_.find(key)", clear)
        self.assertIn("pso_cache_.emplace(key,", clear)
        self.assertIn("pipeline_info.raster_sample_count = samples;", clear)
        self.assertIn("pass_info.default_raster_sample_count = samples;", clear)
        self.assertEqual(CTX.count("if (!enc.emulated_cmd.canMarshalGSDispatchArguments())"), 2)

    @unittest.skipUnless(NATIVE, "pass --native on macOS to run the Objective-C bridge probe")
    def test_native_compute_failure_and_recovery(self):
        native = read("winemetal/unix/winemetal_unix.c")
        with tempfile.TemporaryDirectory() as work:
            probe = Path(work) / "compute-probe"
            # Compile the actual bridge entry points against a recording Metal encoder.
            functions = []
            for name in ("_MTLDevice_newComputePipelineState", "_MTLComputeCommandEncoder_encodeCommands"):
                start = native.index("static NTSTATUS\n" + name + "(void *obj)")
                functions.append(native[start:native.index("\n}", start) + 2])
            (Path(work) / "compute.inc").write_text("\n".join(functions), encoding="utf-8")
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-fblocks", "-fno-objc-arc",
                            "-mmacosx-version-min=15.0", "-framework", "Foundation", "-framework", "Metal",
                            "-I", str(SRC / "winemetal"), "-I", work, str(Path(__file__).with_suffix(".m").resolve()),
                            "-o", str(probe)], check=True)
            subprocess.run([str(probe)], cwd=work, check=True, timeout=20)

    def test_merge_and_flush_order(self):
        self.assertIn("r1->pending_pipelines.splice(r1->pending_pipelines.begin(), r0->pending_pipelines)", ENC)
        self.assertLess(ENC.index("pending_pipelines.splice"), ENC.index("r0->~RenderEncoderData()"))
        flush = ENC.split("ArgumentEncodingContext::flushCommands(", 1)[1]
        self.assertLess(flush.index("checkEncoderRelation("), flush.index("data->pending_pipelines"))
        self.assertLess(flush.index("resolve();"), flush.index("cmdbuf.renderCommandEncoder("))
        chunk = read("dxmt/dxmt_command_queue.hpp")
        self.assertLess(chunk.index("list_enc.execute(enc)"), chunk.index("enc.flushCommands("))

    def test_merged_slot_model(self):
        # The actual compiler can finish before recording, after recording,
        # or return no usable PSO. Merging must not reorder any draw.
        for states in product(("ready", "late", "error"), repeat=3):
            passes = []
            for i, state in enumerate(states):
                slot = [i if state == "ready" else None]
                fixups = [] if state == "ready" else [(slot, i)]
                passes.append(([slot, ("draw", i)], fixups))
            while len(passes) > 1:
                commands, pending = passes.pop()
                passes[-1][0].extend(commands)
                passes[-1][1].extend(pending)
            commands, pending = passes[0]
            for slot, i in pending:
                if states[i] == "late":
                    slot[0] = i
            for i, state in enumerate(states):
                self.assertEqual(commands[2*i:2*i+2], [[None if state == "error" else i], ("draw", i)])

    def test_shared_tessellation_mesh(self):
        tess = read("d3d11/d3d11_pipeline_tess.cpp")
        key, rest = tess.split("meshes.try_emplace(key)", 1)
        for field in ("VertexShader", "InputLayout", "HullShader", "IndexBufferFormat"):
            self.assertIn("pDesc->" + field, key.split("TessellationMeshKey key", 1)[1])
        create, reuse = rest.split("mesh_ = it->second;", 1)
        self.assertLess(create.index("if (inserted || it->second->CompilationFailed())"), create.index("it->second->SubmitWork()"))
        self.assertEqual(tess.count("it->second->SubmitWork()"), 1)
        self.assertLess(reuse.index("state_rasterization_ = device_->NewRenderState"),
                        reuse.index("if (!mesh_->IsReady())"))
        self.assertIn("return mesh_.ptr();", reuse)
        self.assertIn("if (state_rasterization_)\n      return this;", reuse)

    def test_empty_draws(self):
        for name, guard in (("Draw", "!VertexCount"), ("DrawIndexed", "!IndexCount"),
                            ("DrawInstanced", "!VertexCountPerInstance || !InstanceCount"),
                            ("DrawIndexedInstanced", "!IndexCountPerInstance || !InstanceCount")):
            draw = CTX.split("\n  " + name + "(", 1)[1].split("PreDraw<", 1)[0]
            self.assertIn("if (" + guard + ")\n      return;", draw)
        self.assertIn("!reflection.ThreadsPerPatch || reflection.ThreadsPerPatch > 32", CTX)
        for count in ("VertexCountPerInstance", "IndexCountPerInstance"):
            self.assertIn("!NumControlPoint || " + count + " < NumControlPoint || !InstanceCount", CTX)
        metal = read("dxmt/dxmt_command.metal")
        self.assertIn("count ? (count - 1) / task.vertex_count_per_warp + 1 : 0", metal)
        for width in (30, 31, 32):
            for count in (0, 1, width - 1, width, width + 1, 2**32 - 1):
                groups = (count - 1) // width + 1 if count else 0
                self.assertEqual(groups, (count + width - 1) // width)

    def test_worker_handoff(self):
        worker = TASKS.split("task_scheduler<Task>::worker_func()", 1)[1]
        self.assertNotIn("notify_all()", worker)
        self.assertLess(worker.index("task_trait.set_done("), worker.index("task = dependents.front()"))
        self.assertIn("dependents.size() > 1", worker)
        self.assertIn("task_continuation_queue_.push(dependents[i])", worker)
        self.assertLess(worker.index("task_trait.get_done("), worker.index("task_continuation_.insert("))

    def test_shared_dependency_model(self):
        # All submit orders, including two PSOs sharing both shader tasks.
        needs = {"a": "vp", "b": "vp", "c": "v", "v": "", "p": ""}
        for order in permutations(needs):
            pending, ready, done = defaultdict(list), deque(order), Counter()
            while ready:
                task = ready.popleft()
                while True:
                    missing = next((s for s in needs[task] if not done[s]), None)
                    if missing is not None:
                        pending[missing].append(task)
                        break
                    done[task] += 1
                    released = pending.pop(task, [])
                    if not released:
                        break
                    task = released[0]
                    ready.extendleft(reversed(released[1:]))
            self.assertEqual(done, Counter(needs.keys()), order)
            self.assertFalse(pending)

    def test_shutdown_order(self):
        device = read("d3d11/d3d11_device.cpp")
        cache = read("d3d11/d3d11_pipeline_cache.cpp")
        self.assertLess(device.index("> pipeline_cache_;"), device.index("pipelines_cs_;"))
        self.assertLess(device.index("pipelines_cs_;"), device.index("> scheduler_;"))
        self.assertLess(cache.index(">> shaders_;"), cache.index("pipelines_;"))
        shutdown = TASKS.split("::~task_scheduler()", 1)[1]
        self.assertLess(shutdown.index("lock(worker_mutex_)"), shutdown.index("stopping_ = true"))
        self.assertLess(shutdown.index("stopping_ = true"), shutdown.index("worker.join()"))

    def test_compile_resource_cleanup(self):
        compiler = read("airconv/dxbc_converter.cpp")
        self.assertEqual(compiler.count("new SM50ErrorInternal()"), 1)
        self.assertNotIn("new SM50ErrorInternal()", compiler.split("AIRCONV_API int SM50Initialize(", 1)[1])
        self.assertEqual(compiler.count("return reportSM50ConversionError("), 6)
        shader = read("d3d11/d3d11_shader.cpp")
        self.assertLess(shader.index("newLibraryFromNativeBuffer("), shader.index("SM50DestroyBitcode("))
        self.assertLess(shader.index("SM50DestroyBitcode("), shader.index("if (err)"))


if __name__ == "__main__":
    if NATIVE:
        sys.argv.remove("--native")
    unittest.main()

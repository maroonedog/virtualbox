"""Build-free source checks and scheduling models for DXMT compilation."""
from collections import Counter, defaultdict, deque
from itertools import permutations, product
from pathlib import Path
import unittest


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
        key, rest = tess.split("meshes.try_emplace(vertex.ptr())", 1)
        for field in ("VertexShader", "InputLayout", "HullShader", "IndexBufferFormat"):
            self.assertIn("pDesc->" + field, key.split("auto vertex = ", 1)[1])
        create, reuse = rest.split("mesh_ = it->second;", 1)
        self.assertLess(create.index("if (inserted)"), create.index("it->second->SubmitWork()"))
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
    unittest.main()

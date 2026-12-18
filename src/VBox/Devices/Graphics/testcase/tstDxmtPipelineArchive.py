"""Build-free source checks and lifecycle models for native DXMT archives."""
from pathlib import Path
import re
import unittest


SRC = Path(__file__).resolve().parents[4] / "libs/dxmt-0.60/src"


def read(path):
    return (SRC / path).read_text(encoding="utf-8")


ARCHIVE = read("winemetal/unix/vbox_pipeline_archive.h")
BRIDGE = read("winemetal/unix/winemetal_unix.c")
DEVICE = read("d3d11/d3d11_device.cpp")
STATE = read("d3d11/d3d11_state_object.cpp")
CACHE = read("d3d11/d3d11_metallib_cache.hpp")


class PipelineArchiveChecks(unittest.TestCase):
    def test_native_paths_and_opt_out(self):
        pipeline = read("d3d11/d3d11_pipeline.cpp")
        tess = read("d3d11/d3d11_pipeline_tess.cpp")
        self.assertIn("NewRenderState(info, err)", pipeline)
        self.assertIn("NewComputeState(cs.Function, err)", pipeline)
        self.assertIn("NewRenderState(info, err)", tess)
        self.assertIn("NewMeshState(info_mesh, err)", tess)
        self.assertIn("NewMeshState(info, err)", read("d3d11/d3d11_pipeline_gs.cpp"))
        self.assertIn("return device.newRenderPipelineState(info, error);", DEVICE.split("::NewMeshState(", 1)[1])
        self.assertIn("VBOX_DXMT_DISABLE_PIPELINE_CACHE", ARCHIVE)
        self.assertIn("return device.newRenderPipelineState(info, error);", DEVICE)
        self.assertIn("return device.newComputePipelineState(function, error);", DEVICE)

    def test_hits_and_clean_miss_retry(self):
        render, rest = ARCHIVE.split("vboxNewRenderState(", 1)[1].split("vboxNewMeshState(", 1)
        mesh, compute = rest.split("VBoxDxmtNewComputeState(", 1)
        for path in (render, mesh, compute):
            self.assertLess(path.index("descriptor.binaryArchives = cache->readers"),
                            path.index("MTLPipelineOptionFailOnBinaryArchiveMiss"))
            self.assertLess(path.index("MTLPipelineOptionFailOnBinaryArchiveMiss"),
                            path.index("descriptor.binaryArchives = nil"))
            self.assertLess(path.index("descriptor.binaryArchives = nil"), path.index("vboxRecordPipeline"))
            self.assertRegex(path, r"if \(state\)\s+vboxRecordPipeline")
        self.assertLess(render.index("return hit;"), render.index("error:error]"))
        self.assertLess(compute.index("if (!state)"), compute.index("options:MTLPipelineOptionNone"))
        self.assertLess(mesh.index("return hit;"), mesh.index("options:MTLPipelineOptionNone"))
        self.assertIn("@available(macOS 15.0, *)", mesh)
        self.assertIn("__MAC_OS_X_VERSION_MAX_ALLOWED >= 150000", mesh)

    def test_read_only_default_skips_checkpoints_and_shutdown_save(self):
        opening = ARCHIVE.split("VBoxDxmtOpenArchive(obj_handle_t handle, int directory) {", 1)[1]
        opening = opening.split("return cache;", 1)[0]
        self.assertLess(opening.index("VBOX_DXMT_DISABLE_PIPELINE_CACHE"),
                        opening.index("VBOX_DXMT_EXPERIMENTAL_PIPELINE_WRITES"))
        self.assertRegex(opening, r'cache->lock_fd = -1;\s+const char \*writes = getenv\("VBOX_DXMT_EXPERIMENTAL_PIPELINE_WRITES"\);'
                                  r'\s+if \(writes && strcmp\(writes, "1"\) == 0\)\s+cache->lock_fd = openat\(')
        self.assertLess(opening.index("cache->readers = [archives copy]"),
                        opening.index("if (cache->lock_fd >= 0 && target)"))
        self.assertRegex(opening, r"if \(cache->lock_fd >= 0 && target\) \{[^}]*cache->queue = dispatch_queue_create")
        self.assertEqual(opening.count("cache->queue ="), 1)
        self.assertIn("if (!cache || !cache->queue || dispatch_semaphore_wait", ARCHIVE)
        self.assertRegex(ARCHIVE, r"if \(cache->queue\) \{\s+dispatch_sync\(cache->queue,")
        self.assertIn("if (!cache->queue || !cache->writer ||", ARCHIVE)
        self.assertEqual(ARCHIVE.count("serializeToURL:temp error:&error"), 1)

    def test_bounded_serial_writer_and_shutdown(self):
        self.assertIn("LOCK_EX | LOCK_NB", ARCHIVE)
        self.assertIn("dispatch_semaphore_wait(cache->capacity, DISPATCH_TIME_NOW)", ARCHIVE)
        record = ARCHIVE.split("vboxRecordPipeline(", 1)[1]
        for kind in ("Render", "Compute", "MeshRender"):
            self.assertLess(record.index("dispatch_async("), record.index(f"add{kind}PipelineFunctions"))
        close = ARCHIVE.split("VBoxDxmtCloseArchive(void *opaque)", 1)[1].split("free(cache)", 1)[0]
        self.assertLess(close.index("dispatch_sync("), close.index("vboxSaveArchive("))
        self.assertLess(close.index("vboxSaveArchive("), close.index("close(cache->lock_fd)"))
        self.assertLess(CACHE.index("VBoxDxmtCloseArchive("), CACHE.index("close(directory_)"))
        self.assertLess(DEVICE.index("MetallibCache library_cache_;"), DEVICE.index("> scheduler_;"))

    def test_failed_library_and_missing_shader(self):
        library = BRIDGE.split("_MTLDevice_newLibrary(void *obj)", 1)[1].split("dispatch_release(data)", 1)[0]
        self.assertIn("params->ret_error = (obj_handle_t)[err retain];", library)
        pipeline = read("d3d11/d3d11_pipeline.cpp")
        self.assertLess(pipeline.index("!vs.Function"), pipeline.index("NewRenderState("))
        self.assertLess(pipeline.index("!cs.Function"), pipeline.index("NewComputeState("))

    def test_archive_file_publication(self):
        self.assertIn("lstat(path, st)", ARCHIVE)
        self.assertIn("st->st_size <= VBoxArchiveMaxBytes", ARCHIVE)
        save = ARCHIVE.split("vboxSaveArchive(VBoxDxmtArchive *cache)", 1)[1]
        self.assertLess(save.index("serializeToURL:temp"), save.index("vboxValidArchive(path, &st)"))
        self.assertLess(save.index("vboxValidArchive(path, &st)"), save.index("rename(path,"))
        self.assertIn("unlink(path)", save)

    def test_generation_model(self):
        # Read-only launches must neither create nor replace generations.
        count = int(re.search(r"VBoxArchiveSlots = (\d+)", ARCHIVE)[1])
        slots = [None] * count

        def launch(now, requested, *, writable=False, publish=True):
            known = set().union(*(entry[1] for entry in slots if entry))
            misses = set(requested) - known
            if misses and writable and publish:
                target = min(range(count), key=lambda i: slots[i][0] if slots[i] else 0)
                slots[target] = (now, misses)
            return misses

        self.assertEqual(launch(0, "ab"), set("ab"))
        self.assertFalse(any(slots))
        self.assertEqual(launch(1, "ab", writable=True), set("ab"))
        self.assertFalse(launch(2, "ab"))
        snapshot = slots.copy()
        self.assertEqual(launch(3, "ac"), {"c"})
        launch(4, "d", writable=True, publish=False)
        self.assertEqual(slots, snapshot)
        for n in range(1, count + 1):
            launch(4 + n, [n], writable=True)
        self.assertEqual(launch(10, "ab", writable=False), set("ab"))
        self.assertFalse(launch(11, range(1, count + 1)))

    def test_blend_hash_matches_active_targets(self):
        desc = read("d3d11/d3d11_pipeline.hpp")
        blend = read("d3d11/d3d11_state_object.hpp")
        self.assertIn("PipelineHash(v.NumColorAttachments)", desc)
        self.assertIn("desc_.IndependentBlendEnable ? num_rt : 1", STATE)
        self.assertIn("prefix[0] = hash", blend)
        self.assertIn("prefix[i + 1] = hash", blend)
        self.assertEqual(set(re.findall(r"blend_target_x\.(\w+)", desc)),
                         set(re.findall(r"hash.add\(blend_target\.(\w+)\)", blend)))
        self.assertIn("dual_source_blending_ = desc_.RenderTarget[0].BlendEnable &&", STATE)

    def test_state_registration_and_unused_outputs(self):
        self.assertEqual(STATE.count("cache.try_emplace("), 4)
        self.assertNotIn("cache.at(", STATE)
        self.assertEqual(BRIDGE.count("if (info->colors[i].pixel_format == WMTPixelFormatInvalid)"), 2)
        self.assertEqual(BRIDGE.count("if (!info->colors[i].blending_enabled)"), 2)


if __name__ == "__main__":
    unittest.main()

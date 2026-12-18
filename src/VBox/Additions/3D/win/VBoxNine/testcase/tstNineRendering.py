"""Build-free source checks and transfer models for Windows VBoxNine."""
from pathlib import Path
import re
import unittest


GALLIUM = Path(__file__).resolve().parents[3] / "mesa/mesa-24.0.2/src/gallium"
NINE = GALLIUM / "frontends/nine"
SVGA = GALLIUM / "drivers/svga"
WDDM = Path(__file__).resolve().parents[4] / "win/Graphics/Video/disp/wddm"


def function(path, name):
    source = path.read_text(encoding="utf-8")
    start = re.search(r"^" + name + r"\([^;{}]*\)\s*\{", source, re.MULTILINE).start()
    return source[start:source.index("\n}", start)]


class NineRendering(unittest.TestCase):
    def test_conversion_regions(self):
        for kind, api in (("Surface", "Rect"), ("Volume", "Box")):
            path = NINE / (kind.lower() + "9.c")
            lock = function(path, f"Nine{kind}9_Lock{api}")
            unlock = function(path, f"Nine{kind}9_Unlock{api}")
            self.assertRegex(lock, r"if \(Flags & D3DLOCK_READONLY\)\s+This->write_box.width = 0;")
            self.assertIn("This->write_box = box;", lock)
            self.assertIn("util_format_get_blockwidth", lock)
            self.assertNotIn("This->desc.Width", unlock)
            if kind == "Surface":
                self.assertLess(unlock.index("nine_pointer_weakrelease"), unlock.index("if (!box->width)"))
                self.assertEqual(unlock.count("box->x, box->y,"), 2)
                self.assertIn("src_box.z = 0;", unlock)
            else:
                self.assertIn("This->data_internal && This->write_box.width", unlock)
                self.assertEqual(unlock.count("box.x, box.y, box.z,"), 2)

    def test_nested_notifications(self):
        source = (WDDM / "gallium/GaDdi.cpp").read_text(encoding="utf-8")
        self.assertEqual(source.count("fNotifyWrite = !pData->Flags.ReadOnly"), 2)
        self.assertIn("cLocks == 0 && pAlloc->LockInfo.fNotifyWrite", source)
        # A prior write must not leak into the next read-only lock group.
        pending = True
        for writes in ([False], [True, False], [False, True], [False, False]):
            for depth, write in enumerate(writes):
                pending = write or (depth > 0 and pending)
            self.assertEqual(pending, any(writes))

    def test_upload_and_map_failure(self):
        mapping = function(SVGA / "svga_resource_texture.c", "svga_texture_transfer_map")
        self.assertIn("!(usage & (PIPE_MAP_READ | PIPE_MAP_DIRECTLY))", mapping)
        self.assertRegex(mapping, r"if \(!flushed && !\(usage & PIPE_MAP_UNSYNCHRONIZED\)\)"
                                  r"\s*is_dirty = true;")
        self.assertLess(mapping.index("if ((was_rendered_to || is_dirty) && can_use_upload)"),
                        mapping.index("svga_texture_transfer_map_direct("))
        self.assertIn("if (!map && can_use_upload)", mapping)
        self.assertRegex(mapping, r"pipe_resource_reference\(&st->base.resource, NULL\);\s*FREE\(st\);")

    def test_readback_poll(self):
        path = SVGA / "svga_resource_texture.c"
        ready = function(path, "svga_texture_readback_ready")
        self.assertIn("(usage & PIPE_MAP_DONTBLOCK) ? 0 : OS_TIMEOUT_INFINITE", ready)
        direct = function(path, "svga_texture_transfer_map_direct")
        self.assertLess(direct.index("svga_texture_readback_ready("), direct.index("need_tex_readback("))
        self.assertIn("svga_context_flush(svga, &tex->readback_fence);", direct)
        self.assertEqual(direct.count("svga_texture_readback_ready("), 2)
        eligible = function(path, "svga_can_reuse_readback")
        for guard in ("PIPE_TEXTURE_2D", "last_level == 0", "PIPE_USAGE_DYNAMIC", "nr_samples <= 1",
                      "bind == PIPE_BIND_SAMPLER_VIEW", "!tex->imported", "!tex->exported"):
            self.assertIn(guard, eligible)
        self.assertIn("SVGA_SURFACE_STATE_UPDATED", function(path, "need_tex_readback"))
        destroy = function(SVGA / "svga_resource_buffer.c", "svga_resource_destroy")
        self.assertIn("screen->fence_reference(screen, &tex->readback_fence, NULL);", destroy)

    def test_buffer_wait(self):
        mapping = function(SVGA / "svga_resource_buffer.c", "svga_buffer_transfer_map")
        windows = re.sub(r"#ifndef VBOX_WITH_MESA3D_NINE_SVGA.*?#endif", "", mapping, flags=re.S)
        readback = windows.split("if (need_buf_readback")[1].split("sbuf->dirty = false;")[0]
        self.assertEqual(readback.count("svga_context_finish(svga);"), 1)
        self.assertLess(readback.index("svga_buffer_upload_flush("), readback.index("SVGA3D_ReadbackGBSurface("))
        self.assertLess(readback.index("SVGA3D_ReadbackGBSurface("), readback.index("svga_context_finish("))

    def test_event_poll(self):
        query = function(GALLIUM / "drivers/svga/svga_pipe_query.c", "svga_get_query_result")
        event = query.split("case PIPE_QUERY_GPU_FINISHED:")[1].split("break;")[0]
        self.assertRegex(event, r"wait\s*\?\s*sws->fence_finish\([^;]+:\s*sws->fence_signalled\(")
        self.assertEqual(event.count("sws->fence_finish("), 1)
        self.assertRegex(event, r"if \(status != 0\)\s*return false;\s*vresult->u64 = 1;")

    def test_pending_queries(self):
        path = GALLIUM / "drivers/svga/svga_pipe_query.c"
        for name in ("get_query_result_vgpu9", "get_query_result_vgpu10"):
            body = function(path, name)
            self.assertRegex(body, r"if \(!wait\)\s*return false;\s*"
                                   r"if \(sws->fence_finish\([^;]+ != 0\)\s*return false;")
        body = function(path, "svga_get_query_result")
        self.assertRegex(body, r"if \(ret\)\s+\*result = \(uint64_t\)occResult.samplesRendered;")
        self.assertRegex(body, r"if \(ret\)\s+vresult->b = occResult.anySamplesRendered")

    def test_fixed_function_alpha_sampler(self):
        path = NINE / "nine_ff.c"
        build = function(path, "nine_ff_build_ps")
        select = function(path, "nine_ff_get_ps")
        self.assertIn("nine_ff_stage_uses_texture(key, s)", build)
        self.assertIn("nine_ff_stage_uses_texture(&key, s)", select)
        needs = function(path, "nine_ff_stage_uses_texture")
        for channel in ("color", "alpha"):
            for arg in range(3):
                self.assertIn(f"key->ts[s].{channel}arg{arg} == D3DTA_TEXTURE", needs)
            for op in ("BLENDTEXTUREALPHA", "BLENDTEXTUREALPHAPM"):
                self.assertIn(f"key->ts[s].{channel}op == D3DTOP_{op}", needs)
        self.assertEqual(select.count("& D3DTA_SELECTMASK) == D3DTA_TEXTURE"), 3)
        self.assertRegex(build, r"nine_ff_stage_uses_texture\(key, s\)\) \{\s*ps.s\[s\] = ureg_DECL_sampler"
                                r"[^;]+;\s*ps.vT\[s\] = ureg_DECL_fs_input")

    def test_fixed_function_creation_failure(self):
        path = NINE / "nine_ff.c"
        for stage, name, delete in (("vs", "Vertex", "vs"), ("ps", "Pixel", "fs")):
            build = function(path, "nine_ff_build_" + stage)
            select = function(path, "nine_ff_get_" + stage)
            self.assertRegex(build, r"if \(!ureg\)\s*return NULL;")
            self.assertIn(f"if (FAILED(Nine{name}Shader9_new(", select)
            self.assertLess(select.index("if (!cso)"), select.index(f"Nine{name}Shader9_new("))
            self.assertLess(select.index(f"delete_{delete}_state("), select.index("nine_ff_prune_"))
        self.assertEqual(function(path, "nine_ff_update").count("if (!next)"), 2)
        self.assertIn("if (!nine_ff_init(This))", (NINE / "device9.c").read_text(encoding="utf-8"))
        state = (NINE / "nine_state.c").read_text(encoding="utf-8")
        self.assertEqual(state.count("if (!nine_update_state(device))"), 3)

    def test_missing_index_buffer(self):
        state = (NINE / "nine_state.c").read_text(encoding="utf-8")
        self.assertIn("!context->idxbuf || (context->index_size != 2 && context->index_size != 4)", state)
        self.assertLess(state.index("if (!context->idxbuf ||"), state.index("context->index_offset / context->index_size"))
        self.assertIn("(index_size != 2 && index_size != 4) || (!ibuf && !user_ibuf)", state)

    def test_constant_invalidation(self):
        header = (NINE / "nine_state.h").read_text(encoding="utf-8")
        bits = {key: int(value, 0) << int(shift) for key, value, shift in re.findall(
            r"#define\s+NINE_STATE_(\w+)\s+\((\w+) <<\s*(\d+)\)", header)}
        update = function(NINE / "nine_ff.c", "nine_ff_update")
        masks = re.findall(r"&& \(context->changed.group & \(([^)]+)\)\)", update)
        self.assertEqual(len(masks), 2)
        vs, ps = [sum(bits[key] for key in re.findall(r"NINE_STATE_(\w+)", mask))
                  for mask in masks]
        for key in ("FF_LIGHTING", "FF_MATERIAL", "FF_VSTRANSF", "FF_VS_OTHER",
                    "VIEWPORT", "SWVP", "VS"):
            self.assertTrue(vs & bits[key], key)
            self.assertFalse(ps & bits[key], key)
        for key in ("FF_PS_CONSTS", "PS"):
            self.assertTrue(ps & bits[key], key)
            self.assertFalse(vs & bits[key], key)
        for stage in ("vs", "ps"):
            self.assertRegex(update, rf"if \(context->cso_shader\.{stage} != device->ff\.{stage}->ff_cso\)"
                                     rf"\s*#endif\s*context->changed.group \|= NINE_STATE_{stage.upper()};")

    def test_stream_mapping(self):
        state = NINE / "nine_state.c"
        bind = function(state, "nine_bind_stream_source")
        self.assertRegex(bind, r"!!context->vtxbuf\[i\].buffer.resource != !!res\) \{"
                               r"[^}]*NINE_STATE_VDECL")
        elements = function(state, "update_vertex_elements")
        self.assertRegex(elements, r"b = ve.velems\[n\].vertex_buffer_index;\s*"
                                   r"ve.velems\[n\].vertex_buffer_index = vtxbuf_holes_map\[b\];\s*"
                                   r"ve.velems\[n\].src_stride = context->vtxstride\[b\];")
        command = state.read_text(encoding="utf-8").split(
            "CSMT_ITEM_NO_WAIT(nine_context_draw_indexed_primitive_from_vtxbuf_idxbuf,")[1].split("\n}")[0]
        self.assertLess(command.index("nine_bind_stream_source("), command.index("nine_update_state("))
        self.assertIn("#ifndef VBOX_WITH_MESA3D_NINE_SVGA\n    context->pipe->set_vertex_buffers", command)

    def test_indexed_up(self):
        draw = function(NINE / "device9.c", "NineDevice9_DrawIndexedPrimitiveUP")
        self.assertIn("index_offset = vbuf.buffer_offset + index_start;", draw)
        self.assertIn("vbuf.buffer_offset -= base;", draw)
        self.assertIn("vertex_bytes > INT32_MAX - first_byte", draw)
        alignment = int(re.search(r"index_start = align\(\(unsigned\)vertex_bytes, (\d+)\)", draw)[1])
        self.assertEqual(alignment, 64)
        self.assertIn("align(base, 64) + index_start + index_bytes <= 1024 * 1024", draw)

        def align(size):
            return (size + alignment - 1) // alignment * alignment

        limit = 1024 * 1024
        for width in (2, 4):
            for first, stride, count in ((0, 12, 3), (3, 28, 4), (17, 36, 11),
                                         (0, 64, 16383), (0, 64, 16384)):
                base, size = first * stride, count * stride
                indices = [first, first + count - 1, first + 1]
                data = b"".join(i.to_bytes(width, "little") for i in indices)
                vertices = bytes(range(251)) * ((base + size) // 251 + 1)
                for cursor in (0, 123, limit - 1):
                    # u_upload_alloc may roll over to a fresh buffer.
                    start = align(max(cursor, base))
                    if start + align(size) + len(data) > limit:
                        start = align(base)
                    offset = start + align(size)
                    if offset + len(data) > limit:
                        self.assertEqual(count, 16384)  # Separate uploads.
                        continue
                    self.assertLess(count, 16384)
                    memory = bytearray(limit)
                    memory[start:start + size] = vertices[base:base + size]
                    memory[offset:offset + len(data)] = data
                    for k, expected in enumerate(indices):
                        pos = (offset // width + k) * width
                        index = int.from_bytes(memory[pos:pos + width], "little")
                        address = start - base + index * stride
                        self.assertEqual(memory[address:address + stride],
                                         vertices[expected * stride:(expected + 1) * stride])


if __name__ == "__main__":
    unittest.main()

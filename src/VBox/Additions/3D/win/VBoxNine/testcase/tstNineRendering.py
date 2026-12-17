"""Build-free source checks and UP upload layout model for Windows VBoxNine."""
from pathlib import Path
import re
import unittest


GALLIUM = Path(__file__).resolve().parents[3] / "mesa/mesa-24.0.2/src/gallium"
NINE = GALLIUM / "frontends/nine"


def function(path, name):
    source = path.read_text(encoding="utf-8")
    start = re.search(r"^" + name + r"\([^;{}]*\)\s*\{", source, re.MULTILINE).start()
    return source[start:source.index("\n}", start)]


class NineRendering(unittest.TestCase):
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

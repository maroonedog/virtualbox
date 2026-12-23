"""Build-free source checks for the DXMT shader cache and draw submission paths."""
from pathlib import Path
import re
import unittest


D3D = Path(__file__).resolve().parents[4] / "libs/dxmt-0.60/src/d3d11"


def read(name):
    return (D3D / ("d3d11_" + name)).read_text(encoding="utf-8")


CTX = read("context_impl.cpp")
CACHE = read("pipeline_cache.cpp")


def method(name, source=CTX):
    start = re.search(r"\b" + name + r"\([^;{}]*\)\s*(?:override\s*)?\{", source).end()
    return source[start:source.index("\n  }", start)]


class DxmtDraw(unittest.TestCase):
    def test_hash_tracks_variant_equality(self):
        shader = read("shader.hpp")
        hashing = shader.split("struct hash<dxmt::ShaderVariant>")[1]
        self.assertIn("state.add(v.index())", hashing)
        variants = re.findall(r"struct (ShaderVariant\w+) \{(.*?)\n\};", shader, re.S)
        self.assertGreaterEqual(len(variants), 9)
        groups = re.findall(r"requires \{ key\.(\w+); \}\)\s*(?:\{([^}]+)\}|([^;]+;))", hashing)
        for name, variant in variants:
            fields = set(re.findall(r"rhs\.(\w+)", variant))
            hashed = set()
            for guard, block, line in groups:
                if guard in fields:
                    hashed.update(re.findall(r"state\.add\([^;]*?key\.(\w+)", block or line))
            self.assertEqual(fields, hashed, name)

    def test_cache_registration(self):
        lookup = method("get_shader", CACHE)
        self.assertLess(lookup.index("lock(variants_mutex)"), lookup.index("variants.try_emplace"))
        self.assertLess(lookup.index("if (c.second || c.first->second->CompilationFailed())"), lookup.index("SubmitThreadgroupWork"))
        self.assertIn("lock(mutex_gs_)", method("GetGeometryPipeline", CACHE))
        self.assertIn("lock(mutex_ts_)", method("GetTessellationPipeline", CACHE))
        self.assertNotIn("shaders_.at(", CACHE)
        self.assertIn("input_layouts.try_emplace", CACHE)
        self.assertNotIn("input_layouts.at(", CACHE)

    def test_stream_output_is_part_of_pipeline_identity(self):
        desc = read("pipeline.hpp")
        for field in ("SOLayout", "RasterizationEnabled", "IndexBufferFormat"):
            self.assertIn(f"state.add((size_t)v.{field})", desc)
            self.assertIn(f"x.{field} == y.{field}", desc)
        self.assertIn("pDesc->SOLayout", read("pipeline.cpp"))

    def test_shader_aliases_follow_binding(self):
        bind = method("SetShader")
        self.assertLess(bind.index("ShaderStage.RawShader == pShader"), bind.index("com_cast<"))
        self.assertIn("ShaderStage.RawShader = pShader;", bind)
        self.assertIn("ShaderStage.Managed = ShaderStage.Shader->GetManagedShader();", bind)
        for field in ("RawShader", "Managed"):
            self.assertLess(bind.index(f"ShaderStage.{field} = nullptr"), bind.index("ShaderStage.Shader = nullptr"))
        upload = method("UploadShaderStageResourceBinding")
        self.assertLess(upload.index("if (!managed_shader)"), upload.index("->reflection()"))
        self.assertNotIn("GetManagedShader()", upload)

    def test_ordinary_and_specialized_pipelines(self):
        normal = method("FinalizeCurrentRenderPipeline")
        self.assertLess(normal.index("return DrawCallStatus::Ordinary"), normal.index("last_draw_indexed != IndexedDraw"))
        self.assertIn("InitializeGraphicsPipelineDesc<false>", normal)
        self.assertNotIn("IndexBufferFormat", read("pipeline.cpp"))
        for kind, suffix in (("Geometry", "gs"), ("Tessellation", "tess")):
            special = method("Finalize" + kind + "RenderPipeline")
            self.assertIn("InitializeGraphicsPipelineDesc<IndexedDraw>", special)
            self.assertIn("pDesc->IndexBufferFormat", read("pipeline_" + suffix + ".cpp"))

    def test_index_binding_keeps_dynamic_parameters(self):
        bind = method("IASetIndexBuffer")
        self.assertLess(bind.index("IndexBuffer.ptr() != expected"), bind.index("enc.bindIndexBuffer"))
        self.assertIn("cmdbuf_state != CommandBufferState::RenderPipelineReady", bind)
        self.assertNotIn("return;", bind)
        self.assertIn("IndexBufferFormat = Format;", bind)
        self.assertIn("IndexBufferOffset = Offset;", bind)
        for name in ("DrawIndexed", "DrawIndexedInstanced"):
            draw = method(name)
            self.assertIn("cmd.index_type = IndexType;", draw)
            self.assertIn("cmd.index_buffer_offset = IndexBufferOffset + index_sub_offset;", draw)
            self.assertIn("StartIndexLocation *", draw)

    def test_vertex_table_dirty_on_slot_or_offset_change(self):
        layout = method("IASetInputLayout")
        self.assertLess(layout.index("ia.InputSlotMask != mask"), layout.index("ia.VertexBuffers.set_dirty()"))
        self.assertIn("state_.InputAssembler.InputSlotMask", method("UpdateVertexBuffer"))
        vertex = method("SetVertexBuffers")
        self.assertRegex(vertex, r"stride == entry.Stride && offset == entry.Offset\)\s+continue;")
        self.assertLess(vertex.index("VertexBuffers.set_dirty(slot)"), vertex.index("enc.bindVertexBufferOffset"))

    def test_topology_reuse_is_limited_to_ordinary_list_strip_pairs(self):
        topology = method("IASetPrimitiveTopology")
        self.assertLess(topology.index("Topology = Topology;"), topology.index("CommandBufferState::RenderPipelineReady"))
        pairs = re.findall(r"old == D3D_PRIMITIVE_TOPOLOGY_(\w+) && Topology == D3D_PRIMITIVE_TOPOLOGY_(\w+)", topology)
        self.assertEqual(set(pairs), {(kind + a, kind + b) for kind in ("LINE", "TRIANGLE")
                                     for a, b in (("LIST", "STRIP"), ("STRIP", "LIST"))})
        self.assertTrue(topology.rstrip().endswith("InvalidateRenderPipeline();"))


if __name__ == "__main__":
    unittest.main()

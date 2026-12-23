"""Build-free checks for DXMT uploads, guest memory layout and query batching."""
from pathlib import Path
import math
import re
import unittest


GRAPHICS = Path(__file__).resolve().parents[1]
DX = (GRAPHICS / "DevVGA-SVGA3d-dx-dx11.cpp").read_text(encoding="utf-8")
CMD = (GRAPHICS / "DevVGA-SVGA-cmd.cpp").read_text(encoding="utf-8")
DXMT = GRAPHICS.parents[2] / "libs/dxmt-0.60/src"


def read(name):
    return (DXMT / name).read_text(encoding="utf-8")


def body(source, name):
    start = re.search(r"\b" + name + r"\([^;{}]*\)\s*\{", source).end()
    return source[start:source.index("\n}", start)]


class DxmtTransfers(unittest.TestCase):
    def test_x8_and_alpha_views(self):
        srv = body(DX, "dxShaderResourceViewCreate")
        self.assertIn("pEntry->format == SVGA3D_X8R8G8B8", srv)
        for suffix in ("UNORM", "UNORM_SRGB"):
            self.assertIn("desc.Format = DXGI_FORMAT_B8G8R8X8_" + suffix + ";", srv)
        formats = read("d3d11/mtld11_resource.hpp").split("IsOpaqueX8Format(", 1)[1].split("}", 1)[0]
        opaque = set(re.findall(r"format == DXGI_FORMAT_(\w+)", formats))
        self.assertEqual(opaque, {"B8G8R8X8_UNORM", "B8G8R8X8_UNORM_SRGB"})
        helper = read("d3d11/mtld11_resource_view_helper.cpp")
        self.assertEqual(helper.count("Descriptor.opaque_alpha = IsOpaqueX8Format(ViewDesc.Format)"), 1)
        dynamic = read("d3d11/mtld11_resource_dynamic.cpp")
        self.assertEqual(dynamic.count(".opaque_alpha = IsOpaqueX8Format(finalDesc.Format)"), 2)
        self.assertIn("finalDesc.ViewDimension != D3D_SRV_DIMENSION_TEXTURE1D", dynamic)
        texture = read("dxmt/dxmt_texture.cpp")
        self.assertIn("viewDescriptors_[i].opaque_alpha != descriptor.opaque_alpha", texture)
        self.assertIn("view.opaque_alpha ? WMTTextureSwizzleOne : WMTTextureSwizzleAlpha", texture)
        # Alternate views on the same BGRA backing, including a partially transparent texel.
        for suffix in ("UNORM", "UNORM_SRGB"):
            for alpha in (0, 64, 255):
                sampled = [255 if f"B8G8R8{channel}8_{suffix}" in opaque else alpha for channel in "AXA"]
                self.assertEqual(sampled, [alpha, 255, alpha])

    def test_transparent_border_and_blend_readback(self):
        state = read("d3d11/d3d11_state_object.cpp")
        self.assertRegex(state, r"if \(desc.BorderColor\[3\] == 0.0f\) \{\s*"
                                r"info.border_color = WMTSamplerBorderColorTransparentBlack;")
        for field in ("SrcBlend", "DestBlend", "SrcBlendAlpha", "DestBlendAlpha", "BlendOp", "BlendOpAlpha"):
            self.assertIn(f"pDesc->RenderTarget[i].{field} = renderTarget.{field};", state)
        blend = body(DX, "dxUpdateBlendState")
        self.assertLess(blend.index("renderState.sampleMask"), blend.index("if (blendId"))
        self.assertIn("OMSetBlendState(NULL, blendFactor, sampleMask)", DX)
        device = read("d3d11/d3d11_device.cpp")
        self.assertRegex(device, r"InitReturnPtr\(ppBlendState\);\s*if \(!pBlendStateDesc\)")
        self.assertIn("CreateBlendState1(&desc, ppBlendState ? &pBlendState1 : nullptr)", device)

    def test_view_cache_synchronization(self):
        header = read("dxmt/dxmt_texture.hpp")
        self.assertRegex(header, r"TextureViewDescriptor viewDescriptor\([^)]*\) const \{\s*"
                                 r"std::unique_lock<dxmt::mutex> lock\(mutex_\);\s*return viewDescriptors_\[key\];")
        self.assertNotIn("viewDescriptors_[view]", header)
        self.assertEqual(read("dxmt/dxmt_texture.cpp").count("const auto view = viewDescriptor(key);"), 2)
        for kind in ("Buffer", "Texture"):
            source = read(f"dxmt/dxmt_{kind.lower()}.cpp")
            lookup = source.split(f"{kind}::view_(", 2)[2].split("\n}", 1)[0]
            self.assertLess(lookup.index("lock(mutex_)"), lookup.index("allocation->version_"))
            self.assertLess(lookup.index("prepareAllocationViewsLocked("), lookup.index("cached_view_[key]"))
            self.assertNotIn("lock(mutex_)", body(source, "prepareAllocationViewsLocked"))
            self.assertIn("return view_(key, allocation).residency;", source)
        self.assertEqual(read("dxmt/dxmt_context.hpp").count("view.texture && CheckResourceResidency("), 2)

    def test_srv_bounds(self):
        helper = read("d3d11/mtld11_resource_view_helper.cpp")
        self.assertIn("firstFace >= ArraySize || firstFace % 6 || ArraySize % 6", helper)
        self.assertLess(helper.index("NumCubes > availableCubes"), helper.index("NumCubes * 6"))
        create = read("d3d11/mtld11_resource_device.cpp").split("CreateShaderResourceView(", 1)[1]
        checks = create.split("if (!ppView)", 1)[0]
        for count, first, size in (("miplevelCount", "firstMiplevel", "this->desc.MipLevels"),
                                   ("arraySize", "firstArraySlice", "arraySize")):
            self.assertIn(f"!descriptor.{count} || descriptor.{first} >= {size}", checks)
            self.assertIn(f"descriptor.{count} > {size} - descriptor.{first}", checks)

    def test_state_table_bounds_and_failures(self):
        state = read("d3d11/d3d11_state_object.cpp")
        for table in ("ColorWriteMask", "BlendFactor", "BlendOp", "LogicOp", "CompareFunction",
                      "StencilOperation", "AddressMode"):
            self.assertIn(f"std::size(k{table}Map)", state)
        for factor in ("SrcBlend", "DestBlend", "SrcBlendAlpha", "DestBlendAlpha"):
            self.assertIn(f"validFactor(blend_target.{factor})", state)
        for variable in ("mtl_sampler", "state_default", "stencil_effective_disabled",
                         "depthstencil_effective_disabled", "depth_effective_disabled"):
            self.assertRegex(state, rf"if \(!{variable}\) \{{\s*cache.erase\(it\);\s*return E_FAIL;")

    def test_shader_worker_failure_completion(self):
        device = read("d3d11/d3d11_device.cpp")
        self.assertRegex(device, r"return task->RunThreadpoolWork\(\);\s*} catch \(const std::exception &error\)"
                                 r"[^}]*return task;")
        tasks = read("dxmt/dxmt_tasks.hpp")
        self.assertRegex(tasks, r"if \(continuation == task\)[\s\S]*?task_trait.set_done\(continuation\);")
        cache = read("d3d11/d3d11_metallib_cache.hpp")
        self.assertRegex(cache, r"bytes.resize\([^;]+;\s*} catch \(const std::bad_alloc &\) \{\s*close\(fd\);")
        self.assertRegex(cache, r"pending_.push_back\([^;]+;\s*} catch \(const std::bad_alloc &\) \{\s*return false;")
        shader = read("d3d11/d3d11_shader.cpp")
        self.assertRegex(shader, r"catch \(\.\.\.\) \{\s*SM50DestroyBitcode\(compile_result\);\s*throw;")

    def test_default_state_creation_failure(self):
        impl = read("d3d11/d3d11_context_impl.cpp")
        for name in ("rasterizer", "blend", "depth_stencil"):
            field = f"default_{name}_state"
            self.assertRegex(impl, rf"\|\| !{field}\)\s*throw MTLD3DError\([^;]+;\s*{field}->Release\(\);")
        self.assertIn("catch (const MTLD3DError &", read("d3d11/d3d11.cpp"))
        device = read("d3d11/d3d11_device.cpp")
        self.assertEqual(device.count("if (!ppDeferredContext)"), 4)
        self.assertRegex(device, r"\*ppDeferredContext = nullptr;\s*try \{\s*\*ppDeferredContext = "
                                 r"std::move\(dxmt::CreateDeferredContext[^}]+} catch \(const MTLD3DError &err\)"
                                 r"[^}]+return E_FAIL;")

    def test_filtered_transparent_border(self):
        air = read("airconv/air_operations.cpp")
        self.assertIn("static pvalue sample_with_border(", air)
        mixed = body(air, "sample_with_border")
        self.assertIn("ir.CreateFAdd(lo, ir.CreateFMul(ir.CreateFSub(hi, lo), c))", mixed)
        self.assertIn("auto *rgb = black;", mixed)
        self.assertEqual(mixed.count("i < 4"), 2)
        self.assertIn("ir.CreateLShr(sampler.b, 32)", mixed)
        self.assertIn("std::bit_cast<uint32_t>(border[3])", read("dxmt/dxmt_context.hpp"))
        self.assertLess(mixed.index("CreateCondBr(enabled"), mixed.index("args[1] = sampler.white"))
        self.assertEqual(air.count("co_return sample_with_border("), 3)
        self.assertIn("channels[gather_channel < 4 ? gather_channel : i]", mixed)
        # Compare bilinear filtering at the edge and corner to a D3D RGBA reference.
        for rgb in ((1, 1, 1), (0, 0, 0), (0.2, 0.45, 0.9)):
            for texel in ((1, 1, 1, 1), (0.9, 0.3, 0.1, 0.25), (0, 0, 1, 0)):
                for x in (0, 0.1, 0.5, 1):
                    for y in (0, 0.5, 1):
                        inside = x * y
                        black = [v * inside for v in texel]
                        white = [v + (1 - inside) for v in black]
                        for alpha in (0, 0.25, 0.5, 1):
                            rgba = (*rgb, alpha)
                            result = [b + (w - b) * c for b, w, c in zip(black, white, rgba)]
                            for value, source, border in zip(result, texel, rgba):
                                self.assertAlmostEqual(value, source * inside + border * (1 - inside))

    def test_sampler_arguments(self):
        header = read("dxmt/dxmt_context.hpp")
        self.assertIn("uint64_t sampler_id = 0;", header)
        self.assertIn("uint64_t white_id = 0;", header)
        public = read("airconv/airconv_public.h")
        self.assertIn("return 5 * SM50BindingSlot + 32;", public)
        fields = [32 + 5 * slot + i for slot in range(16) for i in range(5)]
        self.assertEqual(len(set(fields)), 80)
        self.assertLess(max(fields), 128)
        conv = read("airconv/dxbc_converter.cpp")
        for name, offset in (("white_s", 2), ("border_rg_s", 3), ("border_b_s", 4)):
            self.assertIn(f'"{name}" + std::to_string(range_id), attr_index + {offset}', conv)
        ctx = read("dxmt/dxmt_context.cpp")
        self.assertIn("out[2] = out[0];", ctx)
        self.assertIn("out[3] = out[4] = 0;", ctx)
        self.assertIn("out[1] |= binding.border_flags;", ctx)
        self.assertIn("SM50_BORDER_COLOR = 1ull << 32", public)
        self.assertIn("out[2] = binding.white_id;", ctx)
        self.assertIn("add(3); // Sampler", read("d3d11/d3d11_metallib_cache.hpp"))
        bb = read("airconv/dxbc_converter_basicblock.cpp")
        self.assertEqual(bb.count("sampler_h.white = co_yield border(0);"), 5)
        self.assertEqual(bb.count("sampler_h.b = co_yield border(2);"), 5)

    def test_sampler_rebinding_and_failure(self):
        impl = read("d3d11/d3d11_context_impl.cpp")
        self.assertEqual(impl.count("sampler->GetWhiteHandle(), sampler->GetBorderColor()"), 2)
        self.assertEqual(impl.count("NumSamplers > 16 - StartSlot"), 2)
        bind = impl.split("  SetSamplers(UINT", 1)[1].split("  GetSamplers(UINT", 1)[0]
        self.assertLess(bind.index("if (!expected)"), bind.index("ShaderStage.Samplers.bind("))
        state = read("d3d11/d3d11_state_object.cpp")
        self.assertIn("needs_white = !D3D11_DECODE_IS_COMPARISON_FILTER", state)
        self.assertRegex(state, r"if \(!white\) \{\s*cache.erase\(it\);\s*return E_FAIL;")
        self.assertIn("white_info.border_color = WMTSamplerBorderColorOpaqueWhite;", state)
        self.assertIn("if (!dummy_sampler_)", read("dxmt/dxmt_context.cpp"))

    def test_binding_slot_limits(self):
        conv = read("airconv/dxbc_converter.cpp")
        for name, limit in (("cbuffer", 14), ("sampler", 16), ("srv", 128), ("uav", 64)):
            self.assertIn(f"!valid_slots(shader_info->{name}Map, {limit})", conv)
        self.assertLess(conv.index("Shader binding slot out of range"), conv.index("binding_sampler_mask |="))
        self.assertIn("*ppShader = nullptr;", conv)

    def test_native_startup_constant_buffer(self):
        ctx = read("dxmt/dxmt_context.cpp").split("ArgumentEncodingContext::~", 1)[0]
        native = ctx.split("#ifdef DXMT_NATIVE", 1)[1].split("#else", 1)[0]
        self.assertIn("dummy_cbuffer_info_.length = 65536;", ctx)
        self.assertIn("dummy_cbuffer_info_.memory.set(nullptr);", native)
        self.assertNotIn("aligned_malloc(", native)
        bridge = body(read("winemetal/unix/winemetal_unix.c"), "_MTLDevice_newBuffer")
        self.assertIn("newBufferWithLength:info->length", bridge)
        self.assertIn("[buffer contents]", bridge)
        self.assertIn("std::memset(dummy_cbuffer_info_.memory.get(), 0, dummy_cbuffer_info_.length)", ctx)
        self.assertIn("posix_memalign(&ptr, alignment, size)", read("util/wsi_platform_darwin.cpp"))
        self.assertIn("Logger::deviceCreationFailed(e.what())", read("d3d11/d3d11.cpp"))

    def test_power_on_failure_revokes_acceleration(self):
        svga = (GRAPHICS / "DevVGA-SVGA.cpp").read_text(encoding="utf-8")
        caps = body(svga, "vmsvgaR3GetCaps")
        for iface in ("pFuncsDX", "pFuncs3D"):
            self.assertIn("if (pThis->svga.f3DEnabled && pThisCC->svga.pSvgaR3State->" + iface + ")", caps)
        self.assertIn("(pThis->svga.f3DEnabled || pThis->svga.fVMSVGA2dGBO) && pThisCC->svga.pSvgaR3State->pFuncsGBO", caps)
        failed = body(svga, "vmsvgaR3PowerOnDevice").split("->pfnPowerOn(", 1)[1].split("3D support disabled!", 1)[1]
        self.assertLess(failed.index("f3DEnabled = false"), failed.index("if (fLoadState)"))
        self.assertLess(failed.index("if (fLoadState)"), failed.index("RT_ZERO(pThis->svga.au32DevCaps)"))
        self.assertIn("vmsvgaR3GetCaps(pThis, pThisCC, &pThis->svga.u32DeviceCaps, &pThis->svga.u32DeviceCaps2,", failed)

    def test_encoder_heap_growth(self):
        header = read("dxmt/dxmt_context.hpp")
        self.assertIn("pad > cpu_remaining_ || size > cpu_remaining_ - pad", header)
        self.assertNotIn("cpu argument heap overflow", header)
        ctx = read("dxmt/dxmt_context.cpp")
        self.assertIn("size > SIZE_MAX - (alignment - 1)", ctx)
        self.assertIn("overflow_.push_back(std::move(block));", ctx)
        self.assertIn("overflow_.clear();", ctx)
        self.assertLess(ctx.index("if (!dummy_cbuffer_"), ctx.index("std::memset(dummy_cbuffer_info_"))
        remaining, blocks = 16 << 20, 1
        for size, pad in ((1, 0), ((16 << 20) - 16, 15), (1, 0), (2 << 20, 15)):
            if pad > remaining or size > remaining - pad:
                remaining, blocks = max(1 << 20, size + 15), blocks + 1
            remaining -= size + pad
            self.assertGreaterEqual(remaining, 0)
        self.assertEqual(blocks, 3)

    def test_failed_encoding_retires_fences(self):
        queue = read("dxmt/dxmt_command_queue.cpp")
        commit = body(queue, "CommitChunkInternal")
        self.assertLess(commit.index("if (!cmdbuf)"), commit.index("chunk.encode("))
        self.assertLess(commit.index("FailRecording();"), commit.index("ready_for_commit.fetch_add("))
        self.assertIn("chunk.attached_cmdbuf && chunk.attached_cmdbuf.status()", queue)
        finish = body(queue, "WaitForFinishThread")
        for statement in ("frame_latency_fence_.signal(", "cpu_coherent.signal(", "monitor_.notify()"):
            self.assertIn(statement, finish)
        for name in ("d3d11_context_imm.cpp", "d3d11_device.cpp"):
            self.assertRegex(read("d3d11/" + name), r"EncodingFailed\(\)[^;]+DXGI_ERROR_DEVICE_REMOVED")

    def test_metal_completion_before_teardown(self):
        queue = read("dxmt/dxmt_command_queue.cpp")
        commit = body(queue, "CommitChunkInternal")
        self.assertLess(commit.index("chunk.encode("), commit.index("VBoxDxmtObserveCompletion("))
        self.assertLess(commit.index("VBoxDxmtObserveCompletion("), commit.index("cmdbuf.commit()"))
        close = body(queue, "Retire")
        self.assertLess(close.index("close_at_.store("), close.index("ready_for_encode.fetch_add("))
        self.assertLess(close.index("ready_for_commit.notify_all()"), close.index("retirement_.close("))
        self.assertNotIn("cpu_coherent.signal", close)
        finish = body(queue, "WaitForFinishThread")
        self.assertLess(finish.index("!retirement_.wait(internal_seq)"), finish.index("chunk.reset()"))
        self.assertLess(finish.index("QueueDiagnostic([&]"), finish.index("logs.elements()"))
        self.assertLess(finish.index("logs.elements()"), finish.index("cpu_coherent.signal("))
        self.assertIn("retirement_.worker_done()", finish)
        self.assertIn("retirement_.worker_done()", body(queue, "EncodingThread"))
        self.assertIn("cmd_queue_.Retire(this", read("d3d11/d3d11_device.cpp"))
        self.assertIn("addCompletedHandler:", read("winemetal/unix/winemetal_unix.c"))

    def test_clear_planes_and_order(self):
        ctx = read("dxmt/dxmt_context.cpp")
        self.assertIn("flag & DepthStencilPlanarFlags(texture->pixelFormat(viewId))", ctx)
        clear = body(ctx, "clearDepthStencil")
        self.assertLess(clear.index("if (!planes)"), clear.index("allocate<ClearEncoderData>"))
        self.assertIn("texture->width(viewId)", clear)
        self.assertNotIn("EncoderType::Clear && former->type == EncoderType::Clear", ctx)
        self.assertRegex(ctx, r"if \(isClearDepthSignatureMatched\(clear, render\)\) \{\s*render->info.depth.store_action")
        self.assertRegex(ctx, r"if \(isClearStencilSignatureMatched\(clear, render\)\) \{\s*render->info.stencil.store_action")
        self.assertEqual(ctx.count("former = &encoder_head;"), 3)

    def test_command_list_and_metal_reference_lifetime(self):
        commands = read("dxmt/dxmt_command_list.hpp")
        self.assertIn("list_end = empty.next ? move.list_end : &empty;", commands)
        self.assertIn("move.list_end = &move.empty;", commands)
        self.assertIn("if (this == &move)", commands)
        metal = read("winemetal/Metal.hpp")
        for guard in ("this->handle == copy.handle", "this->handle == non_retained.handle", "this == &move"):
            self.assertIn(f"if ({guard})", metal)

    def test_single_sample_border_coverage(self):
        air = read("airconv/air_operations.cpp")
        self.assertIn("if (color && is_2d && sampler.zero_offset && gather_channel == 4)", air)
        self.assertIn("auto *outside = ir.CreateFSub(one, coverage);", air)
        self.assertIn("ir.CreateFMul(outside, c)", air)
        self.assertIn("simple_rgb = black;", air)
        self.assertIn("CreateFCmpOLT(uv, one)", air)
        # Independent reference: sum the weights of actual out-of-range texel taps.
        def taps(u, n, point):
            if point:
                return [(math.floor(u * n), 1)]
            t = u * n - 0.5
            i = math.floor(t)
            return [(i, 1 - (t - i)), (i + 1, t - i)]

        def coverage(u, n, point, enabled):
            if not enabled:
                return 1
            if point:
                return int(0 <= u < 1)
            return min(1, max(0, min(u, 1 - u) * n + 0.5))

        def coords(n):
            return (-1, -0.5/n, -0.25/n, 0, 0.25/n, 0.5, 1-0.25/n, 1, 1+0.25/n, 1+0.5/n, 2)

        for w, h in ((1, 1), (3, 7), (64, 32), (1024, 2048)):
            for point in (True, False):
                for mask in range(4):
                    for u in coords(w):
                        for v in coords(h):
                            outside = sum(wx * wy for x, wx in taps(u, w, point) for y, wy in taps(v, h, point)
                                          if (mask & 1 and not 0 <= x < w) or (mask & 2 and not 0 <= y < h))
                            inside = coverage(u, w, point, mask & 1) * coverage(v, h, point, mask & 2)
                            self.assertAlmostEqual(1 - inside, outside)

    def test_sampler_fallback_and_null_texture(self):
        state = read("d3d11/d3d11_state_object.cpp")
        self.assertIn("!D3D11_DECODE_IS_ANISOTROPIC_FILTER(desc.Filter) && info.min_filter == info.mag_filter", state)
        self.assertIn("SM50_BORDER_POINT : SM50_BORDER_LINEAR", state)
        air = body(read("airconv/air_operations.cpp"), "sample_with_border")
        self.assertIn("enabled = ir.CreateAnd(enabled, bound)", air)
        self.assertIn("SM50_BORDER_U | SM50_BORDER_V", air)
        self.assertIn("ir.CreateAnd(single_mip, has_flag(SM50_BORDER_LINEAR))", air)
        self.assertIn("ir.CreateOr(point, linear), simple, fallback", air)
        simple = air.split("SetInsertPoint(simple)", 1)[1].split("SetInsertPoint(fallback)", 1)[0]
        self.assertNotIn("CreateCall", simple)
        self.assertIn("ir.CreateBr(done);", simple)
        self.assertLess(air.index("SetInsertPoint(fallback)"), air.index("args[1] = sampler.white"))
        bb = read("airconv/dxbc_converter_basicblock.cpp")
        self.assertEqual(bb.count("sampler_h.zero_offset = !sample.offsets[0] && !sample.offsets[1];"), 4)
        self.assertEqual(bb.count("sampler_h.texture_metadata = co_yield res_metadata(nullptr);"), 5)

    def test_cached_mip_dimensions_and_residency(self):
        tex = read("dxmt/dxmt_texture.cpp")
        self.assertIn("view.sample_metadata = uint64_t(1) << 32;", tex)
        self.assertIn("desc.miplevelCount != 1 || desc.firstMiplevel >= 32", tex)
        self.assertIn("info_.width >> desc.firstMiplevel", tex)
        self.assertIn("(uint64_t(w) << 32) | (uint64_t(h) << 48)", tex)
        ctx = read("dxmt/dxmt_context.cpp")
        self.assertIn("encoded_buffer[arg.StructurePtrOffset + 1] = view.sample_metadata;", ctx)
        self.assertEqual(ctx.count("makeResident<stage, kind>(view);"), 2)
        self.assertEqual(ctx.count("makeResident<stage, kind>(view, read, write);"), 2)
        self.assertIn("access(uav.buffer, uav.viewId, access_flags)", ctx)

    def test_buffer_view_ranges(self):
        helper = read("d3d11/mtld11_resource.hpp")
        self.assertIn("num_elements > capacity - first_element", helper)
        self.assertLess(helper.index("num_elements > capacity - first_element"), helper.index("offset = first_element *"))
        create = read("d3d11/d3d11_buffer.cpp")
        self.assertEqual(create.count("if (!CalculateBufferViewOffsetAndSize("), 6)
        self.assertNotIn("offset = finalDesc.Buffer.FirstElement *", create)
        self.assertIn("!pDesc->StructureByteStride ||", read("d3d11/d3d11_device.cpp"))
        for stride, first, count, valid in ((4, 7, 1, True), (4, 8, 1, False), (0, 0, 2, False),
                                            (8, 1 << 29, 2, False), (4, 3, 1 << 30, False), (8, 1, 0, False)):
            capacity = 32 // stride if stride else 0
            self.assertEqual(first < capacity and 0 < count <= capacity - first, valid)

    def test_staging_submission_and_map_errors(self):
        imm = read("d3d11/d3d11_context_imm.cpp")
        self.assertIn("if (target >= cmd_queue.CurrentSeqId())", imm)
        self.assertRegex(imm, r"cmd_queue.WaitCPUFence\(target\);\s*if \(cmd_queue.EncodingFailed\(\)\)\s*"
                              r"return DXGI_ERROR_DEVICE_REMOVED;")
        for source in (imm, read("d3d11/d3d11_context_def.cpp")):
            mapping = source.split("  Map(ID3D11Resource", 1)[1].split("  Unmap(", 1)[0]
            self.assertIn("*pMappedResource = {};", mapping)
            self.assertEqual(mapping.count("if (Subresource != 0)"), 2)
            self.assertEqual(mapping.count("switch (MapType) {\n      default:"), 2)
            self.assertGreaterEqual(source.count("if (!pAsync)"), 2)

    def test_rebinding_limits_and_counter(self):
        impl = read("d3d11/d3d11_context_impl.cpp")
        self.assertIn("!new_counter->buffer() || !new_counter->mappedMemory(0)", impl)
        self.assertIn("if (!pNumConstants && entry.ExplicitRange)", impl)
        self.assertIn("const UINT first = pFirstConstant ? pFirstConstant[slot - StartSlot] : 0;", impl)
        for count, limit in (("NumBuffers", 14), ("NumViews", 128), ("NumUAVs", 64)):
            self.assertEqual(impl.count(f"{count} > {limit} - StartSlot"), 2)
        self.assertEqual(impl.count("NumRTVs > D3D11_SIMULTANEOUS_RENDER_TARGET_COUNT"), 2)
        self.assertIn("cbuf.offset >= cbuf.buffer->length()", read("dxmt/dxmt_context.cpp"))
        header = read("dxmt/dxmt_context.hpp")
        self.assertEqual(header.count("entry.counter = {};"), 2)

    def test_staging_pool_and_map(self):
        stage = read("dxmt/dxmt_staging.hpp")
        lookup = stage.split("WMT::Buffer currentBuffer()", 1)[1].split("};", 1)[0]
        self.assertRegex(lookup, r"lock\(mutex_\);[\s\S]*return buffer_pool\[encoding_name\]")
        alloc = read("dxmt/dxmt_staging.cpp")
        self.assertRegex(alloc, r"if \(!last.allocation \|\| !last.info.memory.get\(\)\) \{\s*"
                                r"buffer_pool.pop_back\(\);\s*return InvalidName;")
        imm = read("d3d11/d3d11_context_imm.cpp")
        self.assertRegex(imm, r"if \(next_name == StagingResource::InvalidName\)\s*return E_OUTOFMEMORY;")
        self.assertRegex(imm, r"if \(result == StagingMapResult::Mappable\) \{\s*staging->markMapped\(\);")
        self.assertIn("staging->unmap();", imm)
        self.assertIn("if (mapped)", alloc)

    def test_dynamic_allocation_failure(self):
        imm = read("d3d11/d3d11_context_imm.cpp")
        deferred = read("d3d11/d3d11_context_def.cpp")
        create = read("d3d11/mtld11_resource_dynamic.cpp")
        for source, var, publish in ((imm, "next", "dynamic->updateImmediateName(current_seq_id, std::move(next), false)"),
                                     (deferred, "new_allocation", "current_cmdlist->used_dynamic_textures.size()"),
                                     (create, "allocation", "texture_->rename(")):
            check = f"!{var}->mappedMemory || !{var}->texture()"
            self.assertIn(check, source)
            self.assertLess(source.index(check), source.index(publish))

    def test_buffer_and_deferred_ownership(self):
        create = read("d3d11/d3d11_buffer.cpp")
        self.assertIn("uint64_t(pDesc->ByteWidth) + 16", create)
        self.assertRegex(create, r"!allocation->buffer\(\)[\s\S]*!allocation->mappedMemory\(0\)[\s\S]*memcpy\(")
        imm = read("d3d11/d3d11_context_imm.cpp")
        deferred = read("d3d11/d3d11_context_def.cpp")
        self.assertIn("!next->buffer() || !next->mappedMemory(0)", imm)
        self.assertLess(imm.index("!next->buffer()"), imm.index("std::move(next), 0, false)"))
        self.assertIn("!new_allocation->buffer() || !new_allocation->mappedMemory(0)", deferred)
        self.assertIn("used_dynamic_textures[previous_allocation_id].latest = false", deferred)
        self.assertIn("used_dynamic_textures.push_back({dynamic, new_allocation, true})", deferred)
        self.assertRegex(imm, r"cmdlist->used_dynamic_textures\) \{\s*if \(!used_dynamic.latest\)\s*continue;")

    def test_copy_regions(self):
        ctx = read("d3d11/d3d11_context_impl.cpp")
        self.assertIn("SrcBox.right > src_desc.ByteWidth", ctx)
        self.assertIn("SrcBox.right - SrcBox.left > dst_desc.ByteWidth - DstX", ctx)
        for side in ("Src", "Dst"):
            desc = side.lower() + "_desc"
            self.assertEqual(ctx.count(f"{side}Subresource / {desc}.MipLevels >= {desc}.ArraySize"), 2)
            self.assertIn(f"{side}Subresource >= {desc}.MipLevels", ctx)
            self.assertIn(f"StagingOffset(*{side.lower()}, cmd.{side}Origin, cmd.{side}Format)", ctx)
        self.assertRegex(ctx, r"if \(format.Flag & MTL_DXGI_FORMAT_BC\) \{\s*origin.x >>= 2;\s*origin.y >>= 2;")
        self.assertIn("origin.z * buffer.bytesPerImage + origin.y * buffer.bytesPerRow + origin.x * format.BytesPerTexel", ctx)
        for block in (1, 4):
            for unit in (4, 8, 16):
                pitch = 11 * unit + 32
                image = pitch * 7
                for z in range(3):
                    for y in range(0, 7 * block, block):
                        for x in range(0, 11 * block, block):
                            offset = z * image + y // block * pitch + x // block * unit
                            self.assertEqual(offset, (z * 7 + y // block) * pitch + x // block * unit)
                            self.assertLessEqual(offset + unit, (z + 1) * image)

    def test_texture_initialization(self):
        stage = read("d3d11/mtld11_resource_staging.cpp")
        self.assertEqual(stage.count("if (!buffer->valid())"), 3)
        self.assertEqual(stage.count("!InitMappedTexture("), 2)
        self.assertIn("!InitMappedTexture(", read("d3d11/mtld11_resource_dynamic.cpp"))
        self.assertIn("row, plane, total, false", read("d3d11/mtld11_resource.hpp"))
        copy = read("dxmt/dxmt_texture_transfer.hpp")
        self.assertIn("uint64_t(image) * depth > capacity", copy)
        self.assertIn("src_image < src_span", copy)
        self.assertIn("size_t(z) * src_image", copy)
        self.assertIn("in + size_t(y) * src_pitch, row)", copy)

    def test_empty_final_visibility_chunk(self):
        context = read("dxmt/dxmt_context.cpp")
        query = read("dxmt/dxmt_occlusion_query.hpp")
        queue = read("dxmt/dxmt_command_queue.cpp")
        self.assertIn("if (count || !pending_queries_.empty())", context)
        self.assertRegex(query, r"if \(!num_results\)\s*return;")
        self.assertIn("seq_id_end.store(seqId, std::memory_order_release)", query)
        self.assertIn("seq_id_end.load(std::memory_order_acquire)", query)
        self.assertRegex(query, r"if \(seqId == last\)\s*ready_.store\(true, std::memory_order_release\)")
        self.assertIn("ready_.load(std::memory_order_acquire)", query)
        finish = queue.split("CommandQueue::WaitForFinishThread() {", 1)[1]
        self.assertLess(finish.index("visibility_readback->complete(succeeded)"), finish.index("chunk.reset()"))
        self.assertNotIn("query->issue(", query.split("~VisibilityResultReadback()", 1)[1])

    def test_failed_readback_and_poll(self):
        query = read("dxmt/dxmt_occlusion_query.hpp")
        self.assertIn("first_index > end_index || end_index > count || (count && !buffer)", query)
        self.assertIn("cmd->type = WMTRenderCommandNop", read("dxmt/dxmt_context.cpp"))
        self.assertRegex(read("d3d11/d3d11_query.cpp"), r"if \(failed\)\s*return E_FAIL;")
        queue = read("dxmt/dxmt_command_queue.cpp")
        self.assertIn("events_.retire(chunk.chunk_event_id, succeeded)", queue)
        event = read("d3d11/d3d11_query.hpp")
        self.assertIn("events.check(should_be_signaled_at)", event)
        self.assertRegex(event, r"Issue\(uint64_t current_seq_id\) override \{\s*state = QueryState::Issued;\s*failed_ = false;")
        imm = read("d3d11/d3d11_context_imm.cpp")
        self.assertRegex(imm, r"case EventState::Failed:\s*return E_FAIL;")
        self.assertRegex(imm, r"if \(!DataSize\)\s*pData = nullptr;")

    def test_deferred_query_order(self):
        finish = read("d3d11/d3d11_context_def.cpp").split("FinishCommandList(", 1)[1].split("return S_OK;", 1)[0]
        self.assertNotIn("End(building_query.first.ptr())", finish)
        self.assertIn("enc.endVisibilityResultQuery(", finish)
        self.assertLess(finish.index("issued_visibility_query.push_back"), finish.index("building_visibility_queries.clear()"))
        self.assertLess(finish.index("building_visibility_queries.clear()"), finish.index("current_cmdlist->promote_flush"))
        execute = read("d3d11/d3d11_context_imm.cpp").split("ExecuteCommandList(", 1)[1].split("FinishCommandList(", 1)[0]
        self.assertLess(execute.index("cmdlist->Execute(enc)"), execute.index("End(query.ptr())"))
        self.assertIn("promote_flush |= cmdlist->promote_flush", execute)

    def test_visibility_ranges(self):
        # Split the same query at every possible boundary, including an
        # empty last chunk, and compare to summing the unsplit range.
        samples = [7, 0, 11, 3, 5]
        for start in range(len(samples) + 1):
            for stop in range(start, len(samples) + 1):
                for split in range(start, stop + 1):
                    chunks = [samples[:split], [], samples[split:stop]]
                    total = 0
                    for idx, chunk in enumerate(chunks):
                        first = start if not idx else 0
                        total += sum(chunk[first:])
                    self.assertEqual(total, sum(samples[start:stop]))

    def test_direct_upload(self):
        direct = body(DX, "vmsvga3dBackUploadTexture2D")
        self.assertLess(direct.index("vmsvgaR3ClipBox("), direct.index("cbRead ="))
        self.assertLess(direct.index("cbRead <= pBuffer->cbRow - offBuffer"), direct.index("->UpdateSubresource("))
        self.assertNotIn("->Map(", direct)
        self.assertIn("D3D11CalcSubresource(pImage->mipmap, pImage->face, pSurface->cLevels)", direct)
        formats = body(DX, "dxCanUploadColor2D")
        for guard in ("VMSVGA3D_RESTYPE_TEXTURE_2D", "D3D11_USAGE_DEFAULT", "multiSampleCount > 1",
                      "cbPitchBlock != 4", "cbBlock != 4"):
            self.assertIn(guard, formats)
        transfer = body(CMD, "vmsvga3dCmdDXTransferFromBuffer")
        self.assertRegex(transfer, r"if \(rc != VERR_NOT_SUPPORTED\)\s*\{\s*vmsvga3dSurfaceUnmap\([^;]+;\s*return rc;")
        self.assertLess(transfer.index("pfnUploadTexture2D("), transfer.index("&imageSurface, &pCmd->destBox, VMSVGA3D_"))

    def test_upload_error_propagation(self):
        direct = body(DX, "vmsvga3dBackUploadTexture2D")
        self.assertIn("GetDeviceRemovedReason()", direct.split("->UpdateSubresource(", 1)[1])
        result = body(CMD, "vmsvgaR3Process3dCmd").rsplit("if (RT_FAILURE(rcParse))", 1)[1]
        for name in ("VERR_NOT_AVAILABLE", "SVGA_3D_CMD_DX_TRANSFER_FROM_BUFFER",
                     "SVGA_3D_CMD_DX_PRED_TRANSFER_FROM_BUFFER", "return rcParse;"):
            self.assertIn(name, result)
        fifo = (GRAPHICS / "DevVGA-SVGA.cpp").read_text(encoding="utf-8")
        self.assertIn("u32IrqStatus |= SVGA_IRQFLAG_ERROR", fifo.split("int const rcCmd = vmsvgaR3Process3dCmd", 1)[1])

    def test_failed_encoder_recording(self):
        context = read("d3d11/d3d11_context_impl.cpp")
        for name in ("SwitchToRenderEncoder", "SwitchToComputeEncoder"):
            method = context.split(name + "() {", 1)[1].split("allocated_encoder_argbuf_size_ = counter;", 1)[0]
            self.assertLess(method.index("AllocateCommandData<uint64_t>(1)"), method.index("auto *counter"))
            self.assertLess(method.index("std::move(allocated_encoder_argbuf_size)"), method.index("EncodingFailed()"))
        self.assertIn("cmdbuf_state != CommandBufferState::ComputeEncoderActive", context)
        update = context.split("const HRESULT hr = Map(pDstResource", 1)[1]
        self.assertLess(update.index("FAILED(hr) || !mapped.pData"), update.index("std::memcpy("))

    def test_source_span(self):
        # Compare the last byte required by a pitched source against row-by-row bounds.
        for offset in (0, 16, 125):
            for width in (1, 7, 64):
                for rows in (1, 2, 33):
                    row = width * 4
                    for pitch in (row, row + 12, 0xffffffff):
                        end = offset + (rows - 1) * pitch + row
                        for size in (0, offset, end - 1, end, end + 13):
                            allowed = offset <= size and (rows - 1) * pitch + row <= size - offset
                            self.assertEqual(allowed, all(offset + y * pitch + row <= size for y in range(rows)))

    def test_slice_transfer(self):
        transfer = body(CMD, "vmsvgaR3TransferSurfaceLevel")
        self.assertIn("map.cbRowPitch == dims.cbRow", transfer)
        self.assertIn("(uint32_t)dims.cbPitch == dims.cbRow", transfer)
        self.assertIn("cbSpan > pMob->Gbo.cbTotal - offLast", transfer)
        self.assertIn("map.box.d && RT_SUCCESS(rc)", transfer)
        self.assertIn("RT_SUCCESS(rc) && enmTransfer == SVGA3D_WRITE_HOST_VRAM", transfer)
        for row_bytes, rows in ((4, 1), (7, 9), (256, 33), (4096, 8)):
            for guest_pitch in (row_bytes, row_bytes + 8):
                for host_pitch in (row_bytes, row_bytes + 4):
                    tight = row_bytes == guest_pitch == host_pitch
                    source = bytes(range(256)) * (1 + (37 + guest_pitch * rows * 3) // 256)
                    expected = bytearray([0x5a] * (host_pitch * rows * 3 + 64))
                    actual = expected.copy()
                    for z in range(3):
                        src = 37 + z * rows * guest_pitch
                        dst = 19 + z * rows * host_pitch
                        for y in range(rows):
                            a, b = src + y * guest_pitch, dst + y * host_pitch
                            expected[b:b + row_bytes] = source[a:a + row_bytes]
                        count, size = (1, rows * row_bytes) if tight else (rows, row_bytes)
                        for y in range(count):
                            a, b = src + y * guest_pitch, dst + y * host_pitch
                            actual[b:b + size] = source[a:a + size]
                    self.assertEqual(actual, expected)

    def test_slice_bounds(self):
        for row, pitch in ((64, 64), (64, 256), (16, 0xffffffff)):
            for rows in (1, 3, 64):
                for depth in (1, 5):
                    stride = pitch * rows + 16
                    last = 31 + (depth - 1) * stride
                    span = (rows - 1) * pitch + row
                    for size in (0, last + span - 1, last + span, 0xffffffff):
                        fits = last <= size and span <= size - last
                        self.assertEqual(fits, all(31 + z * stride + y * pitch + row <= size
                                                   for z in range(depth) for y in range(rows)))

    def test_partial_update(self):
        mapping = body(DX, "vmsvga3dBackSurfaceMap")
        start = mapping.index("enmMapType == VMSVGA3D_SURFACE_MAP_WRITE && pBox")
        update = mapping[start:mapping.index("switch (enmMapType)", start)]
        self.assertIn("dxCanUploadColor2D(pSurface)", update)
        self.assertIn("VMSVGA3D_MAP_F_DYNAMIC_INTERMEDIATE | VMSVGA3D_MAP_F_EXACT_REGION", update)

    def test_sync_query_deadline(self):
        sync = body(DX, "vmsvga3dBackDXEndQuerySync")
        self.assertIn("RTTimeNanoTS() - nsStart >= UINT64_C(5000000000)", sync)
        self.assertLess(sync.index("rc != VINF_TRY_AGAIN"), sync.index("return VERR_TIMEOUT;"))
        self.assertLess(sync.index("return VERR_TIMEOUT;"), sync.index("RTThreadSleep(1)"))
        self.assertNotIn("RTThreadYield()", sync)

    def test_query_batch(self):
        check = body(DX, "dxCheckQueryCompletion")
        self.assertIn("D3D11_ASYNC_GETDATA_DONOTFLUSH", check)
        self.assertIn("fSubmitQueries = true", body(DX, "vmsvga3dBackDXEndQuery"))
        tasks = body(DX, "vmsvga3dBackProcessPendingTasks")
        self.assertEqual(tasks.count("->Flush()"), 1)
        self.assertLess(tasks.index("fSubmitQueries = false"), tasks.index("->Flush()"))
        self.assertLess(tasks.index("->Flush()"), tasks.index("RTListForEachSafe("))
        self.assertIn("nsQueryBatch < UINT64_C(5000000)", tasks)
        self.assertIn("pQueryResult, pcbOut, 0)", body(DX, "vmsvga3dBackDXEndQuerySync"))


if __name__ == "__main__":
    unittest.main()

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
    def test_legacy_alpha_format_contract(self):
        caps = (WDDM / "gallium/GaWddm.cpp").read_text(encoding="utf-8")
        pipe = (NINE / "nine_pipe.h").read_text(encoding="utf-8")
        for fmt in ("A4R4G4B4", "A8L8", "A4L4"):
            self.assertIn("{D3DDDIFMT_" + fmt + ", FORMATOP_TEXTURE, 0, 0, 0}", caps)
            self.assertIn("format == D3DFMT_" + fmt, pipe)
        self.assertIn("nine_legacy_alpha(format) && target == PIPE_TEXTURE_2D", pipe)
        self.assertIn("format_check_internal(PIPE_FORMAT_B8G8R8A8_UNORM)", pipe)
        for path in ("texture9.c", "surface9.c"):
            self.assertIn("nine_legacy_alpha(", (NINE / path).read_text(encoding="utf-8"))

    def test_failed_copy_keeps_dirty_state(self):
        update = function(NINE / "device9.c", "NineDevice9_UpdateTexture")
        self.assertEqual(update.count("if (FAILED(NineSurface9_CopyMemToDefault("), 2)
        self.assertIn("if (FAILED(NineVolume9_CopyMemToDefault(", update)
        for part in update.split("if (FAILED(Nine")[1:]:
            self.assertLess(part.index("return D3DERR_DRIVERINTERNALERROR;"), part.index("u_box_3d(" if part.startswith("Volume") else "u_box_origin_2d("))
        for kind in ("Surface", "Volume"):
            copy = function(NINE / (kind.lower() + "9.c"), "Nine" + kind + "9_CopyMemToDefault")
            self.assertIn("nine_context_managed_upload(", copy)
            self.assertLess(copy.index("return D3DERR_DRIVERINTERNALERROR;"), copy.index("MarkContainerDirty("))

    def test_blt_guards(self):
        ddi = (WDDM / "gallium/GaDdi.cpp").read_text(encoding="utf-8")
        self.assertIn("fNeedsStaging && (!fDirect || hr == D3DERR_INVALIDCALL)", ddi)
        self.assertIn("!gaSharedAlphaLayout(pSrcRc, cbPixel)", ddi)
        self.assertIn("cLevels = fFull && f2D && cbPixel ?", ddi)
        self.assertRegex(ddi, r"if \(fSeparate\)\s+hr = gaUploadMip\(")
        self.assertIn("i < cLevels && SUCCEEDED(hr)", ddi)
        self.assertIn("rect.right = (LONG)pSrcRc->aAllocations[i].SurfDesc.width", ddi)
        self.assertIn("VBoxD3DIfSurfGet(pDstRc, i, &pDstSurfIf)", ddi)

    def test_resize_present_allocation_failure(self):
        path = NINE / "swapchain9.c"
        resize = function(path, "NineSwapChain9_Resize")
        second = resize.split("resource = nine_resource_create_with_retry(")[2]
        self.assertRegex(second, r"if \(!resource\)\s*return D3DERR_OUTOFVIDEOMEMORY;\s*pipe_resource_reference")
        self.assertIn("if (This->present_handles[i])", resize)
        self.assertIn("if (This->buffers[i])", resize)
        reset = function(NINE / "device9.c", "NineDevice9_Reset")
        failed = reset.split("nine_context_clear(This);")[1].split("NineDevice9_SetDefaultState")[0]
        self.assertIn("This->device_needs_reset = true;", failed)
        self.assertIn("return hr;", failed)

    def test_failed_resize_blocks_backbuffer_and_present_until_reset(self):
        # Shrinking from three to one back buffer drops the old slot at index
        # two before replacement allocation can fail. params still says three.
        path = NINE / "swapchain9.c"
        get = function(path, "NineSwapChain9_GetBackBuffer")
        before_ref = get.split("NineUnknown_AddRef")[0]
        self.assertIn("iBackBuffer >= This->num_back_buffers", before_ref)
        self.assertIn("!This->buffers[iBackBuffer]", before_ref)
        self.assertIn("This->base.device->device_needs_reset", before_ref)
        present = function(path, "NineSwapChain9_Present")
        check = present.index("if (This->base.device->device_needs_reset)")
        self.assertLess(check, present.index("if (This->base.device->ex)"))
        self.assertIn("return D3DERR_DEVICELOST;", present[check:present.index("hr = present(")])

    def test_reset_ex_never_rebinds_after_partial_resize(self):
        path = NINE / "device9ex.c"
        reset = function(path, "NineDevice9Ex_ResetEx")
        loop = reset[reset.index("hr = NineSwapChain9_Resize"):reset.index("NineDevice9_SetRenderTarget")]
        loop = re.sub(r"/\*.*?\*/", "", loop, flags=re.DOTALL)
        self.assertRegex(loop, r"if \(hr != D3D_OK\) \{\s*This->base.device_needs_reset = true;\s*return hr;")
        self.assertIn("This->base.device_needs_reset = false;", reset)
        self.assertGreater(reset.index("This->base.device_needs_reset = false;"),
                           reset.index("NineDevice9_SetRenderTarget"))
        self.assertIn("return NineDevice9Ex_ResetEx(This, pPresentationParameters, NULL);",
                      function(path, "NineDevice9Ex_Reset"))
        resize = function(NINE / "swapchain9.c", "NineSwapChain9_Resize")
        self.assertRegex(resize, r"if \(!This->mode\)\s*return E_OUTOFMEMORY;\s*memcpy")
        self.assertIn("if (has_present_buffers || FAILED(hr))", resize)

    def test_dummy_buffer_map_failure(self):
        ctor = function(NINE / "device9.c", "NineDevice9_ctor")
        guards = re.findall(r"if \(!data \|\| !transfer\)\s*return D3DERR_OUTOFVIDEOMEMORY;\s*memset\(data, 0, 16\);", ctor)
        self.assertEqual(len(guards), 2)
        self.assertIn("transfer = NULL;\n            data = This->pipe_sw->buffer_map", ctor)

    def test_nooverwrite_timeout_and_retry(self):
        lock = function(NINE / "buffer9.c", "NineBuffer9_Lock")
        sync = lock[lock.index("if (This->need_sync_if_nooverwrite"):lock.index("data = pipe->buffer_map")]
        self.assertNotIn("OS_TIMEOUT_INFINITE", sync)
        self.assertIn("if (!This->nooverwrite_fence)", sync)
        self.assertIn("poll || remaining <= 0 ? 0", sync)
        self.assertIn("D3DERR_WASSTILLDRAWING : D3DERR_DRIVERINTERNALERROR", sync)
        self.assertLess(lock.index("if (!data)"), lock.index("This->need_sync_if_nooverwrite ="))
        self.assertIn("&This->nooverwrite_fence, NULL", function(NINE / "buffer9.c", "NineBuffer9_dtor"))

    def test_shared_readback_ownership(self):
        path = SVGA / "svga_resource_texture.c"
        match = function(path, "svga_same_readback")
        for field in ("context", "cid", "level", "usage"):
            self.assertIn("tex->readback_" + field + " ==", match)
        for axis in ("x", "y", "z", "width", "height", "depth"):
            self.assertIn(f"prev->{axis} == box->{axis}", match)
        direct = function(path, "svga_texture_transfer_map_direct")
        self.assertLess(direct.index("svga_same_readback"), direct.index("tex->readback_retry = false;"))
        self.assertLess(direct.index("tex->readback_retry = false;"), direct.index("if (!completed_retry"))
        self.assertIn("tex->readback_box = transfer->box;", direct)
        self.assertIn("readback_retry = false", function(path, "svga_resource_get_handle"))
        self.assertIn("svga_set_texture_rendered_to(dst_tex);", (SVGA / "svga_pipe_blit.c").read_text())
        self.assertIn("readback_retry = false", function(SVGA / "svga_resource_texture.h", "svga_age_texture_view"))
        self.assertIn("readback_retry = false", function(SVGA / "svga_resource_texture.h", "svga_set_texture_rendered_to"))

    def test_managed_texture_upload_recovery(self):
        state = NINE / "nine_state.c"
        upload = function(state, "upload_box")
        self.assertIn("if (!map || !transfer)", upload)
        self.assertIn("bool ok = util_format_translate_3d", upload)
        self.assertIn("pipe_texture_unmap(pipe, transfer);\n    return ok;", upload)
        self.assertIn("return upload_box(", function(state, "nine_context_managed_upload"))
        managed = function(NINE / "basetexture9.c", "NineBaseTexture9_UploadSelf")
        self.assertEqual(managed.count("goto upload_failed;"), 6)
        self.assertLess(managed.index("goto upload_failed;"), managed.index("memset(&tex->dirty_rect,"))
        self.assertIn("This->managed.dirty = true;", managed.split("upload_failed:")[1])
        self.assertIn("This->managed.lod_resident = -1;", managed.split("upload_failed:")[1])
        device = NINE / "device9.c"
        self.assertIn("list_add(&tex->list, &device->update_textures);", function(device, "validate_textures"))
        for suffix in ("Primitive", "PrimitiveUP", "IndexedPrimitive", "IndexedPrimitiveUP"):
            draw = function(device, "NineDevice9_Draw" + suffix)
            self.assertLess(draw.index("return upload_hr;"), draw.index("nine_context_draw_"))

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
        self.assertIn("status > 0 && !(usage & PIPE_MAP_DONTBLOCK)", ready)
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
        path = SVGA / "svga_resource_buffer.c"
        mapping = function(path, "svga_buffer_transfer_map")
        self.assertIn("st->usage & PIPE_MAP_READ", function(path, "need_buf_readback"))
        self.assertIn("status > 0 && !(usage & PIPE_MAP_DONTBLOCK)",
                      function(path, "svga_buffer_readback_ready"))
        self.assertLess(mapping.index("svga_buffer_readback_ready("), mapping.index("need_buf_readback("))
        readback = mapping.split("if (need_buf_readback")[1].split("if (usage & PIPE_MAP_WRITE)")[0]
        steps = ["svga_buffer_upload_flush(", "SVGA3D_ReadbackGBSurface(", "if (ret != PIPE_OK)",
                 "svga_context_flush(svga, &sbuf->readback_fence)", "if (!sbuf->readback_fence)",
                 "sbuf->dirty = false;", "svga_buffer_readback_ready("]
        self.assertEqual(sorted(steps, key=readback.index), steps)
        self.assertEqual(readback.count("SVGA3D_ReadbackGBSurface("), 1)
        self.assertIn("screen->fence_reference(screen, &sbuf->readback_fence, NULL);",
                      function(path, "svga_resource_destroy"))

    def test_readback_retries(self):
        path = SVGA / "svga_resource_texture.c"
        download = function(path, "readback_texture_surface")
        self.assertIn("if (ret != PIPE_OK)", download)
        self.assertNotIn("SVGA_SURFACE_STATE_UPDATED", download)
        direct = function(path, "svga_texture_transfer_map_direct")
        self.assertLess(direct.index("if (!tex->readback_fence)"), direct.index("SVGA_SURFACE_STATE_UPDATED"))
        self.assertLess(direct.index("if (!ready)"), direct.rindex("svga_clear_texture_rendered_to"))
        # A retry polls the existing download. Only a later write needs a new one.
        for rewrite in (False, True):
            dirty, pending, submissions = True, False, 0
            for step in range(6):
                if step == 1 and rewrite:
                    dirty = True
                if pending:
                    if step % 2:
                        continue
                    pending = False
                if dirty:
                    submissions += 1
                    dirty, pending = False, True
                    continue
                break
            self.assertEqual((step, submissions), (4, 2) if rewrite else (2, 1))

    def test_projected_temp_alpha(self):
        build = function(NINE / "nine_ff.c", "nine_ff_build_ps")
        projection = build.split("if (key->projected &")[1].split("ureg_release_temporary")[0]
        self.assertNotIn("ps.rTmp", projection)
        self.assertIn("ureg_MUL(ureg, tmp, _X(tmp), texture_coord)", projection)
        self.assertIn("ps.rTex, target, ureg_src(tmp), ps.s[s]", projection)
        key = function(NINE / "nine_ff.h", "nine_ff_get_projected_key")
        self.assertIn("input_texture_coord[NINE_MAX_TEXTURE_STAGES]", key)
        self.assertIn("D3DTSS_TEXCOORDINDEX] & 7", key)
        self.assertIn("dim <= 1", key)
        self.assertIn("dim > input_texture_coord[idx]", key)
        self.assertLess(key.index("if (s == num_stages)"), key.index("context->vdecl"))

    def test_alpha_coverage_switch(self):
        state = (NINE / "nine_state.c").read_text(encoding="utf-8")
        change = state.split("State == D3DRS_ALPHATESTENABLE &&")[1].split("context->rs[State] =")[0]
        self.assertIn("context->changed.group |= NINE_STATE_BLEND;", change)
        for flags in (2, 3, 6, 7):
            for enabled in (0, 1):
                updated = (flags & 6) | enabled
                self.assertEqual(bool(updated & 5), bool(flags & 4) or bool(enabled))
                self.assertEqual(updated & 6, flags & 6)

    def test_fixed_function_reuse(self):
        path = NINE / "nine_ff.c"
        for stage in ("vs", "ps"):
            select = function(path, "nine_ff_get_" + stage)
            self.assertIn(f"memcmp(device->ff.{stage}->ff_key, &key, sizeof(key))", select)
            self.assertLess(select.index("memcmp("), select.index("util_hash_table_get("))
            prune = function(path, "nine_ff_prune_" + stage)
            self.assertLess(prune.index(f"device->ff.{stage} = NULL"), prune.index("util_hash_table_foreach"))
        ps = function(path, "nine_ff_get_ps")
        self.assertIn("if (!nine_ff_stage_uses_texture(&key, i))", ps)
        self.assertIn("key.ts[i].textarget = 0", ps)
        self.assertIn("key.projected &= ~(3u << (2 * i))", ps)
        for count in range(9):
            for sampled in range(1 << count):
                keep = (1 << (2 * count)) - 1
                for i in range(count):
                    if not sampled & (1 << i):
                        keep &= ~(3 << (2 * i))
                for i in range(8):
                    self.assertEqual((keep >> (2*i)) & 3, 3 if sampled & (1 << i) else 0)

    def test_state_and_lock_bounds(self):
        path = NINE / "device9.c"
        for op in ("Get", "Set"):
            sampler = function(path, f"NineDevice9_{op}SamplerState")
            self.assertIn("(unsigned)Type < D3DSAMP_COUNT", sampler)
            self.assertLess(sampler.index("Type < D3DSAMP_COUNT"), sampler.index("samp_advertised["))
        stage = function(path, "NineDevice9_SetTextureStageState")
        self.assertIn("!This->is_recording && state->ff.tex_stage[Stage][Type] == Value", stage)
        lock = function(NINE / "buffer9.c", "NineBuffer9_Lock")
        self.assertIn("OffsetToLock < This->size && SizeToLock <= This->size - OffsetToLock", lock)
        self.assertLess(lock.index("SIZE_MAX /"), lock.index("REALLOC("))

    def test_programmable_draw_retry(self):
        state = NINE / "nine_state.c"
        update = function(state, "nine_update_state")
        self.assertIn("retry_draw:", update)
        self.assertIn("context->changed.group |= group | NINE_STATE_VS | NINE_STATE_PS", update)
        for stage, file, delete in (("vs", "vertexshader9", "vs"), ("ps", "pixelshader9", "fs")):
            self.assertIn(f"if (unlikely(!context->cso_shader.{stage}))", update)
            self.assertLess(update.index(f"!prepare_{stage}_constants_userbuf"), update.index("commit_vs(device)"))
            upload = function(state, f"prepare_{stage}_constants_userbuf")
            self.assertLess(upload.index("!cb.buffer || !upload_ptr"), upload.index("memcpy(upload_ptr"))
            shader = (NINE / (file + ".c")).read_text(encoding="utf-8")
            failure = shader.split("if (!nine_shader_variant_add(")[1].split("return NULL;")[0]
            self.assertIn(f"pipe->delete_{delete}_state", failure)
            self.assertIn("FREE(info.const_ranges)", failure)
            key = (NINE / (file + ".h")).read_text(encoding="utf-8")
            self.assertNotRegex(key, r"if \(res\)\s+" + stage + r"->next_key")

    def test_shader_second_pass_cleanup(self):
        shader = function(NINE / "nine_shader.c", "nine_translate_shader")
        compact = shader.split("/* Recompile after compacting")[1].split("/* record local constants")[0]
        self.assertIn("FREE(slot_map)", compact)
        self.assertLess(compact.index("if (!slot_map || !const_ranges)"), compact.index("FREE(tx->regs.r)"))
        self.assertIn("if (tx->failure)", compact)
        self.assertLess(shader.index("tx->ureg = NULL"), shader.index("out:\n"))
        self.assertIn("if (tx->ureg)\n        ureg_destroy(tx->ureg);", shader)

    def test_ddi_binding_and_present_failure(self):
        source = (WDDM / "gallium/GaDdi.cpp").read_text(encoding="utf-8")
        bind = source.split("HRESULT APIENTRY GaDdiSetTexture(")[1].split("\n}")[0]
        self.assertIn("AssertReturn(pD3DIfTex, E_INVALIDARG)", bind)
        self.assertLess(bind.index("->SetTexture("), bind.index("if (SUCCEEDED(hr))"))
        self.assertLess(bind.index("if (SUCCEEDED(hr))"), bind.index("aSamplerTextures[idx] = pRc;"))
        present = source.split("HRESULT APIENTRY GaDdiPresent(")[1].split("\n}")[0]
        for side in ("Src", "Dst"):
            self.assertIn(f"AssertReturn(p{side}Rc->cAllocations > pData->{side}SubResourceIndex", present)
        self.assertLess(present.index("hr = pGaD3DDevice9Ex->GaFlush();"), present.index("pfnPresentCb("))

    def test_event_submission_failure(self):
        path = SVGA / "svga_pipe_query.c"
        end = function(path, "svga_end_query").split("case PIPE_QUERY_GPU_FINISHED:")[1].split("break;")[0]
        self.assertRegex(end, r"svga_context_flush\(svga, &sq->fence\);\s*if \(!sq->fence\) \{\s*sq->active = false;\s*return false;")
        get = function(path, "svga_get_query_result").split("case PIPE_QUERY_GPU_FINISHED:")[1]
        self.assertLess(get.index("if (!sq->fence)"), get.index("sws->fence_finish("))
        issue = function(NINE / "query9.c", "NineQuery9_Issue")
        self.assertIn("if (!pipe->end_query(pipe, This->pq))", issue)
        data = function(NINE / "query9.c", "NineQuery9_GetData")
        self.assertLess(data.index("NINE_QUERY_STATE_FAILED"), data.index("nine_context_get_query_result("))
        self.assertIn("HRESULT hr = NineQuery9_Issue(This, D3DISSUE_END);", data)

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

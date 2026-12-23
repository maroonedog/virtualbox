#include "DXBCParser/d3d12tokenizedprogramformat.hpp"
#include "Metal.hpp"
#include "airconv_public.h"
#include "com/com_object.hpp"
#include "d3d11_device.hpp"
#include "d3d11_pipeline.hpp"
#include "d3d11_shader.hpp"
#include "log/log.hpp"

namespace dxmt {

class TessellationMeshTask final : public ComObject<IMTLCompiledGraphicsPipeline> {
public:
  TessellationMeshTask(MTLD3D11Device *device, Com<CompiledShader> vertex, Com<CompiledShader> hull)
      : device_(device), vertex_(std::move(vertex)), hull_(std::move(hull)) {}

  HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void **out) override {
    if (!out)
      return E_POINTER;
    *out = nullptr;
    if (riid == __uuidof(IUnknown) || riid == __uuidof(IMTLThreadpoolWork) ||
        riid == __uuidof(IMTLCompiledGraphicsPipeline)) {
      *out = ref(this);
      return S_OK;
    }
    return E_NOINTERFACE;
  }

  void SubmitWork() override { device_->SubmitThreadgroupWork(this); }
  bool IsReady() override { return ready_.load(std::memory_order_acquire); }
  bool GetIsDone() override { return IsReady(); }
  bool CompilationFailed() const override {
    return ready_.load(std::memory_order_acquire) && !state_mesh_;
  }
  void SetIsDone(bool state) override {
    ready_.store(state, std::memory_order_release);
    ready_.notify_all();
  }

  void GetPipeline(MTL_COMPILED_GRAPHICS_PIPELINE *result) override {
    ready_.wait(false, std::memory_order_acquire);
    *result = {state_mesh_};
  }

  IMTLThreadpoolWork *RunThreadpoolWork() override {
    MTL_COMPILED_SHADER vs, hs;
    if (!vertex_->GetShader(&vs))
      return vertex_.ptr();
    if (!hull_->GetShader(&hs))
      return hull_.ptr();
    if (!vs.Function || !hs.Function) {
      ERR("Cannot create a tessellation mesh pipeline with a failed shader");
      return this;
    }
    WMT::Reference<WMT::Error> err;
    WMTMeshRenderPipelineInfo info_mesh;
    WMT::InitializeMeshRenderPipelineInfo(info_mesh);

    info_mesh.object_function = vs.Function;
    info_mesh.mesh_function = hs.Function;
    info_mesh.rasterization_enabled = false;
    info_mesh.payload_memory_length = 16256;

    info_mesh.immutable_object_buffers = (1 << 16) | (1 << 21) | (1 << 29) | (1 << 30);
    info_mesh.immutable_mesh_buffers = (1 << 29) | (1 << 30);

    state_mesh_ = device_->NewMeshState(info_mesh, err);

    if (state_mesh_ == nullptr) {
      ERR("Failed to create tessellation mesh PSO: ", err.description().getUTF8String());
      return this;
    }

    return this;
  }

private:
  MTLD3D11Device *device_;
  Com<CompiledShader> vertex_, hull_;
  WMT::Reference<WMT::RenderPipelineState> state_mesh_;
  std::atomic_bool ready_{false};
};

class MTLCompiledTessellationPipeline
    : public ComObject<IMTLCompiledTessellationPipeline> {
public:
  MTLCompiledTessellationPipeline(MTLD3D11Device *pDevice,
                                  const MTL_GRAPHICS_PIPELINE_DESC *pDesc, TessellationMeshCache &meshes)
      : ComObject<IMTLCompiledTessellationPipeline>(),
        num_rtvs(pDesc->NumColorAttachments),
        depth_stencil_format(pDesc->DepthStencilFormat),
        topology_class(pDesc->TopologyClass), device_(pDevice),
        pBlendState(pDesc->BlendState),
        RasterizationEnabled(pDesc->RasterizationEnabled),
        SampleCount(pDesc->SampleCount) {
    uint32_t unorm_output_reg_mask = 0;
    for (unsigned i = 0; i < num_rtvs; i++) {
      rtv_formats[i] = pDesc->ColorAttachmentFormats[i];
      unorm_output_reg_mask |= (uint32_t(IsUnorm8RenderTargetFormat(pDesc->ColorAttachmentFormats[i])) << i);
    }
    // The vertex variant already identifies VS, HS, layout and index format.
    // The hull variant depends only on the same VS/HS pair. Neither mesh
    // function uses the domain/pixel shaders or any raster attachment state.
    TessellationMeshKey key{pDesc->VertexShader, pDesc->HullShader, pDesc->InputLayout, pDesc->IndexBufferFormat};
    auto [it, inserted] = meshes.try_emplace(key);
    if (inserted || it->second->CompilationFailed()) {
      try {
        auto vertex = pDesc->VertexShader->get_shader(ShaderVariantTessellationVertex{
            (uint64_t)pDesc->InputLayout, pDesc->HullShader, pDesc->IndexBufferFormat});
        auto hull = pDesc->HullShader->get_shader(ShaderVariantTessellationHull{pDesc->VertexShader});
        it->second = new TessellationMeshTask(pDevice, std::move(vertex), std::move(hull));
        it->second->SubmitWork();
      } catch (...) {
        meshes.erase(it);
        throw;
      }
    }
    mesh_ = it->second;
    DomainShader =
        pDesc->DomainShader->get_shader(ShaderVariantTessellationDomain{
            pDesc->HullShader, pDesc->GSPassthrough, !pDesc->RasterizationEnabled});
    if (pDesc->PixelShader) {
      PixelShader = pDesc->PixelShader->get_shader(ShaderVariantPixel{
          pDesc->SampleMask, pDesc->BlendState->IsDualSourceBlending(),
          depth_stencil_format == WMTPixelFormatInvalid,
          unorm_output_reg_mask});
    }
    hull_reflection = pDesc->HullShader->reflection();
  }

  void SubmitWork() { device_->SubmitThreadgroupWork(this); }

  HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void **ppvObject) {
    if (ppvObject == nullptr)
      return E_POINTER;

    *ppvObject = nullptr;

    if (riid == __uuidof(IUnknown) || riid == __uuidof(IMTLThreadpoolWork) ||
        riid == __uuidof(IMTLCompiledTessellationPipeline)) {
      *ppvObject = ref(this);
      return S_OK;
    }

    return E_NOINTERFACE;
  }

  bool IsReady() final { return ready_.load(std::memory_order_relaxed); }

  void GetPipeline(MTL_COMPILED_TESSELLATION_PIPELINE *pPipeline) final {
    ready_.wait(false, std::memory_order_acquire);
    MTL_COMPILED_GRAPHICS_PIPELINE mesh{};
    if (state_rasterization_ && mesh_->IsReady())
      mesh_->GetPipeline(&mesh);
    *pPipeline = {mesh.PipelineState, state_rasterization_};
  }

  IMTLThreadpoolWork *RunThreadpoolWork() {
    // On resumption after a mesh dependency, the raster PSO is already built.
    if (state_rasterization_)
      return this;
    WMT::Reference<WMT::Error> err;
    MTL_COMPILED_SHADER ds, ps;
    if (!DomainShader->GetShader(&ds)) {
      return DomainShader.ptr();
    }
    if (PixelShader && !PixelShader->GetShader(&ps)) {
      return PixelShader.ptr();
    }
    if (!ds.Function || (PixelShader && !ps.Function)) {
      ERR("Cannot create a render pipeline with a failed shader");
      return this;
    }

    WMTRenderPipelineInfo info;
    WMT::InitializeRenderPipelineInfo(info);

    info.vertex_function = ds.Function;
    if (PixelShader) {
      info.fragment_function = ps.Function;
    }
    info.rasterization_enabled = RasterizationEnabled;

    uint32_t max_tess_factor = hull_reflection.Tessellator.MaxFactor;
    max_tess_factor = std::max(1u, std::min(64u, max_tess_factor));
    switch ((microsoft::D3D11_SB_TESSELLATOR_PARTITIONING)
                hull_reflection.Tessellator.Partition) {
    case microsoft::D3D11_SB_TESSELLATOR_PARTITIONING_INTEGER:
      info.tessellation_partition_mode = WMTTessellationPartitionModeInteger;
      break;
    case microsoft::D3D11_SB_TESSELLATOR_PARTITIONING_POW2:
      info.tessellation_partition_mode = WMTTessellationPartitionModePow2;
      max_tess_factor = max_tess_factor & ((1u << (31 - __builtin_clz(max_tess_factor)))); // force pow2
      break;
    case microsoft::D3D11_SB_TESSELLATOR_PARTITIONING_FRACTIONAL_ODD:
      info.tessellation_partition_mode = WMTTessellationPartitionModeFractionalOdd;
      max_tess_factor = max_tess_factor & (~1u); // force even number
      break;
    case microsoft::D3D11_SB_TESSELLATOR_PARTITIONING_FRACTIONAL_EVEN:
      info.tessellation_partition_mode = WMTTessellationPartitionModeFractionalEven;
      max_tess_factor = max_tess_factor & (~1u); // force even number
      break;
    case microsoft::D3D11_SB_TESSELLATOR_PARTITIONING_UNDEFINED:
      break;
    }
    info.max_tessellation_factor = max_tess_factor;
    switch (hull_reflection.Tessellator.OutputPrimitive) {
    default:
      D3D11_ASSERT(0 && "unexpected tessellator output primitive");
      break;
    // TODO: figure out why it's inverted
    case MTL_TESSELLATOR_OUTPUT_TRIANGLE_CW:
      info.tessellation_output_winding_order = WMTWindingCounterClockwise;
      break;
    case MTL_TESSELLATOR_TRIANGLE_CCW:
    info.tessellation_output_winding_order = WMTWindingClockwise;
      break;
    }
    info.tessellation_factor_step = WMTTessellationFactorStepFunctionPerPatch;

    for (unsigned i = 0; i < num_rtvs; i++) {
      if (rtv_formats[i] == WMTPixelFormatInvalid)
        continue;
      info.colors[i].pixel_format = rtv_formats[i];
    }

    if (depth_stencil_format != WMTPixelFormatInvalid) {
      info.depth_pixel_format = depth_stencil_format;
    }
    // FIXME: don't hardcoding!
    if (depth_stencil_format == WMTPixelFormatDepth32Float_Stencil8 ||
        depth_stencil_format == WMTPixelFormatDepth24Unorm_Stencil8 ||
        depth_stencil_format == WMTPixelFormatStencil8) {
      info.stencil_pixel_format = depth_stencil_format;
    }

    if (pBlendState) {
      pBlendState->SetupMetalPipelineDescriptor((WMTRenderPipelineBlendInfo *)&info, num_rtvs);
    }

    info.input_primitive_topology = topology_class;
    info.raster_sample_count = SampleCount;
    info.immutable_vertex_buffers = (1 << 20) |  (1 << 21) |  (1 << 22) | (1 << 23) |  (1 << 29) |  (1 << 30);
    info.immutable_fragment_buffers = (1 << 29) | (1 << 30);

    state_rasterization_ = device_->NewRenderState(info, err);
    if (state_rasterization_ == nullptr) {
      ERR("Failed to create tessellation raster PSO: ", err.description().getUTF8String());
      return this;
    }
    // Register a dependency rather than blocking a compilation worker.
    if (!mesh_->IsReady())
      return mesh_.ptr();

    return this;
  }

  bool GetIsDone() { return ready_; }
  bool CompilationFailed() const override {
    return ready_.load(std::memory_order_acquire) && (!state_rasterization_ || !mesh_->IsReady() || mesh_->CompilationFailed());
  }

  void SetIsDone(bool state) {
    ready_.store(state);
    ready_.notify_all();
  }

private:
  UINT num_rtvs;
  WMTPixelFormat rtv_formats[8];
  WMTPixelFormat depth_stencil_format;
  WMTPrimitiveTopologyClass topology_class;
  MTLD3D11Device *device_;
  std::atomic_bool ready_{false};
  IMTLD3D11BlendState *pBlendState;
  Com<IMTLCompiledGraphicsPipeline> mesh_;
  WMT::Reference<WMT::RenderPipelineState> state_rasterization_;
  bool RasterizationEnabled;
  UINT SampleCount;

  MTL_SHADER_REFLECTION hull_reflection;

  Com<CompiledShader> PixelShader;
  Com<CompiledShader> DomainShader;
};

Com<IMTLCompiledTessellationPipeline>
CreateTessellationPipeline(MTLD3D11Device *pDevice, MTL_GRAPHICS_PIPELINE_DESC *pDesc,
                           TessellationMeshCache &meshes) {
  Com<IMTLCompiledTessellationPipeline> pipeline =
      new MTLCompiledTessellationPipeline(pDevice, pDesc, meshes);
  pipeline->SubmitWork();
  return pipeline;
}

} // namespace dxmt
#include "d3d11_shader.hpp"
#include "d3d11_metallib_cache.hpp"
#include "Metal.hpp"
#include "airconv_public.h"
#include "d3d11_input_layout.hpp"

namespace dxmt {

template <typename Variant>
class GeneralShaderCompileTask : public CompiledShader {
  using Proc = sm50_bitcode_t (*)(ManagedShader, const Variant &, const char *);

public:
  GeneralShaderCompileTask(MTLD3D11Device *pDevice, ManagedShader shader,
                           const Variant &variant, Proc compile)
      : proc(compile), variant_(variant), device_(pDevice), shader_(shader) {}

  ~GeneralShaderCompileTask() {}

  ULONG STDMETHODCALLTYPE AddRef() {
    uint32_t refCount = m_refCount++;
    return refCount + 1;
  }

  ULONG STDMETHODCALLTYPE Release() {
    uint32_t refCount = --m_refCount;
    if (!refCount)
      delete this;
    return refCount;
  }

  HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void **ppvObject) {
    if (ppvObject == nullptr)
      return E_POINTER;

    *ppvObject = nullptr;

    if (riid == __uuidof(IUnknown) || riid == __uuidof(IMTLThreadpoolWork)) {
      *ppvObject = ref(this);
      return S_OK;
    }

    return E_NOINTERFACE;
  }

  bool GetShader(MTL_COMPILED_SHADER *pShaderData) final {
    bool ret = false;
    if ((ret = ready_.load(std::memory_order_acquire))) {
      *pShaderData = {function_};
    }
    return ret;
  }

  IMTLThreadpoolWork *RunThreadpoolWork() {
    auto pool = WMT::MakeAutoreleasePool();
    auto device = device_->GetMTLDevice();
    std::string func_name = "shader_main_" + shader_->hash().toString().substr(0, 8);
#if defined(__APPLE__) && defined(DXMT_NATIVE)
    auto cache = shader_->library_cache;
    MetallibCache::Digest key;
    const bool cacheable = cache && cache->makeKey(device, shader_, variant_, key);
    if (cacheable) {
      auto bytes = cache->load(key);
      if (!bytes.empty()) {
        WMT::Reference<WMT::Error> load_error;
        auto cached = device.newLibrary(bytes.data(), bytes.size(), load_error);
        if (!load_error && cached) {
          function_ = cached.newFunction(func_name.c_str());
          if (function_) {
            TRACE("DXMT metallib cache hit");
            return this;
          }
        }
        TRACE("DXMT cached metallib rejected by Metal");
        // A valid file can still be rejected by Metal. Recompile once and
        // replace it only after both library and function creation succeed.
      }
      TRACE("DXMT metallib cache miss");
    }
#endif
    sm50_bitcode_t compile_result = proc(shader_, variant_, func_name.c_str());

    if (!compile_result)
      return this;

    struct {uint64_t Data; uint64_t Size;} bitcode;
    SM50GetCompiledBitcode(compile_result, (MTL_SHADER_BITCODE*)&bitcode);
    WMT::Reference<WMT::Error> err;
    try {
      auto library = device.newLibraryFromNativeBuffer(bitcode.Data, bitcode.Size, err);
      if (!err && library)
        function_ = library.newFunction(func_name.c_str());
#if defined(__APPLE__) && defined(DXMT_NATIVE)
      if (cacheable && function_ && cache->enqueue(key, compile_result, bitcode.Size))
        return this; // The writer owns compile_result.
#endif
    } catch (...) {
      SM50DestroyBitcode(compile_result);
      throw;
    }
    SM50DestroyBitcode(compile_result);

    if (err) {
      ERR("Failed to create MTLLibrary: ", err.description().getUTF8String());
      shader_->dump();
      return this;
    }

    if (function_ == nullptr) {
      ERR("Failed to create MTLFunction: ", func_name);
      shader_->dump();
    }

    return this;
  }

  bool GetIsDone() { return ready_; }
  bool CompilationFailed() const override {
    return ready_.load(std::memory_order_acquire) && !function_;
  }

  void SetIsDone(bool state) { ready_.store(state); }

private:
  Proc proc;
  Variant variant_;
  MTLD3D11Device *device_;
  ManagedShader shader_;
  std::atomic_bool ready_;
  WMT::Reference<WMT::Function> function_;
  std::atomic<uint32_t> m_refCount = {0ul};
};

template <>
std::unique_ptr<CompiledShader>
CreateVariantShader(MTLD3D11Device *pDevice, ManagedShader shader,
                    ShaderVariantVertex variant) {

  auto proc = [](ManagedShader shader, const ShaderVariantVertex &variant,
                 const char *func_name) -> sm50_bitcode_t {
    SM50_SHADER_IA_INPUT_LAYOUT_DATA data_ia_layout{};
    SM50_SHADER_GS_PASS_THROUGH_DATA data_gs_passthrough;
    data_gs_passthrough.type = SM50_SHADER_GS_PASS_THROUGH;
    data_gs_passthrough.DataEncoded = variant.gs_passthrough;
    data_gs_passthrough.RasterizationDisabled = variant.rasterization_disabled;
    data_gs_passthrough.next = nullptr;
    if (variant.input_layout_handle) {
      data_gs_passthrough.next = &data_ia_layout;
      data_ia_layout.type = SM50_SHADER_IA_INPUT_LAYOUT;
      data_ia_layout.next = nullptr;
      data_ia_layout.slot_mask =
          ((ManagedInputLayout)variant.input_layout_handle)->input_slot_mask();
      data_ia_layout.num_elements =
          ((ManagedInputLayout)variant.input_layout_handle)
              ->input_layout_element((MTL_SHADER_INPUT_LAYOUT_ELEMENT_DESC *
                                          *)&data_ia_layout.elements);
    }

    sm50_bitcode_t compile_result = nullptr;
    sm50_error_t sm50_err = nullptr;
    if (auto ret = SM50Compile(
            shader->handle(),
            (SM50_SHADER_COMPILATION_ARGUMENT_DATA *)&data_gs_passthrough,
            func_name, &compile_result, &sm50_err)) {
      ERR("Failed to compile shader: ", SM50GetErrorMessageString(sm50_err));
      SM50FreeError(sm50_err);
      return nullptr;
    }
    return compile_result;
  };
  return std::make_unique<GeneralShaderCompileTask<decltype(variant)>>(
      pDevice, shader, variant, proc);
};

template <>
std::unique_ptr<CompiledShader>
CreateVariantShader(MTLD3D11Device *pDevice, ManagedShader shader,
                    ShaderVariantPixel variant) {
  auto proc = [](ManagedShader shader, const ShaderVariantPixel &variant,
                 const char *func_name) -> sm50_bitcode_t {
    SM50_SHADER_PSO_PIXEL_SHADER_DATA data;
    data.type = SM50_SHADER_PSO_PIXEL_SHADER;
    data.next = nullptr;
    data.sample_mask = variant.sample_mask;
    data.dual_source_blending = variant.dual_source_blending;
    data.disable_depth_output = variant.disable_depth_output;
    data.unorm_output_reg_mask = variant.unorm_output_reg_mask;

    sm50_bitcode_t compile_result = nullptr;
    sm50_error_t sm50_err = nullptr;
    if (auto ret = SM50Compile(shader->handle(),
                               (SM50_SHADER_COMPILATION_ARGUMENT_DATA *)&data,
                               func_name, &compile_result, &sm50_err)) {
      ERR("Failed to compile shader: ", SM50GetErrorMessageString(sm50_err));
      SM50FreeError(sm50_err);
      return nullptr;
    }
    return compile_result;
  };
  return std::make_unique<GeneralShaderCompileTask<decltype(variant)>>(
      pDevice, shader, variant, proc);
};

template <>
std::unique_ptr<CompiledShader>
CreateVariantShader(MTLD3D11Device *pDevice, ManagedShader shader,
                    ShaderVariantDefault variant) {
  auto proc = [](ManagedShader shader, const ShaderVariantDefault &,
                 const char *func_name) -> sm50_bitcode_t {
    sm50_bitcode_t compile_result = nullptr;
    sm50_error_t sm50_err = nullptr;
    if (auto ret = SM50Compile(shader->handle(), nullptr, func_name,
                               &compile_result, &sm50_err)) {
      ERR("Failed to compile shader: ", SM50GetErrorMessageString(sm50_err));
      SM50FreeError(sm50_err);
      return nullptr;
    }
    return compile_result;
  };
  return std::make_unique<GeneralShaderCompileTask<decltype(variant)>>(
      pDevice, shader, variant, proc);
};

template <>
std::unique_ptr<CompiledShader>
CreateVariantShader(MTLD3D11Device *pDevice, ManagedShader shader,
                    ShaderVariantTessellationVertex variant) {
  auto proc = [](ManagedShader shader, const ShaderVariantTessellationVertex &variant,
                 const char *func_name) -> sm50_bitcode_t {
    SM50_SHADER_IA_INPUT_LAYOUT_DATA ia_layout{};
    ia_layout.index_buffer_format = variant.index_buffer_format;
    if (auto layout = reinterpret_cast<ManagedInputLayout>(variant.input_layout_handle)) {
      ia_layout.slot_mask = layout->input_slot_mask();
      ia_layout.num_elements = layout->input_layout_element(
          (MTL_SHADER_INPUT_LAYOUT_ELEMENT_DESC **)&ia_layout.elements);
    }
    ia_layout.type = SM50_SHADER_IA_INPUT_LAYOUT;
    ia_layout.next = nullptr;

    sm50_bitcode_t compile_result = nullptr;
    sm50_error_t sm50_err = nullptr;
    if (auto ret = SM50CompileTessellationPipelineVertex(
            shader->handle(), variant.hull_shader_handle->handle(),
            (SM50_SHADER_COMPILATION_ARGUMENT_DATA *)&ia_layout, func_name,
            &compile_result, &sm50_err)) {
      ERR("Failed to compile shader: ", SM50GetErrorMessageString(sm50_err));
      SM50FreeError(sm50_err);
      return nullptr;
    }
    return compile_result;
  };
  return std::make_unique<GeneralShaderCompileTask<decltype(variant)>>(
      pDevice, shader, variant, proc);
}

template <>
std::unique_ptr<CompiledShader>
CreateVariantShader(MTLD3D11Device *pDevice, ManagedShader shader,
                    ShaderVariantTessellationHull variant) {
  auto proc = [](ManagedShader shader, const ShaderVariantTessellationHull &variant,
                 const char *func_name) -> sm50_bitcode_t {
    sm50_bitcode_t compile_result = nullptr;
    sm50_error_t sm50_err = nullptr;
    if (auto ret = SM50CompileTessellationPipelineHull(
            variant.vertex_shader_handle->handle(), shader->handle(),
            nullptr, func_name, &compile_result, &sm50_err)) {
      ERR("Failed to compile shader: ", SM50GetErrorMessageString(sm50_err));
      SM50FreeError(sm50_err);
      return nullptr;
    }
    return compile_result;
  };
  return std::make_unique<GeneralShaderCompileTask<decltype(variant)>>(
      pDevice, shader, variant, proc);
}

template <>
std::unique_ptr<CompiledShader>
CreateVariantShader(MTLD3D11Device *pDevice, ManagedShader shader,
                    ShaderVariantTessellationDomain variant) {
  auto proc = [](ManagedShader shader, const ShaderVariantTessellationDomain &variant,
                 const char *func_name) -> sm50_bitcode_t {
    SM50_SHADER_GS_PASS_THROUGH_DATA gs_passthrough;
    gs_passthrough.DataEncoded = variant.gs_passthrough;
    gs_passthrough.RasterizationDisabled = variant.rasterization_disabled;
    gs_passthrough.next = nullptr;

    sm50_bitcode_t compile_result = nullptr;
    sm50_error_t sm50_err = nullptr;
    if (auto ret = SM50CompileTessellationPipelineDomain(
            variant.hull_shader_handle->handle(), shader->handle(),
            (SM50_SHADER_COMPILATION_ARGUMENT_DATA *)&gs_passthrough, func_name,
            &compile_result, &sm50_err)) {
      ERR("Failed to compile shader: ", SM50GetErrorMessageString(sm50_err));
      SM50FreeError(sm50_err);
      return nullptr;
    }
    return compile_result;
  };
  return std::make_unique<GeneralShaderCompileTask<decltype(variant)>>(
      pDevice, shader, variant, proc);
}

template <>
std::unique_ptr<CompiledShader>
CreateVariantShader(MTLD3D11Device *pDevice, ManagedShader shader,
                    ShaderVariantVertexStreamOutput variant) {

  auto proc = [](ManagedShader shader, const ShaderVariantVertexStreamOutput &variant,
                 const char *func_name) -> sm50_bitcode_t {
    SM50_SHADER_EMULATE_VERTEX_STREAM_OUTPUT_DATA data_so;
    SM50_SHADER_IA_INPUT_LAYOUT_DATA data_vertex_pulling{};
    data_so.type = SM50_SHADER_EMULATE_VERTEX_STREAM_OUTPUT;
    data_so.next = nullptr;
    data_so.num_output_slots = 0;
    data_so.num_elements =
        ((IMTLD3D11StreamOutputLayout *)variant.stream_output_layout_handle)
            ->GetStreamOutputElements(
                (MTL_SHADER_STREAM_OUTPUT_ELEMENT_DESC **)&data_so.elements,
                data_so.strides);

    if (variant.input_layout_handle) {
      data_so.next = &data_vertex_pulling;
      data_vertex_pulling.type = SM50_SHADER_IA_INPUT_LAYOUT;
      data_vertex_pulling.next = nullptr;
      data_vertex_pulling.slot_mask =
          ((ManagedInputLayout)variant.input_layout_handle)->input_slot_mask();
      data_vertex_pulling.num_elements =
          ((ManagedInputLayout)variant.input_layout_handle)
              ->input_layout_element((MTL_SHADER_INPUT_LAYOUT_ELEMENT_DESC *
                                          *)&data_vertex_pulling.elements);
    }

    sm50_bitcode_t compile_result = nullptr;
    sm50_error_t sm50_err = nullptr;
    if (auto ret = SM50Compile(
            shader->handle(), (SM50_SHADER_COMPILATION_ARGUMENT_DATA *)&data_so,
            func_name, &compile_result, &sm50_err)) {
      ERR("Failed to compile shader: ", SM50GetErrorMessageString(sm50_err));
      SM50FreeError(sm50_err);
      return nullptr;
    }
    return compile_result;
  };
  return std::make_unique<GeneralShaderCompileTask<decltype(variant)>>(
      pDevice, shader, variant, proc);
};

template <>
std::unique_ptr<CompiledShader>
CreateVariantShader(MTLD3D11Device *pDevice, ManagedShader shader,
                    ShaderVariantGeometryVertex variant) {
  auto proc = [](ManagedShader shader, const ShaderVariantGeometryVertex &variant,
                 const char *func_name) -> sm50_bitcode_t {
    SM50_SHADER_IA_INPUT_LAYOUT_DATA ia_layout{};
    ia_layout.index_buffer_format = variant.index_buffer_format;
    if (variant.input_layout_handle) {
      ia_layout.slot_mask =
          ((ManagedInputLayout)variant.input_layout_handle)->input_slot_mask();
      ia_layout.num_elements =
          ((ManagedInputLayout)variant.input_layout_handle)
              ->input_layout_element(
                  (MTL_SHADER_INPUT_LAYOUT_ELEMENT_DESC **)&ia_layout.elements);
    } else {
      ia_layout.slot_mask = 0;
      ia_layout.num_elements = 0;
    }

    ia_layout.type = SM50_SHADER_IA_INPUT_LAYOUT;
    ia_layout.next = nullptr;

    SM50_SHADER_PSO_GEOMETRY_SHADER_DATA geometry;
    geometry.type = SM50_SHADER_PSO_GEOMETRY_SHADER;
    geometry.next = &ia_layout;
    geometry.strip_topology = variant.strip_topology;

    sm50_bitcode_t compile_result = nullptr;
    sm50_error_t sm50_err = nullptr;
    if (auto ret = SM50CompileGeometryPipelineVertex(
            shader->handle(), variant.geometry_shader_handle->handle(),
            (SM50_SHADER_COMPILATION_ARGUMENT_DATA *)&geometry, func_name,
            &compile_result, &sm50_err)) {
      ERR("Failed to compile shader: ", SM50GetErrorMessageString(sm50_err));
      SM50FreeError(sm50_err);
      return nullptr;
    }
    return compile_result;
  };
  return std::make_unique<GeneralShaderCompileTask<decltype(variant)>>(
      pDevice, shader, variant, proc);
}

template <>
std::unique_ptr<CompiledShader>
CreateVariantShader(MTLD3D11Device *pDevice, ManagedShader shader,
                    ShaderVariantGeometry variant) {
  auto proc = [](ManagedShader shader, const ShaderVariantGeometry &variant,
                 const char *func_name) -> sm50_bitcode_t {
    SM50_SHADER_PSO_GEOMETRY_SHADER_DATA geometry;
    geometry.type = SM50_SHADER_PSO_GEOMETRY_SHADER;
    geometry.next = nullptr;
    geometry.strip_topology = variant.strip_topology;

    sm50_bitcode_t compile_result = nullptr;
    sm50_error_t sm50_err = nullptr;
    if (auto ret = SM50CompileGeometryPipelineGeometry(
            variant.vertex_shader_handle->handle(), shader->handle(),
            (SM50_SHADER_COMPILATION_ARGUMENT_DATA *)&geometry, func_name,
            &compile_result, &sm50_err)) {
      ERR("Failed to compile shader: ", SM50GetErrorMessageString(sm50_err));
      SM50FreeError(sm50_err);
      return nullptr;
    }
    return compile_result;
  };
  return std::make_unique<GeneralShaderCompileTask<decltype(variant)>>(
      pDevice, shader, variant, proc);
}

} // namespace dxmt
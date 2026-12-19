#include "d3d11_pipeline_cache.hpp"
#include "airconv_public.h"
#include "d3d11_device.hpp"
#include "d3d11_shader.hpp"
#include "d3d11_metallib_cache.hpp"
#include "d3d11_pipeline.hpp"
#include "log/log.hpp"
#include "sha1/sha1_util.hpp"
#include "../d3d10/d3d10_shader.hpp"
#include "../d3d10/d3d10_input_layout.hpp"
#include <cstring>
#include <memory>
#include <new>
#include <shared_mutex>

namespace dxmt {

class CachedSM50Shader final : public Shader {
  MTLD3D11Device *device;
  sm50_shader_t shader = nullptr;
  Sha1Hash hash_;
  MTL_SHADER_REFLECTION reflection_;
  std::unique_ptr<MTL_SM50_SHADER_ARGUMENT[]> arguments_info_buffer;
  // Graphics, geometry and tessellation have separate PSO locks but can
  // all request variants of the same vertex or pixel shader.
  dxmt::mutex variants_mutex;
  std::unordered_map<ShaderVariant, Com<CompiledShader>> variants;

public:
  CachedSM50Shader(MTLD3D11Device *device, sm50_shader_t shader_transfered,
                   const Sha1Hash &hash, MTL_SHADER_REFLECTION &reflection)
      : device(device), shader(shader_transfered), hash_(hash),
        reflection_(reflection) {
    const uint64_t count = uint64_t(reflection_.NumConstantBuffers) + reflection_.NumArguments;
    if (count) {
      if (count > SIZE_MAX / sizeof(MTL_SM50_SHADER_ARGUMENT))
        throw std::bad_alloc();
      arguments_info_buffer = std::make_unique<MTL_SM50_SHADER_ARGUMENT[]>(size_t(count));
      SM50GetArgumentsInfo(shader, constant_buffers_info(), arguments_info());
    }
  }

  ~CachedSM50Shader() {
    if (shader)
      SM50Destroy(shader);
  };

  CachedSM50Shader(CachedSM50Shader &&moved) = delete;
  CachedSM50Shader(const CachedSM50Shader &copy) = delete;

  virtual sm50_shader_t handle() { return shader; };
  virtual MTL_SHADER_REFLECTION &reflection() { return reflection_; }
  virtual MTL_SM50_SHADER_ARGUMENT *constant_buffers_info() {
    return arguments_info_buffer.get();
  };
  virtual MTL_SM50_SHADER_ARGUMENT *arguments_info() {
    return reflection_.NumArguments ? arguments_info_buffer.get() + reflection_.NumConstantBuffers : nullptr;
  };
  virtual Com<CompiledShader> get_shader(ShaderVariant variant) {
    std::lock_guard<dxmt::mutex> lock(variants_mutex);
    auto c = variants.try_emplace(variant);
    if (c.second || c.first->second->CompilationFailed()) {
      try {
        auto compiled = std::visit(
            [=, this](auto var) {
              return CreateVariantShader(device, this, var);
            },
            variant);
        if (!compiled)
          throw std::bad_alloc();
        // Old PSOs may still hold this variant when a new task replaces it.
        c.first->second = compiled.release();
        device->SubmitThreadgroupWork(c.first->second.ptr());
      } catch (...) {
        variants.erase(c.first);
        throw;
      }
    }
    return c.first->second;
  }
  virtual const Sha1Hash &hash() { return hash_; };

#ifdef DXMT_DEBUG
  std::unique_ptr<char[]> bytecode;
  size_t bytecode_length;

  virtual void dump() {
    std::fstream dump_out;
    dump_out.open("shader_dump_" + hash_.toString() + ".cso",
                  std::ios::out | std::ios::binary);
    if (dump_out) {
      dump_out.write(bytecode.get(), bytecode_length);
    }
    dump_out.close();
    WARN("shader dumped to ./shader_dump_" + hash_.toString() + ".cso");
  }
#else
  virtual void dump() {}
#endif
};

class CachedInputLayout final : public InputLayout {
private:
public:
  CachedInputLayout(
      std::vector<MTL_SHADER_INPUT_LAYOUT_ELEMENT_DESC> &&attributes,
      uint32_t input_slot_mask)
      : attributes_(std::move(attributes)), input_slot_mask_(input_slot_mask) {}

  virtual uint32_t input_slot_mask() final { return input_slot_mask_; }

  virtual uint32_t input_layout_element(
      MTL_SHADER_INPUT_LAYOUT_ELEMENT_DESC **ppElements) final {
    *ppElements = attributes_.data();
    return attributes_.size();
  }

  std::vector<MTL_SHADER_INPUT_LAYOUT_ELEMENT_DESC> attributes_;
  uint32_t input_slot_mask_;
};

class MTLD3D11InputLayout final
    : public MTLD3D11DeviceChild<IMTLD3D11InputLayout> {
public:
  MTLD3D11InputLayout(MTLD3D11Device *device, ManagedInputLayout input_layout)
      : MTLD3D11DeviceChild<IMTLD3D11InputLayout>(device),
        input_layout(input_layout), d3d10(this) {}

  ~MTLD3D11InputLayout() {}

  HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid,
                                           void **ppvObject) final {
    if (ppvObject == nullptr)
      return E_POINTER;

    *ppvObject = nullptr;

    if (riid == __uuidof(IUnknown) || riid == __uuidof(ID3D11DeviceChild) ||
        riid == __uuidof(ID3D11InputLayout) ||
        riid == __uuidof(IMTLD3D11InputLayout)) {
      *ppvObject = ref(this);
      return S_OK;
    }

    if (riid == __uuidof(ID3D10DeviceChild) ||
        riid == __uuidof(ID3D10InputLayout)) {
      *ppvObject = ref(&d3d10);
      return S_OK;
    }

    if (logQueryInterfaceError(__uuidof(ID3D11InputLayout), riid)) {
      WARN("D3D311InputLayout: Unknown interface query ", str::format(riid));
    }

    return E_NOINTERFACE;
  };

  ManagedInputLayout GetManagedInputLayout() override { return input_layout; }

private:
  ManagedInputLayout input_layout;
  MTLD3D10InputLayout d3d10;
};

class PipelineCache : public MTLD3D11PipelineCacheBase {

  MTLD3D11Device *device;
  StateObjectCache<D3D11_BLEND_DESC1, IMTLD3D11BlendState> blend_states;

  std::unordered_map<MTL_INPUT_LAYOUT_DESC, std::unique_ptr<CachedInputLayout>> input_layouts;
  dxmt::mutex mutex_ia_;

  StateObjectCache<MTL_STREAM_OUTPUT_DESC, IMTLD3D11StreamOutputLayout>
      so_layouts;
  dxmt::mutex mutex_so_;

  // Cached PSOs and variant entries share ownership of compilation tasks.
  std::unordered_map<Sha1Hash, std::unique_ptr<CachedSM50Shader>> shaders_;
  std::shared_mutex mutex_shares;

  std::unordered_map<MTL_GRAPHICS_PIPELINE_DESC,
                     Com<IMTLCompiledGraphicsPipeline>>
      pipelines_;
  dxmt::mutex mutex_;

  TessellationMeshCache tessellation_meshes_;
  std::unordered_map<MTL_GRAPHICS_PIPELINE_DESC,
                     Com<IMTLCompiledTessellationPipeline>>
      pipelines_ts_;
  dxmt::mutex mutex_ts_;

  std::unordered_map<MTL_GRAPHICS_PIPELINE_DESC,
                     Com<IMTLCompiledGeometryPipeline>>
      pipelines_gs_;
  dxmt::mutex mutex_gs_;

  HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid,
                                           void **ppvObject) final {
    if (ppvObject == nullptr)
      return E_POINTER;

    *ppvObject = nullptr;

    if (riid == __uuidof(IUnknown) || riid == __uuidof(ID3D11DeviceChild) ||
        riid == __uuidof(IMTLD3D11PipeineCache)) {
      *ppvObject = ref(this);
      return S_OK;
    }

    return E_NOINTERFACE;
  }

  CachedSM50Shader *CreateShader(const void *pBytecode,
                                 uint32_t BytecodeLength) {
    auto sha1 = Sha1Hash::compute(pBytecode, BytecodeLength);
    {
      std::shared_lock<std::shared_mutex> lock(mutex_shares);
      auto result = shaders_.find(sha1);
      if (result != shaders_.end()) {
        return result->second.get();
      }
    }
    sm50_error_t err;
    sm50_shader_t sm50;
    MTL_SHADER_REFLECTION reflection;
    if (SM50Initialize(pBytecode, BytecodeLength, &sm50, &reflection, &err)) {
      ERR("Failed to initialize shader: ", SM50GetErrorMessageString(err));
      SM50FreeError(err);
      return nullptr;
    }
    // The cache object assumes ownership of the parsed shader only once
    // its argument table has been constructed successfully.
    std::unique_ptr<CachedSM50Shader> shader;
    try {
      shader = std::make_unique<CachedSM50Shader>(device, sm50, sha1, reflection);
    } catch (...) {
      SM50Destroy(sm50);
      throw;
    }
#if defined(__APPLE__) && defined(DXMT_NATIVE)
    shader->library_cache = &device->GetMetallibCache();
    shader->bytecode_digest = MetallibCache::digest(pBytecode, BytecodeLength);
#endif
    {
      std::unique_lock<std::shared_mutex> lock(mutex_shares);
      auto result = shaders_.find(sha1);
      if (result != shaders_.end()) {
        return result->second.get();
      }
#ifdef DXMT_DEBUG
      shader->bytecode = std::make_unique<char[]>(BytecodeLength);
      shader->bytecode_length = BytecodeLength;
      memcpy(shader->bytecode.get(), pBytecode, BytecodeLength);
#endif
      return shaders_.emplace(sha1, std::move(shader)).first->second.get();
    }
  }

  template <typename Wrapper, typename Interface>
  HRESULT AddShader(const void *bytecode, uint32_t length, Interface **out) {
    if (out)
      *out = nullptr;
    try {
      auto shader = CreateShader(bytecode, length);
      if (!shader)
        return E_FAIL;
      if (!out)
        return S_FALSE;
      *out = ref(new Wrapper(device, shader));
      return S_OK;
    } catch (const std::bad_alloc &) {
      return E_OUTOFMEMORY;
    }
  }

  virtual HRESULT AddVertexShader(const void *pBytecode,
                                  uint32_t BytecodeLength,
                                  ID3D11VertexShader **ppShader) override {
    return AddShader<TShaderBase<ID3D11VertexShader, MTLD3D10VertexShader>>(pBytecode, BytecodeLength, ppShader);
  }

  virtual HRESULT AddPixelShader(const void *pBytecode, uint32_t BytecodeLength,
                                 ID3D11PixelShader **ppShader) override {
    return AddShader<TShaderBase<ID3D11PixelShader, MTLD3D10PixelShader>>(pBytecode, BytecodeLength, ppShader);
  }

  virtual HRESULT AddHullShader(const void *pBytecode, uint32_t BytecodeLength,
                                ID3D11HullShader **ppShader) override {
    return AddShader<TShaderBase<ID3D11HullShader>>(pBytecode, BytecodeLength, ppShader);
  }

  virtual HRESULT AddDomainShader(const void *pBytecode,
                                  uint32_t BytecodeLength,
                                  ID3D11DomainShader **ppShader) override {
    return AddShader<TShaderBase<ID3D11DomainShader>>(pBytecode, BytecodeLength, ppShader);
  }

  virtual HRESULT AddGeometryShader(const void *pBytecode,
                                    uint32_t BytecodeLength,
                                    ID3D11GeometryShader **ppShader) override {
    return AddShader<TShaderBase<ID3D11GeometryShader, MTLD3D10GeometryShader>>(pBytecode, BytecodeLength, ppShader);
  }

  virtual HRESULT AddComputeShader(const void *pBytecode,
                                   uint32_t BytecodeLength,
                                   ID3D11ComputeShader **ppShader) override {
    return AddShader<TShaderBase<ID3D11ComputeShader>>(pBytecode, BytecodeLength, ppShader);
  }

  HRESULT AddInputLayout(const void *pShaderBytecodeWithInputSignature,
                         const D3D11_INPUT_ELEMENT_DESC *pInputElementDesc,
                         UINT NumElements,
                         IMTLD3D11InputLayout **ppInputLayout) override {
    std::lock_guard<dxmt::mutex> lock(mutex_ia_);
    std::vector<MTL_SHADER_INPUT_LAYOUT_ELEMENT_DESC> buffer(NumElements);
    uint32_t num_metal_ia_elements;
    HRESULT hr;
    if (FAILED(hr = ExtractMTLInputLayoutElements(
            device, pShaderBytecodeWithInputSignature, pInputElementDesc,
            NumElements, buffer.data(), &num_metal_ia_elements))) {
      return hr;
    }
    buffer.resize(num_metal_ia_elements);
    auto [it, inserted] = input_layouts.try_emplace(buffer);
    if (inserted) {
      uint32_t input_slot_mask = 0;
      for (const auto &element : buffer)
        input_slot_mask |= (1u << element.Slot);
      it->second = std::make_unique<CachedInputLayout>(std::move(buffer), input_slot_mask);
    }
    *ppInputLayout = ref(new MTLD3D11InputLayout(device, it->second.get()));
    return hr;
  }

  HRESULT
  AddStreamOutputLayout(const void *pShaderBytecode, UINT NumEntries,
                        const D3D11_SO_DECLARATION_ENTRY *pEntries,
                        UINT NumStrides, const UINT *pStrides,
                        IMTLD3D11StreamOutputLayout **ppSOLayout) override {
    std::lock_guard<dxmt::mutex> lock(mutex_so_);
    std::vector<MTL_SHADER_STREAM_OUTPUT_ELEMENT_DESC> buffer(NumEntries * 4);
    std::array<uint32_t, 4> strides = {{}};
    uint32_t num_metal_so_elements;
    if (FAILED(ExtractMTLStreamOutputElements(
            device, pShaderBytecode, NumEntries, pEntries, buffer.data(),
            &num_metal_so_elements))) {
      return E_FAIL;
    }
    buffer.resize(num_metal_so_elements);
    for (unsigned i = 0; i < NumStrides; i++) {
      strides[i] = pStrides[i];
    }
    MTL_STREAM_OUTPUT_DESC desc;
    memcpy(desc.Strides, strides.data(), sizeof(strides));
    desc.Elements = std::move(buffer);
    return so_layouts.CreateStateObject(&desc, ppSOLayout);
  };

  HRESULT AddBlendState(const D3D11_BLEND_DESC1 *pBlendDesc,
                        IMTLD3D11BlendState **ppBlendState) override {
    return blend_states.CreateStateObject(pBlendDesc, ppBlendState);
  }

  // The caller holds the cache lock. Reserve the entry before submitting
  // any asynchronous work, then remove it if construction did not finish.
  template <typename Cache, typename Create>
  static void PopulatePipeline(Cache &cache, typename Cache::iterator it, Create &&create) {
    try {
      it->second = create();
      if (!it->second)
        throw std::bad_alloc();
    } catch (...) {
      cache.erase(it);
      throw;
    }
  }

  void GetGraphicsPipeline(MTL_GRAPHICS_PIPELINE_DESC *pDesc,
                           IMTLCompiledGraphicsPipeline **ppPipeline) override {
    std::lock_guard<dxmt::mutex> lock(mutex_);

    auto [it, inserted] = pipelines_.try_emplace(*pDesc);
    if (inserted || it->second->CompilationFailed())
      PopulatePipeline(pipelines_, it, [&] { return dxmt::CreateGraphicsPipeline(device, pDesc); });
    *ppPipeline = it->second.ref();
  }

  void GetTessellationPipeline(
      MTL_GRAPHICS_PIPELINE_DESC *pDesc,
      IMTLCompiledTessellationPipeline **ppPipeline) override {
    std::lock_guard<dxmt::mutex> lock(mutex_ts_);

    auto [it, inserted] = pipelines_ts_.try_emplace(*pDesc);
    if (inserted || it->second->CompilationFailed())
      PopulatePipeline(pipelines_ts_, it, [&] { return dxmt::CreateTessellationPipeline(device, pDesc, tessellation_meshes_); });
    *ppPipeline = it->second.ref();
  }

  void GetGeometryPipeline(
      MTL_GRAPHICS_PIPELINE_DESC *pDesc,
      IMTLCompiledGeometryPipeline **ppPipeline) override {
    std::lock_guard<dxmt::mutex> lock(mutex_gs_);

    auto [it, inserted] = pipelines_gs_.try_emplace(*pDesc);
    if (inserted || it->second->CompilationFailed())
      PopulatePipeline(pipelines_gs_, it, [&] { return dxmt::CreateGeometryPipeline(device, pDesc); });
    *ppPipeline = it->second.ref();
  }

public:
  PipelineCache(MTLD3D11Device *pDevice)
      : MTLD3D11PipelineCacheBase(pDevice), device(pDevice),
        blend_states(pDevice), so_layouts(pDevice) {

        };
};

std::unique_ptr<MTLD3D11PipelineCacheBase>
InitializePipelineCache(MTLD3D11Device *device) {
  return std::make_unique<PipelineCache>(device);
}

}; // namespace dxmt
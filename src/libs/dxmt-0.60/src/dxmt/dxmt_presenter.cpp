
#include <algorithm>
#include "Metal.hpp"
#include "dxmt_format.hpp"
#include "dxmt_presenter.hpp"
#include "util_likely.hpp"


namespace dxmt {

Presenter::Presenter(WMT::Device device, WMT::MetalLayer layer, InternalCommandLibrary &lib, float scale_factor) :
    device_(device),
    layer_(layer),
    lib_(lib) {
  layer_.getProps(layer_props_);
  layer_props_.device = device;
  layer_props_.opaque = true;
  layer_props_.display_sync_enabled = false;
  layer_props_.framebuffer_only = false; // how strangely setting it true results in worse performance
  layer_props_.contents_scale = layer_props_.contents_scale * scale_factor;
}

bool
Presenter::changeLayerProperties(WMTPixelFormat format, WMTColorSpace colorspace, unsigned width, unsigned height) {
  bool should_invalidated = colorspace_ != colorspace;
  should_invalidated |= source_format_ != format;
  source_format_ = format;
  layer_props_.pixel_format = Forget_sRGB(format);
  layer_props_.drawable_height = height;
  layer_props_.drawable_width = width;
  layer_.setProps(layer_props_);
  colorspace_ = colorspace;
  if (should_invalidated)
    pso_valid.clear();
  return should_invalidated;
}

bool
Presenter::changeLayerColorSpace(WMTColorSpace colorspace) {
  bool should_invalidated = colorspace_ != colorspace;
  colorspace_ = colorspace;
  if (should_invalidated)
    pso_valid.clear();
  return should_invalidated;
}

struct DXMTPresentMetadata {
  float edr_scale;
  float max_content_luminance;
  float max_display_luminance;
};

void
Presenter::checkDisplaySetting() {
  uint64_t display_setting_version = 0;

  WMTQueryDisplaySettingForLayer(
      layer_.handle, &display_setting_version, &display_colorspace_, &display_hdr_metadata_, &display_edr_value_
  );

  if (display_setting_version != display_setting_version_) {
    display_setting_version_ = display_setting_version;
    pso_valid.clear();
  }
};

void
Presenter::changeHDRMetadata(const WMTHDRMetadata *metadata) {
  if (metadata) {
    has_hdr_metadata_ = true;
    hdr_metadata_ = *metadata;
    pso_valid.clear();
  } else {
    if (has_hdr_metadata_) {
      has_hdr_metadata_ = false;
      pso_valid.clear();
    }
  }
}

WMT::MetalDrawable
Presenter::encodeCommands(WMT::CommandBuffer cmdbuf, WMT::Fence fence, WMT::Texture backbuffer) {

  checkDisplaySetting();

  auto final_colorspace = display_setting_version_ > 0 ? display_colorspace_ : colorspace_;
  auto is_hdr = WMT_COLORSPACE_IS_HDR(final_colorspace);
  auto hdr_metadata = display_setting_version_ > 0 ? &display_hdr_metadata_
                      : has_hdr_metadata_          ? &hdr_metadata_
                                                   : nullptr;
  if (unlikely(!pso_valid.test_and_set())) {
    buildRenderPipelineState(final_colorspace == WMTColorSpaceHDR_PQ, is_hdr && hdr_metadata != nullptr);
    layer_.setColorSpace(final_colorspace);
  }

  // A layer can temporarily have no drawable. Do not start a render pass
  // or pass a nil drawable to Metal while the window is being reconfigured.
  if (!backbuffer || !layer_props_.drawable_width || !layer_props_.drawable_height)
    return {};
  auto drawable = layer_.nextDrawable();
  if (!drawable)
    return {};
  auto target = drawable.texture();
  if (!target)
    return {};
  const auto width = target.width();
  const auto height = target.height();
  if (!width || !height)
    return {};
  const bool matched = backbuffer.width() == width && backbuffer.height() == height;
  const auto &pipeline = matched ? present_blit_ : present_scale_;
  if (!pipeline) {
    pso_valid.clear();
    return {};
  }

  float edr_scale = 1.0f;
  struct DXMTPresentMetadata metadata;
  metadata.max_content_luminance = 10000;
  metadata.max_display_luminance = display_edr_value_.maximum_potential_edr_color_component_value * 100;

  if (is_hdr) {
    if (display_edr_value_.maximum_potential_edr_color_component_value > 0)
      edr_scale = display_edr_value_.maximum_edr_color_component_value /
                  display_edr_value_.maximum_potential_edr_color_component_value;

    if (hdr_metadata) {
      metadata.max_content_luminance = std::max<uint32_t>(
          {(uint32_t)metadata.max_display_luminance, hdr_metadata->max_content_light_level,
           hdr_metadata->max_mastering_luminance, hdr_metadata->max_frame_average_light_level}
      );
    }
  }

  WMTRenderPassInfo info;
  WMT::InitializeRenderPassInfo(info);
  info.colors[0].load_action = WMTLoadActionDontCare;
  info.colors[0].store_action = WMTStoreActionStore;
  info.colors[0].texture = target;
  auto encoder = cmdbuf.renderCommandEncoder(info);
  if (!encoder)
    return {};
  if (fence)
    encoder.waitForFence(fence, WMTRenderStageFragment);
  encoder.setFragmentTexture(backbuffer, 0);

  if (final_colorspace == WMTColorSpaceHDR_scRGB)
    edr_scale *= 0.8;
  metadata.edr_scale = edr_scale;
  encoder.setFragmentBytes(&metadata, sizeof(metadata), 0);
  encoder.setRenderPipelineState(pipeline);
  encoder.setViewport({0, 0, double(width), double(height), 0, 1});
  encoder.drawPrimitives(WMTPrimitiveTypeTriangle, 0, 3);

  encoder.endEncoding();

  return drawable;
}

constexpr uint32_t kPresentFCIndex_BackbufferSizeMatched = 0x100;
constexpr uint32_t kPresentFCIndex_HDRPQ = 0x101;
constexpr uint32_t kPresentFCIndex_WithHDRMetadata = 0x102;
constexpr uint32_t kPresentFCIndex_BackbufferIsSRGB = 0x103;

void
Presenter::buildRenderPipelineState(bool is_pq, bool with_hdr_metadata) {
  auto pool = WMT::MakeAutoreleasePool();

  auto library = lib_.getLibrary();

  uint32_t true_data = true, false_data = false;
  WMTFunctionConstant constants[4];
  constants[0].type = WMTDataTypeBool;
  constants[0].index = kPresentFCIndex_BackbufferSizeMatched;
  constants[1].data.set(is_pq ? &true_data : &false_data);
  constants[1].type = WMTDataTypeBool;
  constants[1].index = kPresentFCIndex_HDRPQ;
  constants[2].data.set(with_hdr_metadata ? &true_data : &false_data);
  constants[2].type = WMTDataTypeBool;
  constants[2].index = kPresentFCIndex_WithHDRMetadata;
  constants[3].data.set(Is_sRGBVariant(source_format_) ? &true_data : &false_data);
  constants[3].type = WMTDataTypeBool;
  constants[3].index = kPresentFCIndex_BackbufferIsSRGB;

  auto vs_present_quad = library.newFunction("vs_present_quad");
  auto build = [&](uint32_t &matched) -> WMT::Reference<WMT::RenderPipelineState> {
    if (!vs_present_quad)
      return {};
    constants[0].data.set(&matched);
    WMT::Reference<WMT::Error> function_error;
    auto fragment = library.newFunctionWithConstants("fs_present_quad", constants, std::size(constants), function_error);
    if (!fragment)
      return {};
    WMTRenderPipelineInfo present_pipeline;
    WMT::InitializeRenderPipelineInfo(present_pipeline);
    present_pipeline.colors[0].pixel_format = layer_props_.pixel_format;
    present_pipeline.vertex_function = vs_present_quad;
    present_pipeline.fragment_function = fragment;
    WMT::Reference<WMT::Error> pipeline_error;
    return device_.newRenderPipelineState(present_pipeline, pipeline_error);
  };
  present_blit_ = build(true_data);
  present_scale_ = build(false_data);
}

} // namespace dxmt
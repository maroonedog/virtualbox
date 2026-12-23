#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>

namespace dxmt {

inline bool
CopyMappedRows(void *dst, uint32_t pitch, uint32_t image, uint32_t capacity,
               const void *src, uint32_t src_pitch, uint32_t src_image,
               uint32_t row, uint32_t plane, uint32_t depth) {
  if (!dst || !src || !row || !plane || !depth || plane % row || row > pitch)
    return false;

  const uint32_t rows = plane / row;
  if (uint64_t(pitch) * rows > image || uint64_t(image) * depth > capacity ||
      (rows > 1 && src_pitch < row))
    return false;
  const uint64_t src_span = uint64_t(rows - 1) * src_pitch + row;
  if ((depth > 1 && src_image < src_span) ||
      uint64_t(depth - 1) * src_image + src_span > SIZE_MAX)
    return false;

  for (uint32_t z = 0; z < depth; ++z) {
    auto out = static_cast<uint8_t *>(dst) + size_t(z) * image;
    auto in = static_cast<const uint8_t *>(src) + size_t(z) * src_image;
    if (row == pitch && row == src_pitch) {
      std::memcpy(out, in, plane);
    } else {
      for (uint32_t y = 0; y < rows; ++y)
        std::memcpy(out + size_t(y) * pitch, in + size_t(y) * src_pitch, row);
    }
  }
  return true;
}

} // namespace dxmt

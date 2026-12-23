// SPDX-License-Identifier: GPL-3.0-only
#include "dxmt_texture_transfer.hpp"
#include <cassert>
#include <vector>

int main() {
  using dxmt::CopyMappedRows;
  // Source ends at the last meaningful byte. Padding must never be copied.
  for (unsigned row : {4u, 16u, 72u})
    for (unsigned rows : {1u, 3u, 8u})
      for (unsigned depth : {1u, 3u})
        for (unsigned srcPitch : {row, row + 32})
          for (unsigned pitch : {row, row + 8}) {
            unsigned srcImage = srcPitch * rows + 12;
            unsigned image = pitch * rows;
            std::vector<uint8_t> src((depth - 1) * srcImage + (rows - 1) * srcPitch + row, 0xcd);
            std::vector<uint8_t> dst(depth * image + 16, 0xa5);
            auto expected = dst;
            for (unsigned z = 0; z < depth; ++z)
              for (unsigned y = 0; y < rows; ++y)
                for (unsigned x = 0; x < row; ++x)
                  expected[z * image + y * pitch + x] = src[z * srcImage + y * srcPitch + x] =
                      uint8_t(x + 17 * y + 53 * z);
            assert(CopyMappedRows(dst.data(), pitch, image, depth * image, src.data(),
                                  srcPitch, srcImage, row, row * rows, depth));
            assert(dst == expected);
          }

  std::vector<uint8_t> dst(64, 0xa5), src(64, 0x5a);
  auto initial = dst;
  assert(!CopyMappedRows(dst.data(), 8, 16, 31, src.data(), 8, 16, 8, 16, 2));
  assert(!CopyMappedRows(dst.data(), 8, 16, 32, src.data(), 7, 16, 8, 16, 2));
  assert(!CopyMappedRows(dst.data(), 8, 16, 32, src.data(), 8, 15, 8, 16, 2));
  assert(!CopyMappedRows(dst.data(), 8, 16, 32, src.data(), 8, 16, 0, 16, 2));
  assert(!CopyMappedRows(dst.data(), 8, 16, 32, nullptr, 8, 16, 8, 16, 2));
  assert(dst == initial);
  assert(CopyMappedRows(dst.data(), 16, 16, 16, src.data(), 0, 0, 8, 8, 1));
  assert(dst[7] == 0x5a && dst[8] == 0xa5);
}

#pragma once

#include "Metal.hpp"
#include "rc/util_rc_ptr.hpp"
#include "wsi_platform.hpp"
#include <atomic>
#include <cassert>
#include <cstdint>
#include <vector>

namespace dxmt {
class VisibilityResultOffsetBumpState {
public:
  void
  beginEncoder() {
    assert(!within_encoder);
    assert(!current_data_is_dirty);
    assert(!~previous_offset);
    within_encoder = true;
  }

  bool
  tryGetNextWriteOffset(bool has_active_occlusion_queries, uint64_t &offset) {
    assert(within_encoder);
    offset = getNextWriteOffset(has_active_occlusion_queries);
    if (offset == previous_offset) {
      return false;
    }
    previous_offset = offset;
    return true;
  }

  uint64_t
  getNextReadOffset() {
    if (within_encoder) {
      if (current_data_is_dirty) {
        current_data_is_dirty = false;
        return ++next_offset;
      }
    }
    assert(!current_data_is_dirty);
    return next_offset;
  }

  void
  endEncoder() {
    assert(within_encoder);
    within_encoder = false;
    previous_offset = ~0uLL;
    if (current_data_is_dirty) {
      next_offset++;
      current_data_is_dirty = false;
    }
  }

  uint64_t
  reset() {
    assert(!within_encoder && "encoder still active");
    assert(!current_data_is_dirty && "encoder still active");
    auto ret = next_offset;
    next_offset = 0;
    return ret;
  }

private:
  uint64_t
  getNextWriteOffset(bool has_active_occlusion_queries) {
    if (has_active_occlusion_queries) {
      current_data_is_dirty = true;
      return next_offset;
    }
    return ~0uLL;
  };

  bool within_encoder = false;
  bool current_data_is_dirty = false;
  uint64_t previous_offset = ~0uLL;
  uint64_t next_offset = 0;
};

class VisibilityResultQuery {
public:
  void
  incRef() {
    refcount_.fetch_add(1u, std::memory_order_acquire);
  }
  void
  decRef() {
    if (refcount_.fetch_sub(1u, std::memory_order_release) == 1u)
      delete this;
  }

  void
  begin(uint64_t seqId, unsigned offset) {
    accumulated_value_ = 0;
    seq_id_begin = seqId;
    occlusion_counter_begin = offset;
    occlusion_counter_end = ~0uLL;
    failed_ = false;
    ready_.store(false, std::memory_order_relaxed);
    seq_id_end.store(~0uLL, std::memory_order_relaxed);
  }

  void
  end(uint64_t seqId, unsigned offset) {
    occlusion_counter_end = offset;
    seq_id_end.store(seqId, std::memory_order_release);
  }

  uint64_t queryEndAt() const {
    return seq_id_end.load(std::memory_order_acquire);
  }

  // Only the finish thread accumulates results. The encoding thread can
  // still be recording End in a later chunk while this chunk completes.
  void
  issue(uint64_t seqId, const uint64_t *buffer, uint64_t count, bool succeeded) {
    const uint64_t last = queryEndAt();
    const uint64_t first_index = seqId == seq_id_begin ? occlusion_counter_begin : 0;
    const uint64_t end_index = seqId == last ? occlusion_counter_end : count;
    if (!succeeded || first_index > end_index || end_index > count || (count && !buffer)) {
      failed_ = true;
    } else if (!failed_) {
      for (uint64_t i = first_index; i < end_index; ++i)
        accumulated_value_ += buffer[i];
    }
    if (seqId == last)
      ready_.store(true, std::memory_order_release);
  }

  bool
  getValue(uint64_t *value, bool &failed) const {
    if (!ready_.load(std::memory_order_acquire))
      return false;
    failed = failed_;
    if (!failed)
      *value = accumulated_value_;
    return true;
  }

private:
  uint64_t accumulated_value_ = 0;
  uint64_t seq_id_begin = ~0uLL;
  uint64_t occlusion_counter_begin = ~0uLL;
  std::atomic<uint64_t> seq_id_end{~0uLL};
  uint64_t occlusion_counter_end = ~0uLL;
  bool failed_ = false;
  std::atomic<bool> ready_{false};
  std::atomic<uint32_t> refcount_ = {0u};
};

class VisibilityResultReadback {
public:
  VisibilityResultReadback(
      WMT::Device device, uint64_t seq_id, uint64_t num_results, std::vector<Rc<VisibilityResultQuery>> &queries
  ) :
      seq_id(seq_id),
      num_results(num_results),
      queries(queries) {
        visibility_result_heap_info.options = WMTResourceHazardTrackingModeUntracked;
        visibility_result_heap_info.memory.set(nullptr);
        if (!num_results)
          return;
#ifdef __i386__
        visibility_result_heap_info.memory.set(wsi::aligned_malloc(num_results * sizeof(uint64_t), DXMT_PAGE_SIZE));
#endif
        visibility_result_heap_info.length = num_results * sizeof(uint64_t);
        visibility_result_heap = device.newBuffer(visibility_result_heap_info);
      }
  void complete(bool succeeded) {
    auto buffer = static_cast<const uint64_t *>(visibility_result_heap_info.memory.get());
    for (const auto &query : queries)
      query->issue(seq_id, buffer, num_results, succeeded && (!num_results || visibility_result_heap));
  }

  ~VisibilityResultReadback() {
#ifdef __i386__
    wsi::aligned_free(visibility_result_heap_info.memory.get());
#endif
  }

  VisibilityResultReadback(const VisibilityResultReadback &) = delete;
  VisibilityResultReadback(VisibilityResultReadback &&) = delete;

  uint64_t seq_id;
  uint64_t num_results;
  std::vector<Rc<VisibilityResultQuery>> queries;
  WMTBufferInfo visibility_result_heap_info;
  WMT::Reference<WMT::Buffer> visibility_result_heap;
};

} // namespace dxmt

#pragma once

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <mutex>

namespace dxmt {

// The finish worker owns retirement. A timed-out producer must never signal
// GPU fences, free outstanding allocations, or overwrite a live ring slot.
class SubmissionMonitor {
  std::mutex mutex_;
  std::condition_variable changed_;
  std::atomic_bool failed_{false};

public:
  bool failed() const { return failed_.load(std::memory_order_acquire); }

  void notify() {
    // Pair with the predicate check and atomic unlock in wait_for.
    { std::lock_guard<std::mutex> lock(mutex_); }
    changed_.notify_all();
  }

  void fail() {
    if (!failed_.exchange(true, std::memory_order_acq_rel))
      notify();
  }

  template <typename Ready>
  bool wait(Ready ready, std::chrono::milliseconds limit = std::chrono::seconds(5)) {
    if (failed() || ready())
      return !failed();
    std::unique_lock<std::mutex> lock(mutex_);
    if (!changed_.wait_for(lock, limit, [&] { return failed() || ready(); })) {
      lock.unlock();
      fail();
      return false;
    }
    return !failed();
  }
};

// Only the finish worker publishes these ranges, in queue order. A higher
// Metal shared-event value alone does not prove that an earlier command ran.
// Keep the failure path allocation-free. Exhaustion forces device removal.
class SubmissionEvents {
  struct Range { uint64_t first, last; };
  Range failures_[32]{};
  std::atomic_uint32_t count_{0};
  std::atomic_uint64_t retired_{0};

public:
  enum class Result { Pending, Completed, Failed };

  bool retire(uint64_t last, bool success) {
    if (!success) {
      const auto count = count_.load(std::memory_order_relaxed);
      if (count == sizeof(failures_) / sizeof(failures_[0]))
        return false;
      failures_[count] = {retired_.load(std::memory_order_relaxed) + 1, last};
      count_.store(count + 1, std::memory_order_release);
    }
    retired_.store(last, std::memory_order_release);
    return true;
  }

  Result check(uint64_t target) const {
    if (target > retired_.load(std::memory_order_acquire))
      return Result::Pending;
    const auto count = count_.load(std::memory_order_acquire);
    for (uint32_t i = 0; i < count; ++i)
      if (target >= failures_[i].first && target <= failures_[i].last)
        return Result::Failed;
    return Result::Completed;
  }
};

} // namespace dxmt

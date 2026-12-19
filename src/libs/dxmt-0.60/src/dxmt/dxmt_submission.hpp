#pragma once

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <mutex>

namespace dxmt {

// A Metal completion handler owns its slot until it returns it to this group.
// Final release closes the consumer, but the producer may still register the
// last submitted commands. Only the last of both workers and all GPU callbacks
// may schedule destruction, always outside the lock and off the calling thread.
template <unsigned N> class QueueRetirement {
  struct Slot {
    QueueRetirement *group = nullptr;
    bool pending = false;
  } slots_[N];

  struct Action {
    void *owner = nullptr;
    void (*schedule)(void *) = nullptr;
    void run() const {
      if (schedule)
        schedule(owner);
    }
  } action_;

  std::mutex mutex_;
  std::condition_variable changed_;
  unsigned workers_ = 2;
  unsigned pending_ = 0;
  bool closing_ = false;
  inline static std::atomic_uint retiring_{0};

  Action ready_locked() {
    if (!closing_ || workers_ || pending_)
      return {};
    retiring_.fetch_sub(1, std::memory_order_relaxed);
    return action_;
  }

public:
  // Allow replacement while a previous GPU queue drains. Do not keep creating
  // more queues indefinitely if Metal has permanently stopped completing work.
  static bool has_capacity() { return retiring_.load(std::memory_order_relaxed) < 4; }

  void *submit(uint64_t seq) {
    std::lock_guard lock(mutex_);
    Slot &slot = slots_[seq % N];
    slot.group = this;
    slot.pending = true;
    ++pending_;
    return &slot;
  }

  static void complete(void *cookie) {
    Slot &slot = *static_cast<Slot *>(cookie);
    auto &group = *slot.group;
    Action action;
    {
      std::lock_guard lock(group.mutex_);
      slot.pending = false;
      --group.pending_;
      group.changed_.notify_one();
      action = group.ready_locked();
    }
    action.run();
  }

  bool wait(uint64_t seq) {
    std::unique_lock lock(mutex_);
    changed_.wait(lock, [&] { return closing_ || !slots_[seq % N].pending; });
    return !closing_;
  }

  void worker_done() {
    Action action;
    {
      std::lock_guard lock(mutex_);
      --workers_;
      action = ready_locked();
    }
    action.run();
  }

  void close(void *owner, void (*schedule)(void *)) {
    Action action;
    {
      std::lock_guard lock(mutex_);
      retiring_.fetch_add(1, std::memory_order_relaxed);
      action_ = {owner, schedule};
      closing_ = true;
      changed_.notify_all();
      action = ready_locked();
    }
    action.run();
  }
};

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

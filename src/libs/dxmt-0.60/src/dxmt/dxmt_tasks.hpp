#pragma once

#include "thread.hpp"
#include <atomic>
#include <queue>
#include <unordered_map>

namespace dxmt {

template <typename Task> struct task_trait {
  Task run_task(Task task);
  bool get_done(Task task);
  void set_done(Task task);
};

template <typename Task> class task_scheduler {
public:
  void submit(Task task);

  task_scheduler();
  ~task_scheduler();

  uint64_t
  get_running_threads() {
    return running.load(std::memory_order_relaxed);
  }

private:
  void worker_func();

  dxmt::mutex worker_mutex_;
  dxmt::condition_variable worker_cond_;
  std::queue<Task> task_queue_;
  std::queue<Task> task_continuation_queue_;

  dxmt::mutex deps_mutex_;
  std::unordered_multimap<Task, Task> task_continuation_;

  std::vector<dxmt::thread> workers_;

  bool stopping_ = false; // protected by worker_mutex_
  std::atomic_uint64_t running = 0;
  uint64_t threads;
  uint64_t max_threads;
};

template <typename Task> task_scheduler<Task>::task_scheduler() {
  max_threads = dxmt::thread::hardware_concurrency() * 2;
  workers_.reserve(max_threads);
  threads = 0;
  try {
    for (; threads < 2; ++threads)
      workers_.emplace_back([this]() { worker_func(); });
  } catch (...) {
    // A single worker can run the entire dependency graph. Never unwind
    // through a vector containing a joinable worker.
    if (!threads)
      throw MTLD3DError("Failed to start a shader compiler worker");
    max_threads = threads;
  }
}

template <typename Task> task_scheduler<Task>::~task_scheduler() {
  // Pair the stop predicate with wait() and drain work already accepted.
  // The last active worker can still run dependencies it releases.
  {
    std::lock_guard<dxmt::mutex> lock(worker_mutex_);
    stopping_ = true;
  }
  worker_cond_.notify_all();

  for (auto &worker : workers_)
    worker.join();

  workers_.clear();
}

template <typename Task>
void
task_scheduler<Task>::worker_func() {
  // FIXME: use windows alternative?
  // __pthread_set_qos_class_self_np(__QOS_CLASS_USER_INTERACTIVE, 0);
  struct task_trait<Task> task_trait;
  std::vector<Task> dependents;
  while (true) {
    Task task;
    {
      std::unique_lock<dxmt::mutex> lock(worker_mutex_);

      worker_cond_.wait(lock, [this]() {
        return stopping_ || !task_queue_.empty() || !task_continuation_queue_.empty();
      });

      if (!task_continuation_queue_.empty()) {
        task = task_continuation_queue_.front();
        task_continuation_queue_.pop();
      } else if (!task_queue_.empty()) {
        task = task_queue_.front();
        task_queue_.pop();
      } else {
        break;
      }
    }
    running.fetch_add(1, std::memory_order_relaxed);
    while (true) {
      Task continuation = task_trait.run_task(task);
      if (continuation == task) {
        {
          std::unique_lock<dxmt::mutex> lock(deps_mutex_);
          auto range = task_continuation_.equal_range(continuation);
          for (auto itr = range.first; itr != range.second; ++itr) {
            dependents.push_back(itr->second);
          }
          task_continuation_.erase(range.first, range.second);
          task_trait.set_done(continuation);
        }
        if (dependents.empty())
          break;

        // A shader typically unblocks just one PSO. Run it here without
        // another trip through the queue or waking unrelated workers.
        task = dependents.front();
        if (dependents.size() > 1) {
          size_t wake_limit;
          {
            std::lock_guard<dxmt::mutex> lock(worker_mutex_);
            wake_limit = max_threads;
            for (size_t i = 1; i < dependents.size(); ++i)
              task_continuation_queue_.push(dependents[i]);
          }
          for (size_t i = 1; i < dependents.size() && i < wake_limit; ++i)
            worker_cond_.notify_one();
        }
        dependents.clear();
        continue;
      } else {
        std::unique_lock<dxmt::mutex> lock(deps_mutex_);
        // spurious dependency
        if (task_trait.get_done(continuation)) {
          continue;
        }
        task_continuation_.insert({continuation, task});
      }
      break;
    }
    running.fetch_sub(1, std::memory_order_relaxed);
  }
};

template <typename Task>
void
task_scheduler<Task>::submit(Task task) {
  std::unique_lock<dxmt::mutex> lock(worker_mutex_);
  task_queue_.push(task);

  if (running.load(std::memory_order_relaxed) == threads && threads < max_threads) {
    try {
      workers_.emplace_back([this]() { worker_func(); });
      threads++;
    } catch (...) {
      // The task is already queued. Keep it runnable on the existing pool.
      max_threads = threads;
    }
  }

  lock.unlock();
  worker_cond_.notify_one();
}

}; // namespace dxmt

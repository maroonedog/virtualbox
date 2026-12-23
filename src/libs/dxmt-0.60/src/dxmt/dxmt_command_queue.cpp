#include "dxmt_command_queue.hpp"
#include "Metal.hpp"
#include "dxmt_statistics.hpp"
#include "util_env.hpp"
#include "util_win32_compat.h"
#include <atomic>
#include <cstdio>
#include <exception>

#define ASYNC_ENCODING 1

#if defined(__APPLE__) && defined(DXMT_NATIVE)
extern "C" void VBoxDxmtObserveCompletion(obj_handle_t, void *, void (*)(void *));
#endif

namespace dxmt {

// A diagnostic must never prevent a worker from signalling its fences or
// leaving the queue. Even log formatting can allocate under memory pressure.
template <typename F> static void QueueDiagnostic(F &&write) noexcept {
  try {
    write();
  } catch (...) {
    std::fputs("DXMT: command queue diagnostics unavailable\n", stderr);
  }
}

void *
CommandChunk::allocate_cpu_heap(size_t size, size_t alignment) {
  return queue->AllocateCommandData(size, alignment);
}

CommandQueue::CommandQueue(WMT::Device device) :
    device(device),
    commandQueue(device.newCommandQueue(kCommandChunkCount)),
    staging_allocator({
        device, WMTResourceOptionCPUCacheModeWriteCombined | WMTResourceHazardTrackingModeUntracked |
                    WMTResourceStorageModeShared
    }),
    copy_temp_allocator({device, WMTResourceHazardTrackingModeUntracked | WMTResourceStorageModePrivate}),
    argbuf_allocator({
        device,
        WMTResourceHazardTrackingModeUntracked | WMTResourceCPUCacheModeWriteCombined | WMTResourceStorageModeShared
    }),
    cpu_command_allocator({}),
    reftracker_storage_allocator({}),
    cmd_library(device),
    argument_encoding_ctx(*this, device, cmd_library) {
  for (unsigned i = 0; i < kCommandChunkCount; i++) {
    auto &chunk = chunks[i];
    chunk.queue = this;
    chunk.reset();
  };
#if defined(__APPLE__) && defined(DXMT_NATIVE)
  if (!retirement_.has_capacity())
    throw MTLD3DError("Previous Metal queues have not retired");
#endif
  event = device.newSharedEvent();
  if (!commandQueue || !event)
    throw MTLD3DError("Failed to create the Metal command queue or shared event");

  std::string env = env::getEnvVar("DXMT_CAPTURE_FRAME");

  if (!env.empty()) {
    try {
      capture_state.scheduleNextFrameCapture(std::stoull(env));
    } catch (const std::invalid_argument &) {
    } catch (const std::out_of_range &) {
    }
  }

  // No joinable threads may be left in a partially constructed queue.
  // Create the workers only after the library and all shared state are ready.
  try {
    encodeThread = dxmt::thread([this]() { this->EncodingThread(); });
    finishThread = dxmt::thread([this]() { this->WaitForFinishThread(); });
  } catch (...) {
    if (encodeThread.joinable()) {
      stopped.store(true);
      ready_for_encode++;
      ready_for_encode.notify_one();
      encodeThread.join();
    }
    throw MTLD3DError("Failed to start Metal command workers");
  }
}

#if defined(__APPLE__) && defined(DXMT_NATIVE)
void CommandQueue::Retire(void *owner, void (*schedule)(void *)) {
  // No producer remains. Drain work already submitted to the encoder but do
  // not require a thread to wait for Metal. These two wakeups are sentinels,
  // not additional chunks, and must follow publication of the closing index.
  close_at_.store(CurrentSeqId(), std::memory_order_release);
  ready_for_encode.fetch_add(1, std::memory_order_release);
  ready_for_encode.notify_one();
  ready_for_commit.fetch_add(1, std::memory_order_release);
  ready_for_commit.notify_all();
  retirement_.close(owner, schedule);
}
#endif

CommandQueue::~CommandQueue() {
  QueueDiagnostic([] { TRACE("Destructing command queue"); });
  stopped.store(true);
  ready_for_encode++;
  ready_for_encode.notify_one();
  ready_for_commit++;
  ready_for_commit.notify_one();
  encodeThread.join();
  finishThread.join();
  for (unsigned i = 0; i < kCommandChunkCount; i++) {
    auto &chunk = chunks[i];
    chunk.reset();
  };
  QueueDiagnostic([] { TRACE("Destructed command queue"); });
}

void
CommandQueue::CommitCurrentChunk() {
  auto chunk_id = ready_for_encode.load(std::memory_order_relaxed);
  auto &chunk = chunks[chunk_id % kCommandChunkCount];
  chunk.chunk_id = chunk_id;
  chunk.chunk_event_id = GetNextEventSeqId();
  chunk.frame_ = frame_count;
  auto& statistics = CurrentFrameStatistics();
  statistics.command_buffer_count++;
#if ASYNC_ENCODING
  // Reserve the chunk before publishing it. Even a very short command
  // buffer must not finish and decrement an unaccounted chunk.
  auto t0 = clock::now();
  if (!monitor_.wait([&] {
        return chunk_ongoing.load(std::memory_order_acquire) < kCommandChunkCount - 1;
      })) {
    // This slot was never published. Do not move either sequence or
    // advertise a completion for commands still owned by Metal.
    chunk.reset();
    return;
  }
  chunk_ongoing.fetch_add(1, std::memory_order_relaxed);
  ready_for_encode.fetch_add(1, std::memory_order_release);
  ready_for_encode.notify_one();
  auto t1 = clock::now();
  statistics.commit_interval += (t1 - t0);

#else
  CommitChunkInternal(chunk, ready_for_encode.fetch_add(1, std::memory_order_relaxed));
#endif

  cpu_command_allocator.free_blocks(cpu_coherent.signaledValue());
}

void
CommandQueue::CommitChunkInternal(CommandChunk &chunk, uint64_t seq) {

  auto pool = WMT::MakeAutoreleasePool();

  QueueDiagnostic([&] {
    switch (capture_state.getNextAction(chunk.frame_)) {
    case CaptureState::NextAction::StartCapture: {
      WMTCaptureInfo info;
      auto capture_mgr = WMT::CaptureManager::sharedCaptureManager();
      info.capture_object = device;
      info.destination = WMTCaptureDestinationGPUTraceDocument;
      char filename[1024];
      std::time_t now;
      std::time(&now);
      std::strftime(filename, 1024, "-capture-%H-%M-%S_%m-%d-%y.gputrace", std::localtime(&now));
      auto fileUrl = env::getUnixPath(env::getExeBaseName() + filename);
      WARN("A new capture will be saved to ", fileUrl);
      info.output_url.set(fileUrl.c_str());

      capture_mgr.startCapture(info);
      break;
    }
    case CaptureState::NextAction::StopCapture: {
      auto capture_mgr = WMT::CaptureManager::sharedCaptureManager();
      capture_mgr.stopCapture();
      break;
    }
    case CaptureState::NextAction::Nothing: {
      if (CaptureState::shouldCaptureNextFrame()) {
        capture_state.scheduleNextFrameCapture(chunk.frame_ + 1);
      }
      break;
    }
    }
  });

  // Once encoding aborts, partially recorded state must not be reused.
  // Still hand every chunk to the finish thread to retire CPU and frame fences.
  if (!EncodingFailed()) {
    try {
      auto cmdbuf = commandQueue.commandBuffer();
      if (!cmdbuf)
        throw MTLD3DError("Metal command buffer unavailable");
      chunk.attached_cmdbuf = cmdbuf;
      chunk.encode(chunk.attached_cmdbuf, this->argument_encoding_ctx);
#if defined(__APPLE__) && defined(DXMT_NATIVE)
      VBoxDxmtObserveCompletion(cmdbuf, retirement_.submit(seq), &QueueRetirement<kCommandChunkCount>::complete);
#endif
      cmdbuf.commit();
    } catch (const std::exception &error) {
      chunk.attached_cmdbuf = nullptr;
      FailRecording();
      std::fprintf(stderr, "DXMT: command encoding failed: %s\n", error.what());
    }
  }

  ready_for_commit.fetch_add(1, std::memory_order_release);
  ready_for_commit.notify_all();
}

uint32_t
CommandQueue::EncodingThread() {
#if ASYNC_ENCODING
  QueueDiagnostic([] { env::setThreadName("dxmt-encode-thread"); });
  SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
  uint64_t internal_seq = 1;
  while (!stopped.load()) {
    ready_for_encode.wait(internal_seq, std::memory_order_acquire);
    if (stopped.load())
      break;
#if defined(__APPLE__) && defined(DXMT_NATIVE)
    if (close_at_.load(std::memory_order_acquire) == internal_seq)
      break;
#endif
    // perform...
    auto &chunk = chunks[internal_seq % kCommandChunkCount];
    CommitChunkInternal(chunk, internal_seq);
    internal_seq++;
  }
  QueueDiagnostic([] { TRACE("encoder thread gracefully terminates"); });
#if defined(__APPLE__) && defined(DXMT_NATIVE)
  retirement_.worker_done();
#endif
#endif
  return 0;
}

uint32_t
CommandQueue::WaitForFinishThread() {
  QueueDiagnostic([] { env::setThreadName("dxmt-finish-thread"); });
  SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
  uint64_t internal_seq = 1;
  while (!stopped.load()) {
    ready_for_commit.wait(internal_seq, std::memory_order_acquire);
    if (stopped.load())
      break;
#if defined(__APPLE__) && defined(DXMT_NATIVE)
    if (close_at_.load(std::memory_order_acquire) || !retirement_.wait(internal_seq))
      break;
#endif
    auto &chunk = chunks[internal_seq % kCommandChunkCount];
#if !defined(__APPLE__) || !defined(DXMT_NATIVE)
    if (chunk.attached_cmdbuf && chunk.attached_cmdbuf.status() <= WMTCommandBufferStatusScheduled) {
      chunk.attached_cmdbuf.waitUntilCompleted();
    }
#endif
    auto pool = WMT::MakeAutoreleasePool();
    const auto status = chunk.attached_cmdbuf ? chunk.attached_cmdbuf.status() : WMTCommandBufferStatusNotEnqueued;
    const bool succeeded = status == WMTCommandBufferStatusCompleted;
    if (!events_.retire(chunk.chunk_event_id, succeeded))
      FailRecording();
    if (chunk.visibility_readback)
      chunk.visibility_readback->complete(succeeded);
    QueueDiagnostic([&] {
      if (status == WMTCommandBufferStatusError) {
        ERR("Device error at frame ", chunk.frame_, ": ", chunk.attached_cmdbuf.error().description().getUTF8String());
      }
      if (chunk.attached_cmdbuf) {
        if (auto logs = chunk.attached_cmdbuf.logs()) {
          for (auto &log : logs.elements()) {
            ERR("Frame ", chunk.frame_, ": ", log.description().getUTF8String());
          }
        }
      }
    });

    if (chunk.signal_frame_latency_fence_ != ~0ull)
      frame_latency_fence_.signal(chunk.signal_frame_latency_fence_);

    chunk.reset();
    cpu_coherent.signal(internal_seq);
    chunk_ongoing.fetch_sub(1, std::memory_order_release);
    monitor_.notify();

    staging_allocator.free_blocks(internal_seq);
    copy_temp_allocator.free_blocks(internal_seq);
    argbuf_allocator.free_blocks(internal_seq);

    internal_seq++;
  }
  QueueDiagnostic([] { TRACE("finishing thread gracefully terminates"); });
#if defined(__APPLE__) && defined(DXMT_NATIVE)
  retirement_.worker_done();
#endif
  return 0;
}

void CommandQueue::Retain(uint64_t seq, Allocation* allocaiton) {
  auto &chunk = chunks[seq % kCommandChunkCount];
  auto &tracker = chunk.ref_tracker;
  constexpr size_t block_size = decltype(reftracker_storage_allocator)::block_size;
  while (unlikely(!tracker.track(allocaiton))) {
    auto [temp_buffer, _] = reftracker_storage_allocator.allocate(seq, cpu_coherent.signaledValue(), block_size, 1);
    tracker.addStorage(temp_buffer.ptr, block_size);
  }
};

} // namespace dxmt

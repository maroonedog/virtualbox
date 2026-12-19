"""Exercise DXMT submission, queue exhaustion and delayed event polls without a GPU."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[4] / "libs/dxmt-0.60/src"


def part(path, start, stop):
    source = (ROOT / path).read_text(encoding="utf-8")
    i = source.index(start)
    return source[i:source.index(stop, i)]


queue = "dxmt/dxmt_command_queue.hpp"
query = "d3d11/d3d11_query.hpp"
code = r"""
#include "dxmt_submission.hpp"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <new>
#include <thread>
#include <tuple>
#include <utility>
#define ASYNC_ENCODING 1

namespace dxmt {
using clock = std::chrono::steady_clock;

void *deny(size_t) { return nullptr; }
#define malloc deny
""" + part("dxmt/dxmt_ring_bump_allocator.hpp", "class HostBufferBlockAllocator", "template <typename Allocator") + r"""
#undef malloc
""" + part(query, "enum class QueryState", "struct MTLD3D11EventQuery :") + r"""
struct Query {
""" + part(query, "  void Issue(uint64_t current_seq_id) override", "\n};").replace(" override", "") + r"""
};
""" + part(queue, "constexpr uint32_t kCommandChunkCount", "class CommandQueue;") + r"""
namespace WMT { struct Buffer {}; }
struct CommandQueue {
  struct Chunk {
    uint64_t chunk_id, chunk_event_id, frame_;
    bool discarded = false;
    void reset() { discarded = true; }
  } chunks[kCommandChunkCount]{};
  struct {
    unsigned command_buffer_count = 0;
    clock::duration commit_interval{};
  } statistics;
  struct {
    auto allocate(uint64_t, uint64_t, size_t size, size_t) {
      return std::make_pair(HostBufferBlockAllocator{}.allocate(size), size_t(0));
    }
    void free_blocks(uint64_t) {}
  } cpu_command_allocator;
  struct { uint64_t signaledValue() {return 0;} } cpu_coherent;
  std::atomic_uint64_t ready_for_encode{1}, chunk_ongoing{0};
  SubmissionMonitor monitor_;
  std::atomic_uint64_t ready_for_commit{1};
  uint64_t frame_count = 0, event = 0;
  uint64_t GetNextEventSeqId() { return ++event; }
  auto &CurrentFrameStatistics() { return statistics; }
  void CommitCurrentChunk();
  void *ptr_add(void *ptr, size_t) { assert(ptr); return ptr; }
  CommandQueue *device = this;
  CommandQueue &GetDXMTDevice() { return *this; }
  CommandQueue &queue() { return *this; }
  std::tuple<void *, WMT::Buffer, uint64_t> AllocateStagingBuffer(size_t, size_t) { throw std::bad_alloc(); }
""" + part(queue, "  void\n  WaitCPUFence(", "  // Lifetime barrier only.") + part(queue, "  bool EncodingFailed()", "  const SubmissionEvents &Events") + part(
    queue, "  void *\n  AllocateCommandData(", "  void Retain("
) + part("d3d11/d3d11_context_impl.cpp", "  std::tuple<void *, WMT::Buffer, uint64_t> TryAllocateUpload", "  void UseCopyDestination") + r"""
};
""" + part("dxmt/dxmt_command_queue.cpp", "void\nCommandQueue::CommitCurrentChunk()", "void\nCommandQueue::CommitChunkInternal") + r"""

void exercise() {
  using namespace std::chrono_literals;
  CommandQueue hung;
  for (unsigned i = 1; i < kCommandChunkCount; ++i)
    hung.CommitCurrentChunk();
  auto t = clock::now();
  hung.CommitCurrentChunk();
  assert(clock::now() - t >= 4900ms);
  assert(hung.EncodingFailed() && hung.ready_for_encode == kCommandChunkCount);
  assert(hung.chunk_ongoing == kCommandChunkCount - 1 && hung.chunks[0].discarded);
  for (unsigned i = 1; i < kCommandChunkCount; ++i)
    assert(!hung.chunks[i].discarded);
  hung.CommitCurrentChunk();
  assert(hung.ready_for_encode == kCommandChunkCount);

  hung.ready_for_commit = hung.ready_for_encode.load();
  hung.WaitForIdle(hung.ready_for_encode - 1);

  CommandQueue slow;
  slow.chunk_ongoing = kCommandChunkCount - 1;
  std::thread retire([&] {
    std::this_thread::sleep_for(10ms);
    --slow.chunk_ongoing;
    slow.monitor_.notify();
  });
  slow.CommitCurrentChunk();
  retire.join();
  assert(!slow.EncodingFailed() && slow.ready_for_encode == 2);
  CommandQueue oom, staging;
  assert(!oom.AllocateCommandData(32,16) && oom.EncodingFailed());
  assert(!std::get<0>(staging.TryAllocateUpload(64)) && staging.EncodingFailed());

  SubmissionEvents events;
  Query early, late, before, next;
  early.Issue(10); late.Issue(10); before.Issue(9); next.Issue(12);
  assert(events.retire(9, true));
  assert(early.CheckEventState(events) == EventState::Pending);
  assert(events.retire(11, false));
  assert(early.CheckEventState(events) == EventState::Failed);
  assert(events.retire(13, true));
  assert(early.CheckEventState(events) == EventState::Failed);
  assert(late.CheckEventState(events) == EventState::Failed);
  assert(before.CheckEventState(events) == EventState::Signaled);
  assert(next.CheckEventState(events) == EventState::Signaled);
  late.Issue(12);
  assert(late.CheckEventState(events) == EventState::Signaled);
  for (int i = 0; i < 31; ++i)
    assert(events.retire(14 + i, false));
  assert(!events.retire(45, false));
  assert(events.check(10) == SubmissionEvents::Result::Failed);
}
}
int main() {
  dxmt::exercise();
  puts("DXMT: bounded submit, wakeup, recording failures and event ordering passed");
}
"""

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "probe.cpp"
        path.write_text(code, encoding="utf-8")
        exe = path.with_suffix(".exe")
        include = str(ROOT / "dxmt")
        compiler = (["cl", "/nologo", "/std:c++20", "/EHsc", "/I", include, str(path)]
                    if shutil.which("cl") else
                    ["c++", "-std=c++20", "-pthread", "-I", include, str(path), "-o", str(exe)])
        subprocess.run(compiler, cwd=work, check=True)
        subprocess.run([str(exe)], cwd=work, timeout=15, check=True)

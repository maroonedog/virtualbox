#pragma once

#if defined(__APPLE__) && defined(DXMT_NATIVE)
#include "Metal.hpp"
#include "d3d11_shader.hpp"
#include "../winemetal/unix/vbox_pipeline_archive.h"
#include <CommonCrypto/CommonDigest.h>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <dlfcn.h>
#include <fcntl.h>
#include <limits.h>
#include <mach-o/loader.h>
#include <mutex>
#include <new>
#include <pthread.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <unistd.h>
#include <vector>

namespace dxmt {

// Per-device AIR files and native pipeline archives share a private directory.
// The device joins its compilation workers before closing either writer.
class MetallibCache {
public:
  using Digest = std::array<uint8_t, CC_SHA256_DIGEST_LENGTH>;

  static Digest digest(const void *data, uint32_t size) {
    Digest result;
    CC_SHA256(data, size, result.data());
    return result;
  }

  ~MetallibCache() {
    if (writer_started_) {
      {
        std::lock_guard lock(mutex_);
        stopping_ = true;
      }
      available_.notify_one();
      pthread_join(writer_, nullptr);
    }
    VBoxDxmtCloseArchive(archive_);
    if (directory_ >= 0)
      close(directory_);
  }

  void *pipelineArchive(WMT::Device device) {
    std::call_once(archive_init_, [&] {
      std::call_once(init_, [&] { initialize(device); });
      if (directory_ >= 0)
        archive_ = VBoxDxmtOpenArchive(device.handle, directory_);
    });
    return archive_;
  }

  bool makeKey(WMT::Device device, ManagedShader shader, const ShaderVariant &variant, Digest &key) {
    std::call_once(init_, [&] { initialize(device); });
    if (directory_ < 0)
      return false;

    // Serialize values explicitly: neither pointer identity nor struct padding
    // is stable across processes. All fields have a fixed width on this host.
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);
    auto addDigest = [&](const Digest &value) { CC_SHA256_Update(&ctx, value.data(), value.size()); };
    auto add = [&](uint32_t value) { CC_SHA256_Update(&ctx, &value, sizeof(value)); };
    addDigest(environment_);
    add(3); // Sampler flags and single-mip SRV dimensions for border filtering.
    addDigest(shader->bytecode_digest);
    add(static_cast<uint32_t>(variant.index()));
    std::visit([&](const auto &v) {
      if constexpr (requires { v.input_layout_handle; }) {
        auto layout = reinterpret_cast<ManagedInputLayout>(v.input_layout_handle);
        add(layout != nullptr);
        if (layout) {
          MTL_SHADER_INPUT_LAYOUT_ELEMENT_DESC *elements = nullptr;
          const auto count = layout->input_layout_element(&elements);
          add(layout->input_slot_mask());
          add(count);
          for (uint32_t i = 0; i < count; ++i) {
            const auto &e = elements[i];
            add(e.Index);
            add(e.Slot);
            add(e.Offset);
            add(e.Format);
            add(e.StepFunction);
            add(e.InstanceStepRate);
          }
        }
      }
      if constexpr (requires { v.stream_output_layout_handle; }) {
        auto layout = reinterpret_cast<IMTLD3D11StreamOutputLayout *>(v.stream_output_layout_handle);
        MTL_SHADER_STREAM_OUTPUT_ELEMENT_DESC *elements = nullptr;
        uint32_t strides[4] = {};
        const auto count = layout->GetStreamOutputElements(&elements, strides);
        for (auto stride : strides)
          add(stride);
        add(count);
        for (uint32_t i = 0; i < count; ++i) {
          const auto &e = elements[i];
          add(e.Register);
          add(e.Component);
          add(e.OutputSlot);
          add(e.Offset);
        }
      }
      if constexpr (requires { v.gs_passthrough; }) {
        add(v.gs_passthrough);
        add(v.rasterization_disabled);
      }
      if constexpr (requires { v.sample_mask; }) {
        add(v.sample_mask);
        add(v.dual_source_blending);
        add(v.disable_depth_output);
        add(v.unorm_output_reg_mask);
      }
      if constexpr (requires { v.hull_shader_handle; })
        addDigest(v.hull_shader_handle->bytecode_digest);
      if constexpr (requires { v.vertex_shader_handle; })
        addDigest(v.vertex_shader_handle->bytecode_digest);
      if constexpr (requires { v.geometry_shader_handle; })
        addDigest(v.geometry_shader_handle->bytecode_digest);
      if constexpr (requires { v.index_buffer_format; })
        add(static_cast<uint32_t>(v.index_buffer_format));
      if constexpr (requires { v.strip_topology; })
        add(v.strip_topology);
    }, variant);
    CC_SHA256_Final(key.data(), &ctx);
    return true;
  }

  std::vector<uint8_t> load(const Digest &key) const {
    char name[16];
    slotName(key, name);
    const int fd = openat(directory_, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0)
      return {};
    struct stat st{};
    Header header{};
    std::vector<uint8_t> bytes;
    if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && st.st_uid == geteuid() &&
        st.st_nlink == 1 && !(st.st_mode & 0077) &&
        st.st_size > static_cast<off_t>(sizeof(header)) && st.st_size <= static_cast<off_t>(max_file_size) &&
        read(fd, &header, sizeof(header)) == static_cast<ssize_t>(sizeof(header)) && header.key == key) {
      try {
        bytes.resize(st.st_size - sizeof(header));
      } catch (const std::bad_alloc &) {
        close(fd);
        return {}; // Cache miss. The shader can still compile.
      }
      if (read(fd, bytes.data(), bytes.size()) != static_cast<ssize_t>(bytes.size()) ||
          digest(bytes.data(), static_cast<uint32_t>(bytes.size())) != header.checksum)
        bytes.clear();
    }
    close(fd);
    return bytes;
  }

  // Transfer ownership of a successful compile to a bounded background queue.
  // If persistence is unavailable or busy, the caller releases the bitcode.
  bool enqueue(const Digest &key, sm50_bitcode_t bitcode, uint64_t size) {
    if (!size || size > max_file_size - sizeof(Header))
      return false;
    {
      std::lock_guard lock(mutex_);
      if (pending_.size() >= 16 || stopping_)
        return false;
      if (!writer_started_) {
        if (pthread_create(&writer_, nullptr, writerMain, this) != 0)
          return false;
        writer_started_ = true;
      }
      try {
        pending_.push_back({key, bitcode});
      } catch (const std::bad_alloc &) {
        return false; // The caller still owns the bitcode.
      }
    }
    available_.notify_one();
    return true;
  }

private:
  struct Header { Digest key, checksum; };
  struct Entry { Digest key; sm50_bitcode_t bitcode; };
  // 4096 replaceable slots, at most 1 GiB of published files per user.
  // Collisions evict a slot, but a hit requires the entire key.
  static constexpr size_t max_file_size = 256 * 1024;
  static void slotName(const Digest &key, char (&name)[16]) {
    const unsigned slot = (unsigned(key[0]) << 4) | (key[1] >> 4);
    std::snprintf(name, sizeof(name), "%03x.air", slot);
  }

  void initialize(WMT::Device device) {
    if (getuid() != geteuid() || getgid() != getegid())
      return;
    const char *disabled = std::getenv("VBOX_DXMT_DISABLE_SHADER_CACHE");
    if (disabled && disabled[0] == '1')
      return;

    // Bind entries to the loaded converter's Mach-O UUID, OS and GPU.
    Dl_info image{};
    struct utsname os{};
    if (!dladdr(reinterpret_cast<const void *>(&SM50Compile), &image) || !image.dli_fbase || uname(&os))
      return;
    auto mh = static_cast<const mach_header_64 *>(image.dli_fbase);
    if (mh->magic != MH_MAGIC_64)
      return;
    auto cmd = reinterpret_cast<const load_command *>(mh + 1);
    const uuid_command *uuid = nullptr;
    for (uint32_t i = 0; i < mh->ncmds; ++i) {
      if (cmd->cmd == LC_UUID) {
        uuid = reinterpret_cast<const uuid_command *>(cmd);
        break;
      }
      cmd = reinterpret_cast<const load_command *>(reinterpret_cast<const char *>(cmd) + cmd->cmdsize);
    }
    if (!uuid)
      return;
    std::string identity("VBoxDxMt-AIR-v1");
    identity.append(reinterpret_cast<const char *>(uuid->uuid), sizeof(uuid->uuid));
    identity += std::string("/") + os.version + "/" + os.machine + "/" + device.name().getUTF8String();
    environment_ = digest(identity.data(), static_cast<uint32_t>(identity.size()));

    char path[PATH_MAX];
    const auto length = confstr(_CS_DARWIN_USER_CACHE_DIR, path, sizeof(path));
    if (!length || length > sizeof(path))
      return;
    const int base = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (base < 0)
      return;
    constexpr const char *subdir = "org.virtualbox.dxmt";
    mkdirat(base, subdir, 0700);
    const int dir = openat(base, subdir, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    close(base);
    if (dir < 0)
      return;
    struct stat st{};
    if (fstat(dir, &st) || st.st_uid != geteuid() || (st.st_mode & 0077)) {
      close(dir);
      return;
    }
    directory_ = dir;
  }

  void store(const Entry &entry) {
    MTL_SHADER_BITCODE blob{};
    SM50GetCompiledBitcode(entry.bitcode, &blob);
    Header header{entry.key, digest(blob.Data, static_cast<uint32_t>(blob.Size))};
    char name[16], temp[32];
    slotName(entry.key, name);
    std::snprintf(temp, sizeof(temp), ".%08x%08x.tmp", arc4random(), arc4random());
    const int fd = openat(directory_, temp, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0)
      return;
    const bool complete = write(fd, &header, sizeof(header)) == static_cast<ssize_t>(sizeof(header)) &&
                          write(fd, blob.Data, blob.Size) == static_cast<ssize_t>(blob.Size);
    if (close(fd) || !complete || renameat(directory_, temp, directory_, name))
      unlinkat(directory_, temp, 0);
  }

  static void *writerMain(void *ptr) {
    auto &self = *static_cast<MetallibCache *>(ptr);
    while (true) {
      Entry entry;
      {
        std::unique_lock lock(self.mutex_);
        self.available_.wait(lock, [&] { return self.stopping_ || !self.pending_.empty(); });
        if (self.pending_.empty())
          return nullptr;
        entry = self.pending_.front();
        self.pending_.pop_front();
      }
      self.store(entry);
      SM50DestroyBitcode(entry.bitcode);
    }
  }

  std::once_flag archive_init_;
  void *archive_ = nullptr;
  std::once_flag init_;
  Digest environment_{};
  int directory_ = -1;
  std::mutex mutex_;
  std::condition_variable available_;
  std::deque<Entry> pending_;
  pthread_t writer_{};
  bool writer_started_ = false;
  bool stopping_ = false;
};

} // namespace dxmt
#endif

/* Native macOS pipeline archive support. The C side is built as Objective-C
 * by winemetal_unix.c. Keep archive pointers out of the Wine thunk ABI. */
#pragma once

#ifdef __cplusplus
extern "C" {
#endif
void *VBoxDxmtOpenArchive(obj_handle_t device, int directory);
void VBoxDxmtCloseArchive(void *archive);
obj_handle_t VBoxDxmtNewRenderState(void *archive, obj_handle_t device, const struct WMTRenderPipelineInfo *info,
                                    obj_handle_t *error, int *archive_hit);
obj_handle_t VBoxDxmtNewMeshState(void *archive, obj_handle_t device, const struct WMTMeshRenderPipelineInfo *info,
                                  obj_handle_t *error, int *archive_hit);
obj_handle_t VBoxDxmtNewComputeState(void *archive, obj_handle_t device, obj_handle_t function, obj_handle_t *error, int *archive_hit);
#ifdef __cplusplus
}
#else
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

enum {
  VBoxArchiveSlots = 4,
  VBoxArchiveMaxBytes = 64 * 1024 * 1024,
  VBoxArchiveMaxEntries = 2048,
  VBoxArchiveQueueDepth = 64
};

typedef struct VBoxDxmtArchive {
  NSArray *readers; /* Immutable for the entire lifetime of the device. */
  dispatch_queue_t queue;
  dispatch_semaphore_t capacity;
  int lock_fd;
  NSURL *output;
  /* Mutated only on queue. Never add to an archive being searched. */
  id<MTLBinaryArchive> writer;
  unsigned added;
  unsigned saved;
  BOOL full;
} VBoxDxmtArchive;

static BOOL
vboxValidArchive(const char *path, struct stat *st) {
  return lstat(path, st) == 0 && S_ISREG(st->st_mode) && st->st_uid == geteuid() &&
         st->st_nlink == 1 && !(st->st_mode & 0077) &&
         st->st_size > 0 && st->st_size <= VBoxArchiveMaxBytes;
}

/* Do not rewrite a memory-mapped archive. Publish a complete new generation
 * with a same-directory rename and retain the previous one on any error. */
static void
vboxSaveArchive(VBoxDxmtArchive *cache) {
  if (!cache->queue || !cache->writer || cache->added == cache->saved || cache->full)
    return;

  NSURL *folder = [cache->output URLByDeletingLastPathComponent];
  NSString *name = [NSString stringWithFormat:@".pso-%@.metallib", [NSUUID UUID].UUIDString];
  NSURL *temp = [folder URLByAppendingPathComponent:name];
  const char *path = temp.fileSystemRepresentation;
  const char *destination = cache->output.fileSystemRepresentation;
  if (!path || !destination) {
    cache->full = YES;
    return;
  }
  NSError *error = nil;
  struct stat st;
  if ([cache->writer serializeToURL:temp error:&error] && chmod(path, 0600) == 0 &&
      vboxValidArchive(path, &st) && rename(path, destination) == 0) {
    cache->saved = cache->added;
  } else {
    unlink(path);
    cache->full = YES;
  }
}

void *
VBoxDxmtOpenArchive(obj_handle_t handle, int directory) {
  @autoreleasepool {
    char path[PATH_MAX];
    const char *disabled = getenv("VBOX_DXMT_DISABLE_PIPELINE_CACHE");
    if ((disabled && disabled[0] == '1') || directory < 0 || fcntl(directory, F_GETPATH, path) < 0)
      return NULL;
    id<MTLDevice> device = (id<MTLDevice>)handle;
    VBoxDxmtArchive *cache = calloc(1, sizeof(*cache));
    if (!cache)
      return NULL;
    NSURL *folder = [NSURL fileURLWithFileSystemRepresentation:path isDirectory:YES relativeToURL:nil];
    NSMutableArray *archives = [NSMutableArray arrayWithCapacity:VBoxArchiveSlots];
    NSURL *target = nil;
    time_t oldest = 0;

    /* On Apple silicon, Metal's airntSerializeToURL:options:error: can
     * fault inside the VM process before returning an NSError. Keep existing
     * archives readable but do not create a writer queue by default. This
     * covers both asynchronous checkpoints and the final save on close. */
    cache->lock_fd = -1;
    const char *writes = getenv("VBOX_DXMT_EXPERIMENTAL_PIPELINE_WRITES");
    if (writes && strcmp(writes, "1") == 0)
      cache->lock_fd = openat(directory, "pipeline.lock", O_CREAT | O_RDWR | O_NOFOLLOW | O_CLOEXEC, 0600);
    struct stat lock_stat;
    if (cache->lock_fd >= 0 &&
        (fstat(cache->lock_fd, &lock_stat) || !S_ISREG(lock_stat.st_mode) ||
         lock_stat.st_uid != geteuid() || lock_stat.st_nlink != 1 ||
         flock(cache->lock_fd, LOCK_EX | LOCK_NB) != 0)) {
      close(cache->lock_fd);
      cache->lock_fd = -1;
    }
    for (unsigned slot = 0; slot < VBoxArchiveSlots; ++slot) {
      NSString *name = [NSString stringWithFormat:@"pipeline-%u.metallib", slot];
      NSURL *url = [folder URLByAppendingPathComponent:name];
      struct stat st;
      id<MTLBinaryArchive> reader = nil;
      if (vboxValidArchive(url.fileSystemRepresentation, &st)) {
        MTLBinaryArchiveDescriptor *desc = [[MTLBinaryArchiveDescriptor alloc] init];
        desc.url = url;
        NSError *error = nil;
        reader = [device newBinaryArchiveWithDescriptor:desc error:&error];
        [desc release];
      }
      if (reader) {
        [archives addObject:reader];
        [reader release];
        if (!target || st.st_mtime < oldest) {
          target = url;
          oldest = st.st_mtime;
        }
      } else {
        target = url;
        oldest = 0;
      }
    }
    cache->readers = [archives copy];
    if (cache->lock_fd >= 0 && target) {
      cache->output = [target retain];
      cache->queue = dispatch_queue_create("org.virtualbox.dxmt.archive",
          dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL, QOS_CLASS_UTILITY, 0));
      cache->capacity = dispatch_semaphore_create(VBoxArchiveQueueDepth);
    }
    return cache;
  }
}

/* The device joins all compilation workers before destroying this cache. */
void
VBoxDxmtCloseArchive(void *opaque) {
  VBoxDxmtArchive *cache = opaque;
  if (!cache)
    return;
  if (cache->queue) {
    dispatch_sync(cache->queue, ^{
      @autoreleasepool {
        vboxSaveArchive(cache);
        [cache->writer release];
      }
    });
    dispatch_release(cache->capacity);
    dispatch_release(cache->queue);
    [cache->output release];
  }
  if (cache->lock_fd >= 0)
    close(cache->lock_fd);
  [cache->readers release];
  free(cache);
}

static void
vboxRecordPipeline(VBoxDxmtArchive *cache, id<MTLDevice> device,
                   MTLRenderPipelineDescriptor *render, MTLComputePipelineDescriptor *compute,
                   MTLMeshRenderPipelineDescriptor *mesh) {
  if (!cache || !cache->queue || dispatch_semaphore_wait(cache->capacity, DISPATCH_TIME_NOW))
    return;
  /* dispatch_async copies this block and retains the finalized descriptors.
   * They must not carry references to the read-only archives. */
  dispatch_async(cache->queue, ^{
    @autoreleasepool {
      if (!cache->full && cache->added < VBoxArchiveMaxEntries) {
        NSError *error = nil;
        if (!cache->writer) {
          MTLBinaryArchiveDescriptor *desc = [[MTLBinaryArchiveDescriptor alloc] init];
          cache->writer = [device newBinaryArchiveWithDescriptor:desc error:&error];
          [desc release];
          if (!cache->writer)
            cache->full = YES;
        }
        BOOL added = NO;
        if (render)
          added = [cache->writer addRenderPipelineFunctionsWithDescriptor:render error:&error];
        else if (compute)
          added = [cache->writer addComputePipelineFunctionsWithDescriptor:compute error:&error];
#if __MAC_OS_X_VERSION_MAX_ALLOWED >= 150000
        else if (mesh) {
          if (@available(macOS 15.0, *))
            added = [cache->writer addMeshRenderPipelineFunctionsWithDescriptor:mesh error:&error];
        }
#endif
        if (added) {
          ++cache->added;
          /* Checkpoint geometrically to avoid repeatedly writing a growing file. */
          if ((cache->added & (cache->added - 1)) == 0)
            vboxSaveArchive(cache);
        }
      }
    }
    dispatch_semaphore_signal(cache->capacity);
  });
}

static id<MTLRenderPipelineState>
vboxNewRenderState(VBoxDxmtArchive *cache, id<MTLDevice> device,
                   MTLRenderPipelineDescriptor *descriptor, NSError **error, int *archive_hit) {
  if (cache && cache->readers.count) {
    descriptor.binaryArchives = cache->readers;
    id<MTLRenderPipelineState> hit =
        [device newRenderPipelineStateWithDescriptor:descriptor
                                            options:MTLPipelineOptionFailOnBinaryArchiveMiss
                                         reflection:NULL error:NULL];
    descriptor.binaryArchives = nil;
    if (hit) {
      *archive_hit = 1;
      return hit;
    }
  }
  id<MTLRenderPipelineState> state = [device newRenderPipelineStateWithDescriptor:descriptor error:error];
  if (state)
    vboxRecordPipeline(cache, device, descriptor, nil, nil);
  return state;
}

static id<MTLRenderPipelineState>
vboxNewMeshState(VBoxDxmtArchive *cache, id<MTLDevice> device,
                 MTLMeshRenderPipelineDescriptor *descriptor, NSError **error, int *archive_hit) {
#if __MAC_OS_X_VERSION_MAX_ALLOWED >= 150000
  if (@available(macOS 15.0, *)) {
    if (cache && cache->readers.count) {
      descriptor.binaryArchives = cache->readers;
      id<MTLRenderPipelineState> hit =
          [device newRenderPipelineStateWithMeshDescriptor:descriptor
                                                  options:MTLPipelineOptionFailOnBinaryArchiveMiss
                                               reflection:NULL error:NULL];
      descriptor.binaryArchives = nil;
      if (hit) {
        *archive_hit = 1;
        return hit;
      }
    }
  }
#endif
  id<MTLRenderPipelineState> state = [device newRenderPipelineStateWithMeshDescriptor:descriptor
                                                                              options:MTLPipelineOptionNone
                                                                           reflection:NULL error:error];
#if __MAC_OS_X_VERSION_MAX_ALLOWED >= 150000
  if (@available(macOS 15.0, *)) {
    if (state)
      vboxRecordPipeline(cache, device, nil, nil, descriptor);
  }
#endif
  return state;
}

obj_handle_t
VBoxDxmtNewComputeState(void *opaque, obj_handle_t handle, obj_handle_t function, obj_handle_t *error, int *archive_hit) {
  @autoreleasepool {
    VBoxDxmtArchive *cache = opaque;
    id<MTLDevice> device = (id<MTLDevice>)handle;
    MTLComputePipelineDescriptor *descriptor = [[MTLComputePipelineDescriptor alloc] init];
    descriptor.computeFunction = (id<MTLFunction>)function;
    id<MTLComputePipelineState> state = nil;
    NSError *err = nil;
    if (cache && cache->readers.count) {
      descriptor.binaryArchives = cache->readers;
      state = [device newComputePipelineStateWithDescriptor:descriptor
                                                   options:MTLPipelineOptionFailOnBinaryArchiveMiss
                                                reflection:NULL error:NULL];
      descriptor.binaryArchives = nil;
      *archive_hit = state != nil;
    }
    if (!state) {
      state = [device newComputePipelineStateWithDescriptor:descriptor
                                                   options:MTLPipelineOptionNone
                                                reflection:NULL error:&err];
      if (state)
        vboxRecordPipeline(cache, device, nil, descriptor, nil);
    }
    [descriptor release];
    *error = (obj_handle_t)[err retain];
    return (obj_handle_t)state;
  }
}

#endif /* !__cplusplus */

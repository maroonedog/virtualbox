/* SPDX-License-Identifier: GPL-3.0-only
 * Exercise the production archive lifecycle without a GPU. Metal's serializer
 * crashed in the VM process, so count calls on a stand-in instead of invoking it.
 */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <dispatch/dispatch.h>

typedef uintptr_t obj_handle_t;
struct WMTRenderPipelineInfo;
struct WMTMeshRenderPipelineInfo;
#include "vbox_pipeline_archive.h"

@interface ArchiveProbe : NSObject {
@public
  unsigned writers, additions, saves;
}
@end

@implementation ArchiveProbe
- (id)newBinaryArchiveWithDescriptor:(MTLBinaryArchiveDescriptor *)desc error:(NSError **)error {
  if (!desc.url)
    ++writers;
  return [self retain];
}

- (BOOL)addRenderPipelineFunctionsWithDescriptor:(MTLRenderPipelineDescriptor *)desc error:(NSError **)error {
  ++additions;
  return YES;
}
- (BOOL)addComputePipelineFunctionsWithDescriptor:(MTLComputePipelineDescriptor *)desc error:(NSError **)error {
  ++additions;
  return YES;
}
- (BOOL)addMeshRenderPipelineFunctionsWithDescriptor:(MTLMeshRenderPipelineDescriptor *)desc error:(NSError **)error {
  ++additions;
  return YES;
}

- (BOOL)serializeToURL:(NSURL *)url error:(NSError **)error {
  ++saves;
  NSString *text = [NSString stringWithFormat:@"%u", additions];
  BOOL ok = [text writeToURL:url atomically:NO encoding:NSUTF8StringEncoding error:error];
  /* Simulate an error after creating a partial file. */
  return ok && !getenv("TEST_FAIL_ARCHIVE_SAVE");
}
@end

int main(void) {
  @autoreleasepool {
    int dir = open(".", O_RDONLY | O_DIRECTORY);
    if (dir < 0)
      return 1;
    ArchiveProbe *probe = [[ArchiveProbe alloc] init];
    VBoxDxmtArchive *cache = VBoxDxmtOpenArchive((obj_handle_t)probe, dir);
    if (!cache) {
      puts("disabled");
    } else {
      id<MTLDevice> device = (id<MTLDevice>)probe;
      unsigned readers = (unsigned)cache->readers.count;
      int queued = cache->queue != NULL;
      /* Entries 1 and 2 trigger checkpoints. Entry 3 is pending at close. */
      vboxRecordPipeline(cache, device, [[[MTLRenderPipelineDescriptor alloc] init] autorelease], nil, nil);
      vboxRecordPipeline(cache, device, nil, [[[MTLComputePipelineDescriptor alloc] init] autorelease], nil);
      vboxRecordPipeline(cache, device, nil, nil, [[[MTLMeshRenderPipelineDescriptor alloc] init] autorelease]);
      if (cache->queue)
        dispatch_sync(cache->queue, ^{});
      unsigned checkpoints = probe->saves;
      VBoxDxmtCloseArchive(cache);
      printf("%u %d %u %u %u %u\n", readers, queued, probe->writers, probe->additions, checkpoints, probe->saves);
    }
    [probe release];
    close(dir);
  }
  return 0;
}

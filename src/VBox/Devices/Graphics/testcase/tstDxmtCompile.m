/* SPDX-License-Identifier: GPL-3.0-only
 * Run the native bridge against a recording encoder, without a GPU or VM.
 */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <assert.h>
#define DXMT_NATIVE 1
#define VBOX 1
#include "winemetal_thunks.h"
typedef int NTSTATUS;
#define STATUS_SUCCESS 0
#include "compute.inc"

static unsigned released;
@interface ErrorMarker : NSObject
@end
@implementation ErrorMarker
- (void)dealloc {
  ++released;
  [super dealloc];
}
@end

@interface ComputeProbe : NSObject {
@public
  unsigned binds, groups, threads, indirect, fences;
}
@end
@implementation ComputeProbe
- (id<MTLComputePipelineState>)newComputePipelineStateWithFunction:(id<MTLFunction>)function error:(NSError **)error {
  *error = (NSError *)[[[ErrorMarker alloc] init] autorelease];
  return nil;
}
- (void)setComputePipelineState:(id<MTLComputePipelineState>)pipeline {
  assert(pipeline);
  ++binds;
}
- (void)dispatchThreadgroups:(MTLSize)size threadsPerThreadgroup:(MTLSize)group {
  assert(group.width == 8);
  ++groups;
}
- (void)dispatchThreads:(MTLSize)size threadsPerThreadgroup:(MTLSize)group {
  assert(group.width == 8);
  ++threads;
}
- (void)dispatchThreadgroupsWithIndirectBuffer:(id<MTLBuffer>)buffer
                         indirectBufferOffset:(NSUInteger)offset threadsPerThreadgroup:(MTLSize)group {
  assert(group.width == 8);
  ++indirect;
}
- (void)updateFence:(id<MTLFence>)fence {
  ++fences;
}
@end

int main(void) {
  @autoreleasepool {
    ComputeProbe *probe = [[[ComputeProbe alloc] init] autorelease];
    struct unixcall_mtldevice_newcomputepso call = {.device = (obj_handle_t)probe};
    @autoreleasepool {
      _MTLDevice_newComputePipelineState(&call);
    }
    assert(!call.ret_pso && call.ret_error && !released);
    [(id)call.ret_error release];
    assert(released == 1);

    struct wmtcmd_compute_setpso valid = {.type = WMTComputeCommandSetPSO, .pso = (obj_handle_t)probe,
                                          .threadgroup_size = {8, 1, 1}};
    struct wmtcmd_compute_dispatch groups = {.type = WMTComputeCommandDispatch, .size = {1, 1, 1}};
    struct wmtcmd_compute_dispatch threads = {.type = WMTComputeCommandDispatchThreads, .size = {1, 1, 1}};
    struct wmtcmd_compute_dispatch_indirect indirect = {.type = WMTComputeCommandDispatchIndirect};
    struct wmtcmd_compute_fence_op fence = {.type = WMTComputeCommandUpdateFence};
    struct wmtcmd_compute_setpso failed = valid, restored = valid;
    struct wmtcmd_compute_dispatch before = groups, after = groups;
    valid.next.ptr = &before;
    before.next.ptr = &failed;
    failed.next.ptr = &groups;
    groups.next.ptr = &threads;
    threads.next.ptr = &indirect;
    indirect.next.ptr = &fence;
    fence.next.ptr = &restored;
    restored.next.ptr = &after;
    struct unixcall_generic_obj_cmd_noret args = {.encoder = (obj_handle_t)probe, .cmd_head = {&valid}};

    failed.pso = 0;
    _MTLComputeCommandEncoder_encodeCommands(&args);
    assert(probe->binds == 2 && probe->groups == 2 && !probe->threads && !probe->indirect && probe->fences == 1);
    failed.pso = valid.pso;
    failed.threadgroup_size.height = 0;
    _MTLComputeCommandEncoder_encodeCommands(&args);
    assert(probe->binds == 4 && probe->groups == 4 && !probe->threads && !probe->indirect && probe->fences == 2);
    failed.threadgroup_size.height = 1;
    _MTLComputeCommandEncoder_encodeCommands(&args);
    assert(probe->binds == 7 && probe->groups == 7 && probe->threads == 1 && probe->indirect == 1 && probe->fences == 3);
  }
  return 0;
}

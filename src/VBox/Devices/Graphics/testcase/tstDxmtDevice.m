/* SPDX-License-Identifier: GPL-3.0-only
 * Standalone process for the packaged DXMT library. No VM or guest required.
 */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>

/* D3D11CreateDevice ABI as exported by the native arm64 bridge. */
typedef int32_t (*CreateDevice)(void *, uint32_t, void *, uint32_t, const uint32_t *,
                                uint32_t, uint32_t, void **, uint32_t *, void **);

int main(int argc, const char **argv)
{
    @autoreleasepool
    {
        if (argc != 2)
            return 2;
        void *module = dlopen(argv[1], RTLD_LOCAL | RTLD_NOW);
        CreateDevice create = module ? (CreateDevice)dlsym(module, "D3D11CreateDevice") : NULL;
        if (!create)
        {
            fprintf(stderr, "DXMT load failed: %s\n", dlerror());
            return 1;
        }
        id<MTLDevice> gpu = MTLCreateSystemDefaultDevice();
        if (!gpu)
            return 77;

        /* Same hardware driver, BGRA support, feature levels and SDK as dxDeviceCreate. */
        const uint32_t levels[] = {0xb100, 0xb000};
        uint32_t level = 0;
        void *device = NULL;
        void *context = NULL;
        int32_t hr = create(NULL, 1, NULL, 0x20, levels, 2, 7, &device, &level, &context);
        printf("DXMT device probe: GPU=%s hr=%#x feature=%#x device=%d context=%d\n",
               gpu.name.UTF8String, (unsigned)hr, level, device != NULL, context != NULL);
        if (hr != 0 || !device || !context || (level != levels[0] && level != levels[1]))
            return 1;
        /* Do not unload live bridge code. This isolated process tests startup only. */
        return 0;
    }
}

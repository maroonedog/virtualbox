"""Build-free checks for DXMT uploads, guest memory layout and query batching."""
from pathlib import Path
import re
import unittest


GRAPHICS = Path(__file__).resolve().parents[1]
DX = (GRAPHICS / "DevVGA-SVGA3d-dx-dx11.cpp").read_text(encoding="utf-8")
CMD = (GRAPHICS / "DevVGA-SVGA-cmd.cpp").read_text(encoding="utf-8")


def body(source, name):
    start = re.search(r"\b" + name + r"\([^;{}]*\)\s*\{", source).end()
    return source[start:source.index("\n}", start)]


class DxmtTransfers(unittest.TestCase):
    def test_direct_upload(self):
        direct = body(DX, "vmsvga3dBackUploadTexture2D")
        self.assertLess(direct.index("vmsvgaR3ClipBox("), direct.index("cbRead ="))
        self.assertLess(direct.index("cbRead <= pBuffer->cbRow - offBuffer"), direct.index("->UpdateSubresource("))
        self.assertNotIn("->Map(", direct)
        self.assertIn("D3D11CalcSubresource(pImage->mipmap, pImage->face, pSurface->cLevels)", direct)
        formats = body(DX, "dxCanUploadColor2D")
        for guard in ("VMSVGA3D_RESTYPE_TEXTURE_2D", "D3D11_USAGE_DEFAULT", "multiSampleCount > 1",
                      "cbPitchBlock != 4", "cbBlock != 4"):
            self.assertIn(guard, formats)
        transfer = body(CMD, "vmsvga3dCmdDXTransferFromBuffer")
        self.assertRegex(transfer, r"if \(rc != VERR_NOT_SUPPORTED\)\s*\{\s*vmsvga3dSurfaceUnmap\([^;]+;\s*return rc;")
        self.assertLess(transfer.index("pfnUploadTexture2D("), transfer.index("&imageSurface, &pCmd->destBox, VMSVGA3D_"))

    def test_source_span(self):
        # Compare the last byte required by a pitched source against row-by-row bounds.
        for offset in (0, 16, 125):
            for width in (1, 7, 64):
                for rows in (1, 2, 33):
                    row = width * 4
                    for pitch in (row, row + 12, 0xffffffff):
                        end = offset + (rows - 1) * pitch + row
                        for size in (0, offset, end - 1, end, end + 13):
                            allowed = offset <= size and (rows - 1) * pitch + row <= size - offset
                            self.assertEqual(allowed, all(offset + y * pitch + row <= size for y in range(rows)))

    def test_slice_transfer(self):
        transfer = body(CMD, "vmsvgaR3TransferSurfaceLevel")
        self.assertIn("map.cbRowPitch == dims.cbRow", transfer)
        self.assertIn("(uint32_t)dims.cbPitch == dims.cbRow", transfer)
        self.assertIn("cbSpan > pMob->Gbo.cbTotal - offLast", transfer)
        self.assertIn("map.box.d && RT_SUCCESS(rc)", transfer)
        self.assertIn("RT_SUCCESS(rc) && enmTransfer == SVGA3D_WRITE_HOST_VRAM", transfer)
        for row_bytes, rows in ((4, 1), (7, 9), (256, 33), (4096, 8)):
            for guest_pitch in (row_bytes, row_bytes + 8):
                for host_pitch in (row_bytes, row_bytes + 4):
                    tight = row_bytes == guest_pitch == host_pitch
                    source = bytes(range(256)) * (1 + (37 + guest_pitch * rows * 3) // 256)
                    expected = bytearray([0x5a] * (host_pitch * rows * 3 + 64))
                    actual = expected.copy()
                    for z in range(3):
                        src = 37 + z * rows * guest_pitch
                        dst = 19 + z * rows * host_pitch
                        for y in range(rows):
                            a, b = src + y * guest_pitch, dst + y * host_pitch
                            expected[b:b + row_bytes] = source[a:a + row_bytes]
                        count, size = (1, rows * row_bytes) if tight else (rows, row_bytes)
                        for y in range(count):
                            a, b = src + y * guest_pitch, dst + y * host_pitch
                            actual[b:b + size] = source[a:a + size]
                    self.assertEqual(actual, expected)

    def test_slice_bounds(self):
        for row, pitch in ((64, 64), (64, 256), (16, 0xffffffff)):
            for rows in (1, 3, 64):
                for depth in (1, 5):
                    stride = pitch * rows + 16
                    last = 31 + (depth - 1) * stride
                    span = (rows - 1) * pitch + row
                    for size in (0, last + span - 1, last + span, 0xffffffff):
                        fits = last <= size and span <= size - last
                        self.assertEqual(fits, all(31 + z * stride + y * pitch + row <= size
                                                   for z in range(depth) for y in range(rows)))

    def test_partial_update(self):
        mapping = body(DX, "vmsvga3dBackSurfaceMap")
        start = mapping.index("enmMapType == VMSVGA3D_SURFACE_MAP_WRITE && pBox")
        update = mapping[start:mapping.index("switch (enmMapType)", start)]
        self.assertIn("dxCanUploadColor2D(pSurface)", update)
        self.assertIn("VMSVGA3D_MAP_F_DYNAMIC_INTERMEDIATE | VMSVGA3D_MAP_F_EXACT_REGION", update)

    def test_query_batch(self):
        check = body(DX, "dxCheckQueryCompletion")
        self.assertIn("D3D11_ASYNC_GETDATA_DONOTFLUSH", check)
        self.assertIn("fSubmitQueries = true", body(DX, "vmsvga3dBackDXEndQuery"))
        tasks = body(DX, "vmsvga3dBackProcessPendingTasks")
        self.assertEqual(tasks.count("->Flush()"), 1)
        self.assertLess(tasks.index("fSubmitQueries = false"), tasks.index("->Flush()"))
        self.assertLess(tasks.index("->Flush()"), tasks.index("RTListForEachSafe("))
        self.assertIn("nsQueryBatch < UINT64_C(5000000)", tasks)
        self.assertIn("pQueryResult, pcbOut, 0)", body(DX, "vmsvga3dBackDXEndQuerySync"))


if __name__ == "__main__":
    unittest.main()

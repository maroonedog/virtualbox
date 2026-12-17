"""Build-free source checks and disk-format models for the native DXMT cache."""
from hashlib import sha256
from pathlib import Path
import re
import tempfile
import unittest


D3D = Path(__file__).resolve().parents[4] / "libs/dxmt-0.60/src/d3d11"
CACHE = (D3D / "d3d11_metallib_cache.hpp").read_text(encoding="utf-8")
SHADER = (D3D / "d3d11_shader.cpp").read_text(encoding="utf-8")
VARIANTS = (D3D / "d3d11_shader.hpp").read_text(encoding="utf-8")
PIPELINES = (D3D / "d3d11_pipeline_cache.cpp").read_text(encoding="utf-8")


def encode(key, payload):
    return key + sha256(payload).digest() + payload


def decode(key, record):
    if 64 < len(record) <= 256 * 1024 and record[:32] == key:
        if sha256(record[64:]).digest() == record[32:64]:
            return record[64:]
    return None


class DiskCache(unittest.TestCase):
    def test_variant_fields_have_stable_inputs(self):
        key = CACHE.split("bool makeKey(", 1)[1].split("std::vector<uint8_t> load(", 1)[0]
        fields = set(re.findall(r"rhs\.(\w+)", VARIANTS))
        self.assertEqual(fields, set(re.findall(r"\bv\.(\w+)", key)))
        self.assertIn("shader->bytecode_digest", key)
        self.assertIn("variant.index()", key)
        self.assertNotRegex(key, r"add\(v\.\w+_handle\)")
        for stage in ("vertex", "hull", "geometry"):
            self.assertIn(f"v.{stage}_shader_handle->bytecode_digest", key)
        for field in ("Index", "Slot", "Offset", "Format", "StepFunction", "InstanceStepRate",
                      "Register", "Component", "OutputSlot"):
            self.assertIn(f"add(e.{field})", key)
        self.assertIn("add(stride)", key)
        self.assertIn("add(layout->input_slot_mask())", key)

    def test_identity_and_opt_out(self):
        self.assertIn("MetallibCache::digest(pBytecode, BytecodeLength)", PIPELINES)
        for field in ("LC_UUID", "os.version", "os.machine", "device.name()", "VBOX_DXMT_DISABLE_SHADER_CACHE"):
            self.assertIn(field, CACHE)
        self.assertIn("addDigest(environment_)", CACHE)

    def test_metal_rejection_falls_through_to_compile(self):
        task = SHADER.split("IMTLThreadpoolWork *RunThreadpoolWork()", 1)[1].split("bool GetIsDone()", 1)[0]
        before, after = task.split("compile_result = proc(")
        self.assertLess(before.index("cache->load(key)"), before.index("device.newLibrary("))
        self.assertIn("if (!load_error && cached)", before)
        self.assertRegex(before, r"function_ = cached.newFunction\(.+;\s+if \(function_\) \{[^}]*return this;")
        self.assertEqual(before.count("return this;"), 1)
        self.assertLess(after.index("library.newFunction("), after.index("cacheable && function_ && cache->enqueue"))
        self.assertLess(after.index("cache->enqueue"), after.index("SM50DestroyBitcode("))

    def test_worker_ownership_and_limits(self):
        self.assertIn("pending_.size() >= 16", CACHE)
        self.assertIn("max_file_size = 256 * 1024", CACHE)
        self.assertIn("size > max_file_size - sizeof(Header)", CACHE)
        self.assertIn("pthread_join(writer_", CACHE)
        self.assertLess(CACHE.index("self.store(entry)"), CACHE.index("SM50DestroyBitcode(entry.bitcode)"))
        self.assertNotIn("write(", SHADER)
        self.assertIn("header.key == key", CACHE)
        self.assertIn("!= header.checksum", CACHE)
        self.assertIn("S_ISREG(st.st_mode)", CACHE)
        self.assertIn("st.st_uid == geteuid()", CACHE)
        self.assertIn("O_NOFOLLOW", CACHE)
        self.assertIn("renameat(directory_, temp, directory_, name)", CACHE)

    def test_record_model_corruption_and_bounds(self):
        key = sha256(b"variant").digest()
        record = encode(key, b"metallib")
        for pos in range(len(record)):
            changed = bytearray(record)
            changed[pos] ^= 1
            self.assertIsNone(decode(key, changed))
            self.assertIsNone(decode(key, record[:pos]))
        self.assertIsNone(decode(key, encode(key, b"")))
        largest = b"x" * (256 * 1024 - 64)
        self.assertEqual(decode(key, encode(key, largest)), largest)
        self.assertIsNone(decode(key, encode(key, largest + b"x")))

    def test_record_model_reopen_and_slot_collision(self):
        first = sha256(b"vertex").digest()
        second = first[:2] + sha256(b"other").digest()[2:]
        self.assertEqual(first.hex()[:3], second.hex()[:3])
        with tempfile.TemporaryDirectory() as root:
            slot = Path(root) / (first.hex()[:3] + ".air")
            temp = Path(root) / "new.tmp"
            slot.write_bytes(encode(first, b"old"))
            temp.write_bytes(encode(second, b"new"))
            self.assertEqual(decode(first, slot.read_bytes()), b"old")
            self.assertIsNone(decode(second, slot.read_bytes()))
            temp.replace(slot)
            self.assertIsNone(decode(first, slot.read_bytes()))
            self.assertEqual(decode(second, slot.read_bytes()), b"new")

    def test_pipeline_registration_and_empty_layout(self):
        device = (D3D / "d3d11_device.cpp").read_text(encoding="utf-8")
        for table in ("pipelines_", "pipelines_gs_", "pipelines_ts_", "pipelines_cs_"):
            self.assertIn(f"{table}.try_emplace(", PIPELINES + device)
        tess = SHADER.split("ShaderVariantTessellationVertex variant)", 1)[1].split("SM50CompileTessellation", 1)[0]
        self.assertIn("ia_layout{}", tess)
        self.assertLess(tess.index("if (auto layout"), tess.index("layout->input_slot_mask()"))


if __name__ == "__main__":
    unittest.main()

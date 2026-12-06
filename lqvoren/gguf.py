"""Reads the metadata of a GGUF model file (for the engines that load GGUF), never the weights.

Drafted by the local Inkling 2 Mini, reviewed and tested by Claude.
"""
import os
import re
import struct
import tempfile


class GGUFError(Exception):
    pass


_FIXED_SIZE = {
    0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8,
}
_KNOWN_SCALAR = {0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12}
_MAX_STRING = 16 * 1024 * 1024
_MAX_KV = 100000


def _read_exact(f, n):
    data = f.read(n)
    if len(data) != n:
        raise GGUFError("truncated file")
    return data


def _read_uint32(f):
    return struct.unpack("<I", _read_exact(f, 4))[0]


def _read_uint64(f):
    return struct.unpack("<Q", _read_exact(f, 8))[0]


def _check_pos(f, max_bytes, file_size):
    pos = f.tell()
    if pos > max_bytes:
        raise GGUFError("exceeds max_bytes")
    if pos > file_size:
        raise GGUFError("truncated file")


def _read_string(f, max_bytes, file_size):
    length = _read_uint64(f)
    if length > _MAX_STRING:
        raise GGUFError("string too long")
    data = _read_exact(f, length)
    _check_pos(f, max_bytes, file_size)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise GGUFError("invalid utf-8 string")


def _skip_array(f, elem_type, count, max_bytes, file_size):
    if elem_type == 8:
        if count > file_size // 8:
            raise GGUFError("truncated array")
        for _ in range(count):
            _read_string(f, max_bytes, file_size)
    elif elem_type == 9:
        if count > file_size // 12:
            raise GGUFError("truncated array")
        for _ in range(count):
            _skip_array_value(f, max_bytes, file_size)
    else:
        elem_size = _FIXED_SIZE.get(elem_type)
        if elem_size is None:
            raise GGUFError("unknown array element type")
        new_pos = f.tell() + count * elem_size
        if new_pos > file_size or new_pos > max_bytes:
            raise GGUFError("truncated array")
        f.seek(new_pos)


def _skip_array_value(f, max_bytes, file_size):
    elem_type = _read_uint32(f)
    count = _read_uint64(f)
    _check_pos(f, max_bytes, file_size)
    _skip_array(f, elem_type, count, max_bytes, file_size)


def _read_value(f, vtype, max_bytes, file_size):
    if vtype == 0:
        return _read_exact(f, 1)[0]
    if vtype == 1:
        return struct.unpack("<b", _read_exact(f, 1))[0]
    if vtype == 2:
        return struct.unpack("<H", _read_exact(f, 2))[0]
    if vtype == 3:
        return struct.unpack("<h", _read_exact(f, 2))[0]
    if vtype == 4:
        return struct.unpack("<I", _read_exact(f, 4))[0]
    if vtype == 5:
        return struct.unpack("<i", _read_exact(f, 4))[0]
    if vtype == 6:
        return struct.unpack("<f", _read_exact(f, 4))[0]
    if vtype == 7:
        return bool(_read_exact(f, 1)[0])
    if vtype == 8:
        return _read_string(f, max_bytes, file_size)
    if vtype == 10:
        return struct.unpack("<Q", _read_exact(f, 8))[0]
    if vtype == 11:
        return struct.unpack("<q", _read_exact(f, 8))[0]
    if vtype == 12:
        return struct.unpack("<d", _read_exact(f, 8))[0]
    raise GGUFError("unknown value type")


def read_meta(path, max_bytes=64 * 1024 * 1024):
    try:
        file_size = os.path.getsize(path)
    except OSError:
        raise GGUFError("cannot stat file")
    try:
        f = open(path, "rb")
    except OSError:
        raise GGUFError("cannot open file")
    try:
        magic = _read_exact(f, 4)
        if magic != b"GGUF":
            raise GGUFError("bad magic")
        version = _read_uint32(f)
        if version not in (2, 3):
            raise GGUFError("unsupported version")
        tensor_count = _read_uint64(f)
        kv_count = _read_uint64(f)
        _check_pos(f, max_bytes, file_size)
        if kv_count > _MAX_KV:
            raise GGUFError("too many kv entries")
        kv = {}
        for _ in range(kv_count):
            key = _read_string(f, max_bytes, file_size)
            vtype = _read_uint32(f)
            _check_pos(f, max_bytes, file_size)
            if vtype == 9:
                _skip_array_value(f, max_bytes, file_size)
                continue
            if vtype not in _KNOWN_SCALAR:
                raise GGUFError("unknown value type")
            value = _read_value(f, vtype, max_bytes, file_size)
            _check_pos(f, max_bytes, file_size)
            kv[key] = value
        return {"version": version, "tensor_count": tensor_count, "kv": kv}
    except GGUFError:
        raise
    except Exception:
        raise GGUFError("bad GGUF content")
    finally:
        f.close()


def total_size(path):
    """Bytes on disk of the model: all parts of a split one (name-00001-of-00003.gguf)."""
    m = re.search(r"-00001-of-(\d{5})\.gguf$", path, re.IGNORECASE)
    if not m:
        return os.path.getsize(path)
    stem = path[:m.start()]
    parts = [f"{stem}-{i:05d}-of-{m.group(1)}.gguf" for i in range(1, int(m.group(1)) + 1)]
    return sum(os.path.getsize(p) for p in parts if os.path.isfile(p))


def summary(path):
    meta = read_meta(path)
    kv = meta["kv"]
    name = kv.get("general.name")
    if not name:
        base = os.path.basename(path)
        if base.endswith(".gguf"):
            base = base[:-5]
        name = base
    arch = kv.get("general.architecture")
    context_length = kv.get(f"{arch}.context_length")
    layers = kv.get(f"{arch}.block_count")
    return {
        "name": name,
        "arch": arch,
        "context_length": context_length,
        "layers": layers,
    }


def _selftest():
    def str_payload(s):
        b = s.encode("utf-8")
        return struct.pack("<Q", len(b)) + b

    def write_gguf(path, entries, version=3, tensor_count=2, magic=b"GGUF"):
        with open(path, "wb") as f:
            f.write(magic)
            f.write(struct.pack("<I", version))
            f.write(struct.pack("<Q", tensor_count))
            f.write(struct.pack("<Q", len(entries)))
            for key, vtype, payload in entries:
                kb = key.encode("utf-8")
                f.write(struct.pack("<Q", len(kb)))
                f.write(kb)
                f.write(struct.pack("<I", vtype))
                f.write(payload)

    with tempfile.TemporaryDirectory() as td:
        good = os.path.join(td, "good.gguf")
        arr_num = struct.pack("<I", 4) + struct.pack("<Q", 3) + struct.pack("<3I", 1, 2, 3)
        arr_str = struct.pack("<I", 8) + struct.pack("<Q", 2) + str_payload("a") + str_payload("b")
        nested = struct.pack("<I", 9) + struct.pack("<Q", 2)
        for _ in range(2):
            nested += struct.pack("<I", 4) + struct.pack("<Q", 2) + struct.pack("<2I", 1, 2)
        entries = [
            ("general.name", 8, str_payload("TestModel")),
            ("general.architecture", 8, str_payload("testarch")),
            ("testarch.context_length", 4, struct.pack("<I", 4096)),
            ("testarch.block_count", 4, struct.pack("<I", 12)),
            ("testarch.float", 6, struct.pack("<f", 1.5)),
            ("testarch.bool", 7, b"\x01"),
            ("testarch.int64", 11, struct.pack("<q", -5)),
            ("testarch.array_numbers", 9, arr_num),
            ("testarch.array_strings", 9, arr_str),
            ("testarch.array_nested", 9, nested),
        ]
        write_gguf(good, entries)

        meta = read_meta(good)
        assert meta["version"] == 3
        assert meta["tensor_count"] == 2
        assert meta["kv"]["general.name"] == "TestModel"
        assert meta["kv"]["general.architecture"] == "testarch"
        assert meta["kv"]["testarch.context_length"] == 4096
        assert meta["kv"]["testarch.block_count"] == 12
        assert abs(meta["kv"]["testarch.float"] - 1.5) < 1e-6
        assert meta["kv"]["testarch.bool"] is True
        assert meta["kv"]["testarch.int64"] == -5
        assert "testarch.array_numbers" not in meta["kv"]
        assert "testarch.array_strings" not in meta["kv"]
        assert "testarch.array_nested" not in meta["kv"]

        s = summary(good)
        assert s["name"] == "TestModel"
        assert s["arch"] == "testarch"
        assert s["context_length"] == 4096
        assert s["layers"] == 12

        fallback = os.path.join(td, "fallback.gguf")
        write_gguf(fallback, [
            ("general.architecture", 8, str_payload("arch2")),
            ("arch2.context_length", 4, struct.pack("<I", 128)),
        ])
        sf = summary(fallback)
        assert sf["name"] == "fallback"
        assert sf["arch"] == "arch2"
        assert sf["context_length"] == 128
        assert sf["layers"] is None

        trunc = os.path.join(td, "trunc.gguf")
        write_gguf(trunc, entries)
        os.truncate(trunc, os.path.getsize(trunc) - 3)

        bad_magic = os.path.join(td, "bad_magic.gguf")
        write_gguf(bad_magic, entries, magic=b"XXXX")

        unknown = os.path.join(td, "unknown.gguf")
        write_gguf(unknown, [("k", 99, b"\x00")])

        for i, n in ((1, 10), (2, 20)):
            with open(os.path.join(td, f"split-{i:05d}-of-00002.gguf"), "wb") as f:
                f.write(b"x" * n)
        assert total_size(os.path.join(td, "split-00001-of-00002.gguf")) == 30
        assert total_size(fallback) == os.path.getsize(fallback)

        for bad in (trunc, bad_magic, unknown):
            try:
                read_meta(bad)
                raise AssertionError("expected GGUFError for " + bad)
            except GGUFError:
                pass

        try:
            read_meta(good, max_bytes=10)
            raise AssertionError("expected GGUFError for max_bytes")
        except GGUFError:
            pass


if __name__ == "__main__":
    _selftest()
    print("OK")

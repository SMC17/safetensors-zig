# safetensors-zig

**[Status](STATUS.md) · [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [Issues](https://github.com/SMC17/safetensors-zig/issues) · [All SMC17 work](https://github.com/users/SMC17/projects/16)**

[![CI](https://github.com/SMC17/safetensors-zig/actions/workflows/ci.yml/badge.svg)](https://github.com/SMC17/safetensors-zig/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/SMC17/safetensors-zig?sort=semver)](https://github.com/SMC17/safetensors-zig/releases)
[![License: AGPL-3.0-or-later](https://img.shields.io/badge/License-AGPL--3.0--or--later-blue.svg)](LICENSE)
[![Zig](https://img.shields.io/badge/Zig-0.16-orange.svg)](https://ziglang.org/)

A Zig 0.16 reader for the
[HuggingFace safetensors](https://github.com/huggingface/safetensors)
tensor serialisation format. Pure-Zig, single-module, no system deps.

## Status

**Reader prototype.** The current small task and historical benchmark record
are described below. Speed numbers are in [Speed](#speed) and rerun with one
command.

## One original-input task

```sh
zig build test --summary all
zig build -Doptimize=ReleaseSafe
python3 scripts/verify_inspect_task.py
```

The task inspects a 128-byte original fixture with one two-element F32 tensor
and metadata, then requires six malformed/missing-input cases to fail cleanly.
No real model weights are downloaded. Current local unit baseline: 21 pass,
two optional model tests skipped. This does not revalidate those real models.

## Speed

Header parse against the official Rust crate `safetensors` 0.8.0, same bytes,
same machine (2-CPU x86_64 KVM guest, Zig 0.16.0, rustc 1.101.0, both built for
`x86-64-v3`, both on the system malloc), Dec 29, 2026. Synthetic headers.

| Tensors | Parse, Zig p50 | Parse, Rust p50 | Zig is | Parse + look up every name with `NameIndex` | Same with `get()` |
|---|---|---|---|---|---|
| 16 | 1.3 µs | 7.3 µs | 5.7x faster | 5.4x faster | 5.9x faster |
| 256 | 18.5 µs | 120 µs | 6.5x faster | 5.9x faster | 3.0x faster |
| 4096 | 302 µs | 2.17 ms | 7.2x faster | 6.2x faster | **3.3x slower** |
| 256 + 64 metadata | 19.3 µs | 129 µs | 6.6x faster | 6.1x faster | 3.1x faster |

`get(name)` is a linear scan. To look up many names, build the index once:

```zig
var index = try safetensors.NameIndex.init(alloc, st.tensors);
defer index.deinit(alloc);
const w = index.get("model.layers.0.self_attn.q_proj.weight");
```

The Rust crate builds its name index while parsing; here it is opt-in, so a
caller who does not need it does not pay for it. The index costs one more
allocation (about 200 KB at 4096 tensors). The Rust crate also handles all JSON
string escapes and checks that tensors cover the whole data buffer.

```sh
python3 perf/compare.py --check   # reruns this; fails if a claim no longer holds
python3 perf/gate.py check        # fails if parsing got slower or allocates more
```

The claimed floors are in [perf/claims.json](perf/claims.json), the method in
[perf/STANDARD.md](perf/STANDARD.md).

## What it does

- Parses the safetensors header (8-byte LE size prefix + UTF-8 JSON)
- Validates dtype, shape, and `data_offsets` for every tensor
- Enforces non-overlapping byte coverage and shape-vs-dtype consistency
- Exposes `Tensor` view + `readTensorBytes` to pull raw bytes by name
- Reports the `__metadata__` map if present

## What it does not do (yet)

- Memory-mapped tensor views (current path goes through `pread` /
  `readAll`)
- Reverse direction (writing safetensors files) — read-only
- Big-endian host targets (LE assumed; portable big-endian needs
  shape/data byte-swap on read; deferred until requested)
- Tensor dtype-typed views (f32 slice, etc.) — caller currently
  receives `[]u8` and is responsible for casting
- Streaming / chunked read of very large tensors
- HuggingFace Hub integration (model download); use `huggingface_hub`
  or `hf-zig` (not yet written) for that
- Production-tier real-model fixtures (the v0.1 fixture is
  Llama-shaped at 4 layers / 128 hidden / 32K vocab — ~10M params,
  ~33MB. Real Llama-3.2-1B is ~1.24B params / ~2.4GB. The format
  parses identically; the v0.1 fixture exercises the schema and the
  bench in a tractable size.)

## Use it as a dependency

`safetensors-zig` is a Zig package named `safetensors_zig` that exposes one
module, `safetensors`. This is the whole path from an empty directory, on
Zig 0.16:

```sh
mkdir myreader && cd myreader
zig init
zig fetch --save https://github.com/SMC17/safetensors-zig/archive/9bcc865eaa317a3737354094fca11c18b3cddb8c.tar.gz
```

`zig fetch --save` writes the `url` and content `hash` into `build.zig.zon`
for you. For that commit the entry is:

```zig
// build.zig.zon
.dependencies = .{
    .safetensors_zig = .{
        .url = "https://github.com/SMC17/safetensors-zig/archive/9bcc865eaa317a3737354094fca11c18b3cddb8c.tar.gz",
        .hash = "safetensors_zig-0.3.0-jWdPYtYjHgCagNRwGZeiRAlw6r0DOYEP3QGytYVaawYq",
    },
},
```

`build.zig` needs two edits. The first goes in `build()`, after the
`standardOptimizeOption` line:

```zig
const safetensors_dep = b.dependency("safetensors_zig", .{
    .target = target,
    .optimize = optimize,
});
```

The second goes after the executable is defined and before
`b.installArtifact(exe)`:

```zig
exe.root_module.addImport("safetensors", safetensors_dep.module("safetensors"));
```

Then replace the generated `src/main.zig` with the Quickstart below, put the
checkpoint in the project root, and run it:

```sh
curl -L -o model.safetensors \
  https://huggingface.co/hf-internal-testing/tiny-random-gpt2/resolve/main/model.safetensors
zig build
./zig-out/bin/myreader
```

`build.zig.zon` sets `minimum_zig_version = "0.16.0"`, so fetching and
building the dependency needs Zig 0.16.

## Quickstart

The program opens `model.safetensors` relative to the working directory, so
the file sits in the project root and the binary is run from there
(`./zig-out/bin/<name>`, not from inside `zig-out`). The tensor name below is
GPT-2's; a checkpoint without it stops the program with `error.NotFound`, so
use a name the file actually has. The 453,864-byte `model.safetensors` in
`hf-internal-testing/tiny-random-gpt2` on Hugging Face has that tensor.

```zig
const std = @import("std");
const safetensors = @import("safetensors");

pub fn main(init: std.process.Init) !void {
    const alloc = init.gpa;
    const io = init.io;

    var st = try safetensors.SafeTensors.open(alloc, io, "model.safetensors");
    defer st.deinit();

    for (st.tensors) |t| {
        std.debug.print("{s}  {s}  numel={d}\n", .{
            t.name, t.dtype.toString(), t.numel(),
        });
    }

    const w = st.get("transformer.h.0.attn.c_attn.weight")
        orelse return error.NotFound;
    const bytes = try st.readTensorBytesAlloc(alloc, w);
    defer alloc.free(bytes);
    // bytes is the raw little-endian dtype-typed buffer
}
```

## Build

```sh
zig build test                       # 21 unit tests pass; the two model tests skip
zig build inspect -- f.safetensors   # CLI: print schema
zig build bench                      # synthetic 256-tensor parse bench
zig build install -Doptimize=ReleaseFast  # produces zig-out/bin/safetensors-inspect

# Build the real-model fixture (33 MB, written reproducibly) before the
# real-model bench: bench-realmodel exits with an error when it is absent.
python3 tests/gen_fixture.py --zero
zig build bench-realmodel            # parse bench against real-model fixture

# Head-to-head bench vs Rust upstream
bash bench/compare.sh
```

Requires Zig 0.16. Zig 0.17.1 does not work yet: `zig build` stops while
configuring the build, because `build.zig` uses the 0.16 `Optimize` enum. The
head-to-head bench additionally requires `cargo` + internet (one-time
crates.io fetch of `safetensors = "0.4"`).

## API surface (v0.3)

- `safetensors.DType` — enum over the 15 safetensors dtypes
- `safetensors.Tensor` — `{ name, dtype, shape, data_offset_start, data_offset_end }`
- `safetensors.MetadataEntry` — `{ key, value }`
- `safetensors.SafeTensors` — main type
  - `.open(allocator, io, path) !SafeTensors`
  - `.get(name) ?*const Tensor`
  - `.readTensorBytes(tensor, buf) !void`
  - `.readTensorBytesAlloc(alloc, tensor) ![]u8`
  - `.deinit()`
- `safetensors.openFromBytes(allocator, bytes) !Parsed` — parse an in-memory
  slice; the `Parsed` borrows `bytes` until `.deinit()`, and offers
  `.get(name)` and `.tensorBytes(tensor)`
- `safetensors.NameIndex` — `.init(alloc, tensors)`, `.get(name)`,
  `.deinit(alloc)`; one allocation, for looking up many names
- `safetensors.Error` — error set: `InvalidHeader | HeaderTooLarge |
  UnknownDtype | InvalidShape | OffsetOutOfBounds | OffsetOverlap |
  Truncated | InvalidJSON`

## Comparable upstream

- [`huggingface/safetensors`](https://github.com/huggingface/safetensors)
  — the canonical Rust + Python implementation, widely deployed upstream.
  The current Zig task checks a tiny original header and refusal behavior.
  A current speed or full-compatibility comparison requires a matched rerun.

## Licence

AGPL-3.0-or-later. See `LICENSE`.

## Reproducible setup

```
nix develop        # Zig 0.16.0 + jq + curl + gawk + python3(websockets)
zig build test     # 21 unit tests pass; 2 model tests skip (22 pass / 1 skip
                   # once tests/gen_fixture.py has built the 33 MB fixture)
```

The repo's `flake.nix` pins exact dependency versions for `nix develop`.

## Unified C ABI, Python Wheel & WASM

Core primitives from this repository are also cross-pollinated into **[SMC17/zinging (`zig-substrate`)](https://github.com/SMC17/zinging)** with C11 ABI bindings (`199` symbols), standalone Python wheels, JSON-RPC daemon (`substrate serve`), and `wasm32` builds.

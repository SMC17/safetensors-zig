#!/usr/bin/env python3
"""safetensors-zig against the official Rust crate, same bytes, same machine,
same CPU level, same malloc, runs interleaved.

  compare.py          measure and print the table
  compare.py --check  also fail if any claim in perf/claims.json is not met

A claim is "Zig is at least N times as fast as Rust on this case". A public
speed statement belongs in claims.json or it does not get made.
"""
import argparse, json, os, platform, random, shutil, statistics, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gate

PERF = Path(__file__).resolve().parent
PAIRS = 15
SAMPLES = {"t16": 20000, "t256": 2000, "t4096": 60, "meta64": 2000}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    manifest = PERF / "compare_rust/Cargo.toml"
    env = dict(os.environ, RUSTFLAGS="-C target-cpu=x86-64-v3")
    subprocess.run(["cargo", "build", "--release", "--locked", "-q", "--manifest-path", manifest],
                   check=True, env=env)
    rust = PERF / "compare_rust/target/release/compare_rust"
    pin = ["taskset", "-c", "0"] if shutil.which("taskset") else []
    claims = json.loads((PERF / "claims.json").read_text()) if args.check else []
    failed = []
    with tempfile.TemporaryDirectory() as t:
        zig = gate.build(PERF.parent / "src", Path(t) / "zig")
        print(f"# {platform.machine()}, {os.cpu_count()} CPUs, zig {gate.run('zig', 'version').stdout.strip()}, "
              f"{gate.run('rustc', '--version').stdout.strip()}")
        print("| workload | case | Zig p50 / p99 (ns) | Rust p50 / p99 (ns) | Rust time / Zig time |")
        print("|---|---|---|---|---|")
        for case in [c for c in gate.run(zig, "cases").stdout.split() if c in SAMPLES]:
            path = Path(t) / f"{case}.safetensors"
            gate.run(zig, "emit", case, path)
            if gate.run(zig, "digest", case).stdout != gate.run(rust, "digest", path).stdout:
                sys.exit(f"{case}: the two libraries parsed different things, timings are meaningless")
            for workload, mode, rust_mode in (("parse", "time", "time"),
                                      ("parse + look up every name", "lookup", "lookup"),
                                      ("parse + get() every name", "scan", "lookup")):
                zs, rs, ratios = [], [], []
                for _ in range(PAIRS):
                    got = {}
                    for who, cmd in random.sample([("z", (zig, mode, case)), ("r", (rust, rust_mode, path))], 2):
                        got[who] = list(map(int, gate.run(*pin, *cmd, SAMPLES[case]).stdout.split()))
                    zs.append(got["z"])
                    rs.append(got["r"])
                    ratios.append(got["r"][0] / got["z"][0])
                med = lambda rows, i: int(statistics.median(r[i] for r in rows))
                ratio = statistics.median(ratios)
                print(f"| {workload} | {case} | {med(zs, 0)} / {med(zs, 2)} | {med(rs, 0)} / {med(rs, 2)} "
                      f"| {ratio:.2f}x (range {min(ratios):.2f} to {max(ratios):.2f}) |", flush=True)
                for c in claims:
                    if c["case"] == case and c["workload"] == workload and ratio < c["min_speedup"]:
                        failed.append(f"{workload} {case}: claimed >= {c['min_speedup']}x, measured {ratio:.2f}x")
    if args.check and failed:
        print("\nUNBACKED CLAIMS\n  " + "\n  ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()

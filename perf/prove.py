#!/usr/bin/env python3
"""Does the gate actually catch things? Plants known regressions in a throwaway
clone and requires the gate to fail on each, and to pass on unchanged code.
Needs the floors in perf/baseline.json to be committed."""
import json, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.TemporaryDirectory()
repo = Path(tmp.name) / "repo"
results = []


def git(*a):
    subprocess.run(["git", "-C", repo, "-c", "user.name=prove", "-c", "user.email=prove@localhost", *a],
                   check=True, capture_output=True)


def edit(path, old, new):
    text = (repo / path).read_text()
    assert text.count(old) == 1, f"planting point not found exactly once in {path}: {old!r}"
    (repo / path).write_text(text.replace(old, new))


def gate(*a):
    p = subprocess.run([sys.executable, repo / "perf/gate.py", *a, "--base", "clean"],
                       capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def expect(name, code, out, want_fail, *must):
    good = (code != 0) == want_fail and all(m in out for m in must)
    results.append(good)
    verdict = "failed" if code else "passed"
    print(f"{'ok ' if good else 'BAD'} {name}: gate {verdict}")
    for line in out.splitlines():
        if ("FAIL" in line or "EXCEPTION" in line or "raised" in line or "slower in" in line) \
                and not line.startswith("PERF"):
            print("      " + line.strip())
    if not good:
        print(out)


def reset():
    git("reset", "-q", "--hard", "clean")


subprocess.run(["git", "clone", "-q", ROOT, repo], check=True)
git("tag", "clean")

# 1. unchanged code passes, repeatedly
for i in range(3):
    expect(f"unchanged code, run {i + 1}", *gate("check"), False)

# 2. one more allocator call per parse
ENTRY = "    if (bytes.len < 8) return Error.InvalidHeader;\n"
edit("src/root.zig", ENTRY, ENTRY +
     "    const scratch = try allocator.alloc(u8, 64);\n    defer allocator.free(scratch);\n"
     "    std.mem.doNotOptimizeAway(scratch.ptr);\n")
expect("extra allocator call", *gate("check", "--no-wall"), True, "alloc_calls")
reset()

# 3. copy every tensor name
edit("src/parser.zig", "        .name = name,\n", "        .name = try aa.dupe(u8, name),\n")
expect("copy every tensor name", *gate("check", "--no-wall"), True, "alloc_bytes")
reset()

# 4. drop the SIMD string scan
SIMD = "const first_special = indexOfQuoteOrBackslash(rest) orelse"
SCALAR = "const first_special = std.mem.indexOfAny(u8, rest, \"\\\"\\\\\") orelse"
edit("src/parser.zig", SIMD, SCALAR)
code, out = gate("check", "--no-wall")
expect("scalar string scan", code, out, True, "instructions")

# 5. same regression, but the branch also raises its own floors
data = json.loads((repo / "perf/baseline.json").read_text())
for case in data["cases"].values():
    case["instructions"]["floor"] *= 3
(repo / "perf/baseline.json").write_text(json.dumps(data))
expect("regression plus edited baseline.json", *gate("check", "--no-wall"), True, "raised", "vs floor")
(repo / "perf/baseline.json").write_text(subprocess.run(
    ["git", "-C", repo, "show", "clean:perf/baseline.json"], capture_output=True, text=True).stdout)

# 6. same regression, named and approved: passes and says so
exc = []
for line in out.splitlines():
    f = line.split()
    if len(f) > 4 and f[1] == "instructions" and f[-1] == "FAIL":
        exc.append({"case": f[0], "metric": "instructions", "new_floor": int(f[2]),
                    "reason": "test of the exception path", "approved_by": "prove.py"})
(repo / "perf/exceptions.json").write_text(json.dumps(exc))
expect("regression with a named exception", *gate("check", "--no-wall"), False, "EXCEPTION")
reset()

# 7. slower in wall time only: a sleep costs almost no instructions
edit("src/root.zig", ENTRY, ENTRY +
     "    var nap: std.os.linux.timespec = .{ .sec = 0, .nsec = 20_000 };\n"
     "    _ = std.os.linux.nanosleep(&nap, null);\n")
expect("20 us sleep per parse", *gate("check"), True, "wall")
reset()

# 8. small slips must not stack: each step is under tolerance against the one before
POINT = "    const meta_owned = try meta_list.toOwnedSlice(aa);\n"
before = 0.0
for step in (1, 2, 3):
    reset()
    edit("src/parser.zig", POINT,
         f"    for (0..tensors_owned.len * {step}) |i| std.mem.doNotOptimizeAway(i);\n" + POINT)
    code, out = gate("check", "--no-wall")
    worst = max(float(l.split()[5].rstrip("%")) for l in out.splitlines()
                if len(l.split()) > 6 and l.split()[1] == "instructions")
    # steps 1 and 2 are inside tolerance; step 3 adds no more than they did,
    # but the total is over the floor's tolerance, so it must fail
    results.append((step < 3) == (code == 0) and worst - before < 0.5)
    print(f"{'ok ' if results[-1] else 'BAD'} slip {step} of 3: {worst - before:+.2f}% over the previous step, "
          f"{worst:+.2f}% over the floor, gate {'failed' if code else 'passed'}")
    before = worst
reset()

# 9. a real gain becomes the new floor, and giving it back then fails
edit("src/parser.zig", SIMD, SCALAR)
git("commit", "-qam", "slow start")
(repo / "perf/baseline.json").unlink()
code, out = gate("record")
git("add", "perf")
git("commit", "-qm", "floors for the slow version")
git("tag", "-f", "clean")
git("checkout", "-q", "HEAD~2", "--", "src")
git("commit", "-qm", "restore the SIMD scan")
expect("real gain is ratcheted", *gate("ratchet", "--no-wall"), False, "new floor")
git("commit", "-qam", "new floors")
git("tag", "-f", "clean")
edit("src/parser.zig", SIMD, SCALAR)
expect("giving the gain back", *gate("check", "--no-wall"), True, "instructions")

print(f"\n{sum(results)}/{len(results)} behaved as required")
sys.exit(0 if all(results) else 1)

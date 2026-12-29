# Performance tests: the standard

Logic tests ask "is the answer right?". Performance tests ask "did it get
slower?" and "is what we say about its speed true?". Both fail the build.

## The ratchet

1. Nothing merges if it is slower beyond measurement noise.
2. The comparison is with the **best recorded floor**, never with the previous
   commit, so small slips cannot add up past one tolerance.
3. A real gain becomes the new floor.
4. A slowdown gets in only as a **named exception**: case, metric, new value,
   reason, who approved it. A correctness fix is the usual reason.

## What to measure, and what may block a merge

| Metric | Noise | Gate |
|---|---|---|
| Allocator calls and bytes | none | any increase fails |
| Instructions (cachegrind) | none to very small | more than 0.5% over floor fails |
| Wall time, paired against the floor build | a few percent at most, machine dependent | median over 5% slower AND at least 12 of 15 pairs slower |
| p50 / p99 latency | p99 is noisy | reported; gate it only on a dedicated machine |

Instruction counts are blind to waiting, cache misses and branch misses. That
is why wall time is also gated. The wall limit is loose on purpose: it catches
large blind spots, the counts catch small ones. A slowdown under 5% that only
shows in wall time will pass. That is the limit of this gate.

## Rules

- **Reproducible input.** Generated from code or pinned by hash. Never a file
  that only exists on one laptop.
- **Fixed build.** Optimized mode and a fixed CPU level (`x86_64_v3`), never
  `native`, so two machines compile the same instructions.
- **Compare on one machine.** Never compare a number from today's runner with a
  number recorded elsewhere. Rebuild the floor source and run it beside the
  new one, interleaved, order shuffled.
- **Floors come from the base branch.** A branch editing its own baseline file
  cannot loosen the gate.
- **A new toolchain is its own change.** Re-measure the floor source with it,
  and re-record floors in a commit that does nothing else.
- **Prove the gate.** Plant regressions and require a failure (`prove.py`). A
  gate that has never failed is untested.
- **Latency under load.** For servers, send requests on a fixed schedule and
  measure from the intended send time, or stalls disappear from the
  percentiles (coordinated omission). Report p50, p99, p99.9 and max.

## Public speed claims

No rerunnable test, no claim. A claim is a line in `perf/claims.json` that
`compare.py --check` can fail. Against a competitor:

- their released version, pinned, built with full optimization;
- same input bytes, machine, CPU level, allocator where possible;
- prove both produced the same answer before timing;
- include the workloads where we lose;
- say what each side does that the other does not;
- state host, versions and date next to the number.

## Commands (copy this layout into another repo)

```sh
python3 perf/gate.py check      # the gate: needs zig, valgrind, full git history
python3 perf/gate.py ratchet    # after a pass, lock in gains; commit baseline.json
python3 perf/gate.py record     # first floors for a new case
python3 perf/gate.py calibrate  # A/A noise on this machine
python3 perf/prove.py           # does the gate still catch planted regressions?
python3 perf/compare.py --check # competitor claims (also needs cargo)
```

To adopt: write `harness.zig` with the same subcommands, pick inputs at two or
three sizes, run `record`, then `calibrate` and `prove.py`. The gate builds old
library source with the current harness, so a breaking API change needs the
harness to handle both, or new floors with a stated reason.

## Elixir

Same ratchet, different meters. Run Benchee for time and memory, with fixed
inputs, `MIX_ENV=prod` and both builds on one machine. BEAM reductions are a
steadier count for pure Elixir code, but they do not measure work inside a
NIF, so a NIF's speed is gated at the Zig level and the Elixir side is gated
on the boundary: call overhead, memory, and scheduler blocking
(`:erlang.system_monitor` `long_schedule`). None of the Elixir side is built
or run here.

## Where this comes from

- SQLite tracks CPU cost with cachegrind: https://www.sqlite.org/cpu.html
- rustc leads with instruction counts because wall time is noisy:
  https://kobzol.github.io/rust/rustc/2023/08/18/rustc-benchmark-suite.html
- Noise-aware change detection on long series (the next step once there is
  history): https://arxiv.org/abs/2003.00584
- Fair comparisons: https://ir.cwi.nl/pub/27862/27862.pdf
- Coordinated omission:
  https://qconsf.com/sf2015/system/files/presentation-slides/hownottomeasurelatency_nov2015_qconsf.pdf

## CI job (not yet added)

Add to the workflow once runners work again. It has never run.

```yaml
  perf:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0   # the gate rebuilds the floor source
      - uses: mlugg/setup-zig@v2
        with:
          version: 0.16.0
      - run: sudo apt-get update && sudo apt-get install -y valgrind
      - run: python3 perf/gate.py check --base origin/${{ github.base_ref || 'main' }}
```

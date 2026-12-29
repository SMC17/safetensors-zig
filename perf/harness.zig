//! One measurement binary for the perf gate and the Rust comparison.
//! Inputs are generated here, byte for byte the same on every run.
//!
//!   harness count <case> <iters>   parse+deinit loop (run under cachegrind)
//!   harness alloc <case>           allocator calls and bytes for one parse
//!   harness time <case> <samples>  per-parse latency: p50 p90 p99 (ns)
//!   harness lookup <case> <samples> parse plus one lookup per tensor (indexed if possible)
//!   harness scan <case> <samples>   same with the linear get()
//!   harness emit <case> <path>     write the input file
//!   harness digest <case>          what was parsed, for cross-checking
//!   harness cases                  list case names

const std = @import("std");
const safetensors = @import("safetensors");

const Case = struct { name: []const u8, tensors: usize, metadata: usize, lookup: bool = false };
const cases = [_]Case{
    .{ .name = "t16", .tensors = 16, .metadata = 0 },
    .{ .name = "t256", .tensors = 256, .metadata = 0 },
    .{ .name = "t4096", .tensors = 4096, .metadata = 0 },
    .{ .name = "meta64", .tensors = 256, .metadata = 64 },
    .{ .name = "lookup256", .tensors = 256, .metadata = 0, .lookup = true },
    .{ .name = "lookup4096", .tensors = 4096, .metadata = 0, .lookup = true },
};

fn build(gpa: std.mem.Allocator, case: Case) ![]u8 {
    var h: std.ArrayList(u8) = .empty;
    defer h.deinit(gpa);
    var scratch: [256]u8 = undefined;
    try h.append(gpa, '{');
    if (case.metadata > 0) {
        try h.appendSlice(gpa, "\"__metadata__\":{");
        for (0..case.metadata) |i| {
            if (i > 0) try h.append(gpa, ',');
            try h.appendSlice(gpa, try std.fmt.bufPrint(&scratch, "\"key{d}\":\"value number {d}\"", .{ i, i }));
        }
        try h.appendSlice(gpa, "},");
    }
    var off: u64 = 0;
    for (0..case.tensors) |i| {
        if (i > 0) try h.append(gpa, ',');
        try h.appendSlice(gpa, try std.fmt.bufPrint(
            &scratch,
            "\"model.layers.{d}.self_attn.q_proj.weight\":{{\"dtype\":\"F32\",\"shape\":[4,4],\"data_offsets\":[{d},{d}]}}",
            .{ i, off, off + 64 },
        ));
        off += 64;
    }
    try h.append(gpa, '}');
    const data = try gpa.alloc(u8, off);
    defer gpa.free(data);
    @memset(data, 0);
    return safetensors.buildBytes(gpa, h.items, data);
}

/// Counts what the library asks its allocator for. Backed by a fixed buffer
/// so that in-place growth behaves the same on every run.
const Counting = struct {
    child: std.mem.Allocator,
    calls: usize = 0,
    bytes: usize = 0,

    fn allocator(self: *Counting) std.mem.Allocator {
        return .{ .ptr = self, .vtable = &.{ .alloc = alloc, .resize = resize, .remap = remap, .free = free } };
    }
    fn alloc(ctx: *anyopaque, len: usize, a: std.mem.Alignment, ra: usize) ?[*]u8 {
        const s: *Counting = @ptrCast(@alignCast(ctx));
        s.calls += 1;
        s.bytes += len;
        return s.child.rawAlloc(len, a, ra);
    }
    fn resize(ctx: *anyopaque, m: []u8, a: std.mem.Alignment, n: usize, ra: usize) bool {
        const s: *Counting = @ptrCast(@alignCast(ctx));
        const ok = s.child.rawResize(m, a, n, ra);
        if (ok and n > m.len) s.bytes += n - m.len;
        return ok;
    }
    fn remap(ctx: *anyopaque, m: []u8, a: std.mem.Alignment, n: usize, ra: usize) ?[*]u8 {
        const s: *Counting = @ptrCast(@alignCast(ctx));
        const p = s.child.rawRemap(m, a, n, ra);
        if (p != null and n > m.len) s.bytes += n - m.len;
        return p;
    }
    fn free(ctx: *anyopaque, m: []u8, a: std.mem.Alignment, ra: usize) void {
        const s: *Counting = @ptrCast(@alignCast(ctx));
        s.child.rawFree(m, a, ra);
    }
};

/// Look every tensor up by name. Uses the name index where the library has
/// one, so the same harness also builds older library source.
fn lookupAll(gpa: std.mem.Allocator, st: anytype) !void {
    if (@hasDecl(safetensors, "NameIndex")) {
        var index = try safetensors.NameIndex.init(gpa, st.tensors);
        defer index.deinit(gpa);
        for (st.tensors) |want| std.mem.doNotOptimizeAway(index.get(want.name).?);
    } else try scanAll(st);
}

fn scanAll(st: anytype) !void {
    for (st.tensors) |want| std.mem.doNotOptimizeAway(st.get(want.name).?);
}

pub fn main(init: std.process.Init) !void {
    const gpa = std.heap.c_allocator;
    const io = init.io;
    const args = try init.minimal.args.toSlice(init.arena.allocator());
    var out_buf: [4096]u8 = undefined;
    var stdout = std.Io.File.stdout().writerStreaming(io, &out_buf);
    const out = &stdout.interface;
    defer out.flush() catch {};

    if (args.len >= 2 and std.mem.eql(u8, args[1], "cases")) {
        for (cases) |c| try out.print("{s}\n", .{c.name});
        return;
    }
    if (args.len < 3) return error.Usage;
    const cmd = args[1];
    const case = for (cases) |c| {
        if (std.mem.eql(u8, c.name, args[2])) break c;
    } else return error.UnknownCase;
    const bytes = try build(gpa, case);
    defer gpa.free(bytes);

    if (std.mem.eql(u8, cmd, "count")) {
        const iters = try std.fmt.parseInt(usize, args[3], 10);
        for (0..iters) |_| {
            var st = try safetensors.openFromBytes(gpa, bytes);
            if (case.lookup) try lookupAll(gpa, &st);
            std.mem.doNotOptimizeAway(st.tensors.ptr);
            st.deinit();
        }
    } else if (std.mem.eql(u8, cmd, "alloc")) {
        const mem = try gpa.alloc(u8, 64 << 20);
        defer gpa.free(mem);
        var fba = std.heap.FixedBufferAllocator.init(mem);
        var counting: Counting = .{ .child = fba.allocator() };
        var st = try safetensors.openFromBytes(counting.allocator(), bytes);
        if (case.lookup) try lookupAll(counting.allocator(), &st);
        st.deinit();
        try out.print("{d} {d}\n", .{ counting.calls, counting.bytes });
    } else if (std.mem.eql(u8, cmd, "time") or std.mem.eql(u8, cmd, "lookup") or std.mem.eql(u8, cmd, "scan")) {
        const scan = std.mem.eql(u8, cmd, "scan");
        const lookup = std.mem.eql(u8, cmd, "lookup") or (case.lookup and !scan);
        var names = try safetensors.openFromBytes(gpa, bytes);
        defer names.deinit();
        const n = try std.fmt.parseInt(usize, args[3], 10);
        const ns = try gpa.alloc(u64, n);
        defer gpa.free(ns);
        for (0..n / 10 + 1) |_| {
            var st = try safetensors.openFromBytes(gpa, bytes);
            st.deinit();
        }
        for (ns) |*sample| {
            const t0 = std.Io.Clock.awake.now(io);
            var st = try safetensors.openFromBytes(gpa, bytes);
            if (lookup) try lookupAll(gpa, &st);
            if (scan) try scanAll(&st);
            std.mem.doNotOptimizeAway(st.tensors.ptr);
            st.deinit();
            sample.* = @intCast(t0.durationTo(std.Io.Clock.awake.now(io)).nanoseconds);
        }
        std.mem.sort(u64, ns, {}, std.sort.asc(u64));
        try out.print("{d} {d} {d}\n", .{ ns[n / 2], ns[n * 9 / 10], ns[n * 99 / 100] });
    } else if (std.mem.eql(u8, cmd, "emit")) {
        try std.Io.Dir.cwd().writeFile(io, .{ .sub_path = args[3], .data = bytes });
    } else if (std.mem.eql(u8, cmd, "digest")) {
        var st = try safetensors.openFromBytes(gpa, bytes);
        defer st.deinit();
        for (st.tensors) |t| {
            try out.print("{s} {s}", .{ t.name, t.dtype.toString() });
            for (t.shape) |d| try out.print(" {d}", .{d});
            try out.print(" @ {d} {d}\n", .{ t.data_offset_start, t.data_offset_end });
        }
    } else return error.Usage;
}

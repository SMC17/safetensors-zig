//! Rust side of perf/compare.py: the official `safetensors` crate on the same
//! bytes. `lookup` adds one by-name lookup of every tensor after the parse.
use safetensors::SafeTensors;
use std::hint::black_box;
use std::time::Instant;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();
    let bytes = std::fs::read(&args[2])?;
    if args[1] == "digest" {
        let (_, meta) = SafeTensors::read_metadata(&bytes)?;
        let mut all: Vec<_> = meta.tensors().into_iter().collect();
        all.sort_by_key(|(_, t)| t.data_offsets.0);
        for (name, t) in all {
            print!("{name} {}", format!("{:?}", t.dtype));
            for d in &t.shape {
                print!(" {d}");
            }
            println!(" @ {} {}", t.data_offsets.0, t.data_offsets.1);
        }
        return Ok(());
    }
    let n: usize = args[3].parse()?;
    let lookup = args[1] == "lookup";
    let names: Vec<String> = SafeTensors::deserialize(&bytes)?.names().iter().map(|s| s.to_string()).collect();
    let once = || {
        let st = SafeTensors::deserialize(black_box(&bytes)).expect("parse");
        if lookup {
            for name in &names {
                black_box(st.tensor(name).expect("lookup"));
            }
        }
        black_box(&st);
    };
    for _ in 0..n / 10 + 1 {
        once();
    }
    let mut ns: Vec<u64> = (0..n)
        .map(|_| {
            let t = Instant::now();
            once();
            t.elapsed().as_nanos() as u64
        })
        .collect();
    ns.sort_unstable();
    println!("{} {} {}", ns[n / 2], ns[n * 9 / 10], ns[n * 99 / 100]);
    Ok(())
}

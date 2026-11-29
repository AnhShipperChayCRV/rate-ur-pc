//! Storage worker: sequential read/write, 4K random read/write, IOPS, latency, queue depth.
//! Mọi file nằm trong %TEMP%\YourBenchmark\ và bị xóa khi kết thúc.

use super::{average, metric, score_high};
use crate::safety::{disk_guard, SafetyContext};
use crate::storage::TestOutcome;
use crate::utils::Lcg;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom, Write};
use std::time::Instant;

pub fn run(ctx: &SafetyContext, full: bool) -> anyhow::Result<TestOutcome> {
    let started = Instant::now();
    ctx.check()?;

    let guard = disk_guard::TempFileGuard::create(&ctx.temp_dir, "storage_probe.bin")?;
    let path = guard.path().to_path_buf();

    let seq_bytes = if full { 512usize << 20 } else { 96usize << 20 };
    let chunk = 1usize << 20;
    let payload = vec![0x5Au8; chunk];

    // Sequential write
    let mut file = File::create(&path)?;
    let t = Instant::now();
    let mut written = 0usize;
    while written < seq_bytes && !ctx.should_stop() {
        let n = chunk.min(seq_bytes - written);
        file.write_all(&payload[..n])?;
        written += n;
        ctx.check()?;
    }
    file.sync_all()?;
    let write_mbs = written as f64 / t.elapsed().as_secs_f64() / 1e6;
    ctx.check()?;

    // Sequential read
    let mut file = File::open(&path)?;
    let mut buf = vec![0u8; chunk];
    let t = Instant::now();
    let mut read = 0usize;
    while read < seq_bytes && !ctx.should_stop() {
        let n = chunk.min(seq_bytes - read);
        file.read_exact(&mut buf[..n])?;
        read += n;
        ctx.check()?;
    }
    let read_mbs = read as f64 / t.elapsed().as_secs_f64() / 1e6;
    ctx.check()?;

    // 4K random read/write
    let ops = if full { 10_000 } else { 2_000 };
    let mut rng = Lcg::new(0x1234_5678);
    let block = 4096usize;
    let max_offset = seq_bytes.saturating_sub(block).max(1);
    let mut file = File::options().read(true).write(true).open(&path)?;
    let mut io_buf = vec![0u8; block];
    let t = Instant::now();
    let mut done = 0usize;
    while done < ops && !ctx.should_stop() {
        let offset = rng.next_usize(max_offset) & !0xFFF;
        file.seek(SeekFrom::Start(offset as u64))?;
        if done % 2 == 0 {
            file.read_exact(&mut io_buf)?;
        } else {
            file.write_all(&io_buf)?;
        }
        done += 1;
        if done % 256 == 0 {
            ctx.check()?;
        }
    }
    let elapsed = t.elapsed().as_secs_f64().max(1e-9);
    let iops = done as f64 / elapsed;
    let latency_us = elapsed * 1e6 / done.max(1) as f64;
    drop(file);
    drop(guard);

    let s_write = score_high(write_mbs, 80.0, 3_500.0);
    let s_read = score_high(read_mbs, 80.0, 7_000.0);
    let s_iops = score_high(iops, 1_000.0, 250_000.0);
    let s_lat = score_high(100_000.0 / latency_us.max(1.0), 20.0, 1_000.0);

    let metrics = vec![
        metric("Sequential write", format!("{write_mbs:.1}"), "MB/s", s_write),
        metric("Sequential read", format!("{read_mbs:.1}"), "MB/s", s_read),
        metric("4K Random IOPS", format!("{iops:.0}"), "IOPS", s_iops),
        metric("4K latency", format!("{latency_us:.1}"), "µs", s_lat),
        metric("Queue depth", "1".to_string(), "", 0.0),
    ];

    Ok(TestOutcome {
        raw_score: average(&[s_write, s_read, s_iops, s_lat]),
        metrics,
        seconds: started.elapsed().as_secs_f64(),
    })
}

//! CPU worker: single-core, multi-core, integer/SIMD, compression, encryption, scheduling.
//! Mọi vòng lặp đều kiểm tra cờ dừng để watchdog/emergency stop có hiệu lực.

use super::{average, metric, score_high};
use crate::safety::SafetyContext;
use crate::storage::TestOutcome;
use rayon::prelude::*;
use std::hint::black_box;
use std::time::{Duration, Instant};

fn compute_loop(iterations: u64, ctx: &SafetyContext) -> u64 {
    let mut acc = 0u64;
    for i in 0..iterations {
        if (i & 0x3FFF) == 0 && ctx.should_stop() {
            break;
        }
        let x = black_box(i).wrapping_mul(6364136223846793005);
        let y = x ^ (x >> 27);
        acc = acc
            .wrapping_add(y)
            .wrapping_add(y.rotate_left(13))
            .wrapping_add(i);
    }
    black_box(acc)
}

fn simdish_loop(iterations: u64, ctx: &SafetyContext) -> u64 {
    let mut acc = [0u64; 4];
    for i in 0..iterations {
        if (i & 0x3FFF) == 0 && ctx.should_stop() {
            break;
        }
        let x = black_box(i).wrapping_mul(2862933555777941757);
        acc[0] = acc[0].wrapping_add(x);
        acc[1] = acc[1].wrapping_add(x.rotate_left(7));
        acc[2] = acc[2].wrapping_add(x ^ (x >> 11));
        acc[3] = acc[3].wrapping_add(x.wrapping_mul(3));
    }
    let total = acc.iter().copied().fold(0u64, |a, b| a.wrapping_add(b));
    black_box(total)
}

fn compression_throughput(bytes: usize, ctx: &SafetyContext) -> f64 {
    let mut data = Vec::with_capacity(bytes);
    for i in 0..bytes {
        data.push(((i / 16) % 251) as u8);
    }
    let start = Instant::now();
    let mut runs = 0usize;
    for chunk in data.chunks(4096) {
        if ctx.should_stop() {
            break;
        }
        let mut prev = u8::MAX;
        for &b in chunk {
            if b != prev {
                runs += 1;
                prev = b;
            }
        }
    }
    black_box(runs);
    bytes as f64 / start.elapsed().as_secs_f64() / 1e6
}

fn encryption_throughput(bytes: usize, ctx: &SafetyContext) -> f64 {
    let mut data: Vec<u8> = (0..bytes).map(|i| (i * 31) as u8).collect();
    let key = 0xA5u8;
    let start = Instant::now();
    for (i, b) in data.iter_mut().enumerate() {
        if (i & 0xFFFF) == 0 && ctx.should_stop() {
            break;
        }
        *b = (*b ^ key).rotate_left(3).wrapping_add(key);
    }
    black_box(&data);
    bytes as f64 / start.elapsed().as_secs_f64() / 1e6
}

fn scheduling_rate(threads: usize, ctx: &SafetyContext) -> f64 {
    let window = Duration::from_millis(150);
    let handles: Vec<_> = (0..threads)
        .map(|_| {
            let ctx = ctx.clone();
            std::thread::spawn(move || {
                let mut n = 0u64;
                let start = Instant::now();
                while start.elapsed() < window && !ctx.should_stop() {
                    n = n.wrapping_add(black_box(n) ^ 1);
                }
                n
            })
        })
        .collect();
    let total = handles.into_iter().map(|h| h.join().unwrap_or(0)).fold(0u64, |a, b| a.wrapping_add(b));
    total as f64 / window.as_secs_f64()
}

pub fn run(ctx: &SafetyContext, full: bool) -> anyhow::Result<TestOutcome> {
    let started = Instant::now();
    ctx.check()?;

    let single_iters = if full { 8_000_000 } else { 2_000_000 };
    let t = Instant::now();
    let single_ops = compute_loop(single_iters, ctx);
    black_box(single_ops);
    let single_rate = single_iters as f64 / t.elapsed().as_secs_f64();
    ctx.check()?;

    let chunks = if full { 16 } else { 8 };
    let t = Instant::now();
    let multi_ops = (0..chunks)
        .into_par_iter()
        .map(|_| compute_loop(single_iters / chunks as u64, ctx))
        .reduce(|| 0u64, |a, b| a.wrapping_add(b));
    black_box(multi_ops);
    let multi_rate = single_iters as f64 / t.elapsed().as_secs_f64();
    ctx.check()?;

    let t = Instant::now();
    let simd_ops = simdish_loop(single_iters / 2, ctx);
    black_box(simd_ops);
    let simd_rate = (single_iters / 2) as f64 / t.elapsed().as_secs_f64();
    ctx.check()?;

    let comp_mbs = compression_throughput(if full { 32 << 20 } else { 8 << 20 }, ctx);
    ctx.check()?;
    let enc_mbs = encryption_throughput(if full { 32 << 20 } else { 8 << 20 }, ctx);
    ctx.check()?;
    let sched_rate = scheduling_rate(if full { 8 } else { 4 }, ctx);
    ctx.check()?;

    let m_single = score_high(single_rate, 40e6, 400e6);
    let m_multi = score_high(multi_rate, 80e6, 1_200e6);
    let m_simd = score_high(simd_rate, 60e6, 600e6);
    let m_comp = score_high(comp_mbs, 100.0, 1_500.0);
    let m_enc = score_high(enc_mbs, 200.0, 4_000.0);
    let m_sched = score_high(sched_rate, 1e6, 20e6);

    let metrics = vec![
        metric("Single-core", format!("{:.1}", single_rate / 1e6), "M ops/s", m_single),
        metric("Multi-core", format!("{:.1}", multi_rate / 1e6), "M ops/s", m_multi),
        metric("Integer/SIMD", format!("{:.1}", simd_rate / 1e6), "M ops/s", m_simd),
        metric("Compression", format!("{comp_mbs:.1}"), "MB/s", m_comp),
        metric("Encryption", format!("{enc_mbs:.1}"), "MB/s", m_enc),
        metric("Scheduling", format!("{:.2}", sched_rate / 1e6), "M ctx/s", m_sched),
    ];

    Ok(TestOutcome {
        raw_score: average(&[m_single, m_multi, m_simd, m_comp, m_enc, m_sched]),
        metrics,
        seconds: started.elapsed().as_secs_f64(),
    })
}

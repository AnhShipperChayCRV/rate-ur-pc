//! RAM worker: bandwidth đọc/ghi/copy, latency, capacity pressure an toàn.
//! Không bao giờ vượt ngưỡng RAM guard (mặc định 85%).

use super::{average, metric, score_high, score_low};
use crate::safety::{memory_guard, SafetyContext};
use crate::storage::TestOutcome;
use crate::utils::Lcg;
use std::hint::black_box;
use std::time::Instant;

pub fn run(ctx: &SafetyContext, full: bool) -> anyhow::Result<TestOutcome> {
    let started = Instant::now();
    ctx.check()?;

    let requested = if full { 256 << 20 } else { 64 << 20 };
    // Chia đôi ngân sách ngay từ đầu: data + dest không bao giờ vượt guard.
    let bytes = memory_guard::safe_alloc_bytes(ctx, requested / 2);
    if bytes < (1 << 20) {
        anyhow::bail!("Không đủ RAM an toàn để chạy memory test");
    }

    // Ghi tuần tự
    let mut data = vec![0u8; bytes];
    let t = Instant::now();
    for (i, b) in data.iter_mut().enumerate() {
        if (i & 0xFFFF) == 0 && ctx.should_stop() {
            break;
        }
        *b = (i % 251) as u8;
    }
    black_box(&data);
    let write_mbs = bytes as f64 / t.elapsed().as_secs_f64() / 1e6;
    ctx.check()?;

    // Đọc tuần tự
    let t = Instant::now();
    let mut sum = 0u64;
    for (i, &b) in data.iter().enumerate() {
        if (i & 0xFFFF) == 0 && ctx.should_stop() {
            break;
        }
        sum = sum.wrapping_add(b as u64);
    }
    black_box(sum);
    let read_mbs = bytes as f64 / t.elapsed().as_secs_f64() / 1e6;
    ctx.check()?;

    // Copy trong bộ nhớ: đo lại ngân sách SAU khi đã cấp data.
    let copy_bytes = memory_guard::safe_alloc_bytes(ctx, bytes);
    if copy_bytes < (1 << 20) {
        anyhow::bail!("Không đủ RAM an toàn để cấp buffer copy");
    }
    let mut dest = vec![0u8; copy_bytes];
    let t = Instant::now();
    dest.copy_from_slice(&data[..copy_bytes]);
    black_box(&dest);
    let copy_mbs = copy_bytes as f64 / t.elapsed().as_secs_f64() / 1e6;
    ctx.check()?;

    // Latency: pointer chase qua bảng chỉ số ngẫu nhiên
    let slots = 1usize << 18;
    let mut rng = Lcg::new(0xC0FFEE);
    let mut table: Vec<usize> = (0..slots).collect();
    for i in (1..slots).rev() {
        table.swap(i, rng.next_usize(i + 1));
    }
    let t = Instant::now();
    let mut idx = 0usize;
    let mut iterations = 0u64;
    while iterations < 200_000 && !ctx.should_stop() {
        idx = black_box(table[black_box(idx)]);
        iterations += 1;
    }
    let latency_ns = t.elapsed().as_nanos() as f64 / iterations.max(1) as f64;
    drop(table);
    drop(dest);
    ctx.check()?;

    // Capacity pressure: cấp phát thêm nhưng luôn nằm dưới ngưỡng an toàn,
    // tính sau khi data + dest đã tồn tại.
    let budget = memory_guard::budget_bytes(ctx);
    let mut blocks: Vec<Vec<u8>> = Vec::new();
    let block_size = (4 << 20).min(budget.max(1));
    let mut allocated = 0usize;
    while allocated + block_size <= budget && blocks.len() < 32 && !ctx.should_stop() {
        let mut block = vec![0u8; block_size];
        block[0] = 1;
        black_box(&block);
        allocated += block_size;
        blocks.push(block);
    }
    drop(blocks);
    ctx.check()?;

    let s_write = score_high(write_mbs, 2_000.0, 30_000.0);
    let s_read = score_high(read_mbs, 2_000.0, 35_000.0);
    let s_copy = score_high(copy_mbs, 1_500.0, 25_000.0);
    let s_lat = score_low(latency_ns, 45.0, 220.0);
    let s_cap = score_high((bytes / (1 << 20)) as f64, 32.0, 512.0);

    let metrics = vec![
        metric("Write bandwidth", format!("{write_mbs:.1}"), "MB/s", s_write),
        metric("Read bandwidth", format!("{read_mbs:.1}"), "MB/s", s_read),
        metric("Copy bandwidth", format!("{copy_mbs:.1}"), "MB/s", s_copy),
        metric("Latency", format!("{latency_ns:.1}"), "ns", s_lat),
        metric("Safe capacity", format!("{}", bytes >> 20), "MB", s_cap),
    ];

    Ok(TestOutcome {
        raw_score: average(&[s_write, s_read, s_copy, s_lat, s_cap]),
        metrics,
        seconds: started.elapsed().as_secs_f64(),
    })
}

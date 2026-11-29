//! Thermal worker: đo hiệu năng duy trì và throttling.
//! Nhiệt độ do monitor nền của SafetyContext lấy mẫu (~2s); worker chỉ đọc
//! kết quả ở cuối, không spawn PowerShell mỗi 500ms.

use super::{average, metric, score_high};
use crate::safety::SafetyContext;
use crate::storage::TestOutcome;
use std::hint::black_box;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

pub fn run(ctx: &SafetyContext, full: bool) -> anyhow::Result<TestOutcome> {
    let started = Instant::now();
    ctx.check()?;

    let window = if full {
        Duration::from_secs(12)
    } else {
        Duration::from_secs(4)
    };
    let threads = rayon::current_num_threads().max(2);
    let counter = Arc::new(AtomicU64::new(0));
    let stop = ctx.stop.clone();

    let handles: Vec<_> = (0..threads)
        .map(|id| {
            let counter = counter.clone();
            let stop = stop.clone();
            std::thread::spawn(move || {
                let mut local = 0u64;
                let begin = Instant::now();
                while begin.elapsed() < window && !stop.load(Ordering::SeqCst) {
                    let x = black_box(id as u64).wrapping_add(local);
                    local = local.wrapping_add(x.wrapping_mul(6364136223846793005) ^ (x >> 13));
                }
                counter.fetch_add(local, Ordering::Relaxed);
            })
        })
        .collect();

    // Chia làm hai nửa để so sánh tốc độ đầu/cuối (dấu hiệu throttle).
    let half = window / 2;
    std::thread::sleep(half);
    let early = counter.load(Ordering::Relaxed);
    let early_t = started.elapsed().as_secs_f64().max(0.1);

    let deadline = started + window;
    while Instant::now() < deadline && !ctx.should_stop() {
        std::thread::sleep(Duration::from_millis(100));
    }
    for h in handles {
        let _ = h.join();
    }
    ctx.check()?;

    let total = counter.load(Ordering::Relaxed);
    let elapsed = started.elapsed().as_secs_f64().max(0.1);
    let early_rate = early as f64 / early_t;
    let late_rate = (total.saturating_sub(early)) as f64 / (elapsed - early_t).max(0.1);
    let throttle = if early_rate > 0.0 {
        ((1.0 - late_rate / early_rate) * 100.0).clamp(0.0, 100.0)
    } else {
        0.0
    };

    // Chỉ lấy mẫu nhiệt một lần ở cuối; monitor nền đã cập nhật last_temps.
    ctx.sample_temperatures();
    let (cpu_t, gpu_t) = ctx
        .last_temps
        .lock()
        .map(|g| *g)
        .unwrap_or((None, None));

    let s_sustain = score_high(total as f64 / elapsed, 20e6, 800e6);
    let s_throttle = score_high(100.0 - throttle, 70.0, 100.0);
    let s_cpu_t = cpu_t
        .map(|t| score_high((100.0 - t) as f64, 20.0, 70.0))
        .unwrap_or(80.0);

    let metrics = vec![
        metric(
            "CPU temperature",
            cpu_t.map(|t| format!("{t:.1}")).unwrap_or_else(|| "N/A".into()),
            "°C",
            s_cpu_t,
        ),
        metric(
            "GPU temperature",
            gpu_t.map(|t| format!("{t:.1}")).unwrap_or_else(|| "N/A".into()),
            "°C",
            0.0,
        ),
        metric("Sustained ops", format!("{:.1}", total as f64 / elapsed / 1e6), "M ops/s", s_sustain),
        metric("Throttle", format!("{throttle:.1}"), "%", s_throttle),
        metric("Clock speed", "N/A (API giới hạn)".to_string(), "", 0.0),
        metric("Power draw", "N/A (API giới hạn)".to_string(), "", 0.0),
    ];

    Ok(TestOutcome {
        raw_score: average(&[s_sustain, s_throttle, s_cpu_t]),
        metrics,
        seconds: started.elapsed().as_secs_f64(),
    })
}

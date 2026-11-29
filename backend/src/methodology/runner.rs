//! Trình chạy một bài test theo phương pháp lặp mẫu:
//! warm-up → N mẫu → kiểm tra độ lệch chuẩn → thêm mẫu nếu cần.
//! Timeout được tự suy từ thời gian trung bình các mẫu trước (auto = 3x).

use super::{
    definition, max_runs, planned_runs, sample_value, should_extend, summarize, TestDefinition,
};
use crate::ipc::notification;
use crate::safety::{watchdog, SafetyContext};
use crate::storage::{Metric, SampleStats, TestOutcome};
use crate::workers::{cpu, gpu, memory, storage as storage_worker, system, thermal};
use anyhow::{anyhow, Result};
use serde_json::{json, Value};
use tokio::sync::mpsc::UnboundedSender;

/// Kết quả sau khi chạy xong tất cả mẫu của một bài.
pub struct SampledOutcome {
    pub name: String,
    pub value: f64,
    pub stats: SampleStats,
    pub samples: Vec<f64>,
    pub warmup: Vec<f64>,
    pub runs: u32,
    pub skipped: bool,
    pub metrics: Vec<Metric>,
    pub seconds: f64,
}

impl SampledOutcome {
    fn skipped(name: &str) -> Self {
        Self {
            name: name.to_string(),
            value: 0.0,
            stats: SampleStats::default(),
            samples: Vec::new(),
            warmup: Vec::new(),
            runs: 0,
            skipped: true,
            metrics: Vec::new(),
            seconds: 0.0,
        }
    }
}

/// Chạy các bài test trong một phiên đo.
pub struct Runner<'a> {
    ctx: &'a SafetyContext,
    events: &'a UnboundedSender<Value>,
    run_id: &'a str,
}

impl<'a> Runner<'a> {
    pub fn new(ctx: &'a SafetyContext, events: &'a UnboundedSender<Value>, run_id: &'a str) -> Self {
        Self {
            ctx,
            events,
            run_id,
        }
    }

    fn emit(&self, test: &str, status: &str, progress: f64, message: &str) {
        let _ = self.events.send(notification(
            "progress",
            json!({
                "run_id": self.run_id,
                "test": test,
                "status": status,
                "progress": progress.min(0.99),
                "message": message,
            }),
        ));
    }

    /// Tệp `%TEMP%\YourBenchmark\skip_test` cho phép bỏ đúng bài đang chạy
    /// mà vẫn tiếp tục các bài khác (tương đương `skip-test` của PTS).
    fn skip_requested(&self) -> bool {
        self.ctx.temp_dir.join("skip_test").exists()
    }

    fn clear_skip(&self) {
        let _ = std::fs::remove_file(self.ctx.temp_dir.join("skip_test"));
    }

    /// `auto`: 3x thời gian trung bình các mẫu đã chạy, nằm trong [5s, 3x cấu hình].
    fn auto_timeout(durations: &[f64], configured: u64) -> u64 {
        if durations.is_empty() {
            return configured;
        }
        let average = durations.iter().sum::<f64>() / durations.len() as f64;
        let auto = (average * 3.0).ceil() as u64;
        auto.clamp(5, configured.saturating_mul(3).max(5))
    }

    async fn once(&self, name: &str, full: bool, timeout: u64) -> Result<TestOutcome> {
        let ctx_worker = self.ctx.clone();
        let name_owned = name.to_string();
        let handle = tokio::task::spawn_blocking(move || match name_owned.as_str() {
            "CPU" => cpu::run(&ctx_worker, full),
            "RAM" => memory::run(&ctx_worker, full),
            "GPU" => gpu::run(&ctx_worker, full),
            "Storage" => storage_worker::run(&ctx_worker, full),
            "Thermal" => thermal::run(&ctx_worker, full),
            "System" => system::run(&ctx_worker, full),
            other => Err(anyhow!("Test không tồn tại: {other}")),
        });
        watchdog::run_with_watchdog(self.ctx, name, timeout, async move {
            match handle.await {
                Ok(result) => result,
                Err(err) => Err(anyhow!(err)),
            }
        })
        .await
    }

    fn skipped_now(&self, name: &str, progress: f64) -> SampledOutcome {
        self.clear_skip();
        self.emit(name, "skipped", progress, "Đã bỏ qua bài test theo yêu cầu");
        SampledOutcome::skipped(name)
    }

    /// Chạy toàn bộ mẫu của một bài. `base`/`unit` dùng để tính tiến độ tổng hợp.
    pub async fn run(&self, name: &str, full: bool, base: f64, unit: f64) -> Result<SampledOutcome> {
        let def: &'static TestDefinition = definition(name)?;
        let configured = self.ctx.settings_snapshot().test_timeout_secs.max(5);
        let mut timeout = configured;
        let mut durations: Vec<f64> = Vec::new();
        let mut seconds = 0.0;

        let initial = planned_runs(def, full);
        let planned = def.warmup_runs + initial;
        let mut warmup_values: Vec<f64> = Vec::new();

        // Mẫu khởi động: đo thật nhưng không tính vào điểm.
        for i in 0..def.warmup_runs {
            let current_progress = base + unit * (i as f64 / planned as f64);
            if self.skip_requested() {
                return Ok(self.skipped_now(name, current_progress));
            }
            self.emit(
                name,
                "running",
                current_progress,
                &format!("Khởi động (mẫu {}/{}) — không tính điểm", i + 1, def.warmup_runs),
            );
            let out = self.once(name, full, timeout).await?;
            seconds += out.seconds;
            durations.push(out.seconds);
            warmup_values.push(sample_value(def, &out));
            timeout = Self::auto_timeout(&durations, configured);
        }

        let mut samples: Vec<f64> = Vec::new();
        let mut metrics: Vec<Metric> = Vec::new();
        let mut target = initial;

        loop {
            let index = samples.len() as u32;
            let current_progress = base + unit * ((def.warmup_runs + index) as f64 / planned as f64);
            if self.skip_requested() {
                return Ok(self.skipped_now(name, current_progress));
            }
            self.emit(
                name,
                "running",
                current_progress,
                &format!("Mẫu {}/{}", index + 1, target),
            );

            // Một lần thử lại cho lỗi thoáng qua; lỗi an toàn/dừng không được nuốt.
            let mut retries = 0u8;
            let out = loop {
                match self.once(name, full, timeout).await {
                    Ok(out) => break out,
                    Err(err) => {
                        if self.ctx.should_stop() {
                            return Err(err);
                        }
                        retries += 1;
                        if retries > 1 {
                            return Err(err);
                        }
                        self.emit(name, "running", base, &format!("Mẫu lỗi, thử lại: {err}"));
                    }
                }
            };

            seconds += out.seconds;
            durations.push(out.seconds);
            let value = sample_value(def, &out);
            samples.push(value);
            // Giữ lại bộ metric của mẫu cuối để exported result có số liệu thô.
            metrics.clear();
            metrics.extend(out.metrics.iter().cloned());
            timeout = Self::auto_timeout(&durations, configured);

            if samples.len() as u32 >= target {
                let current = summarize(&samples).unwrap_or_default();
                if should_extend(&current, def, samples.len() as u32, full)
                    && (samples.len() as u32) < max_runs(def, full)
                {
                    target += 1;
                    self.emit(
                        name,
                        "running",
                        base + unit * 0.99,
                        &format!(
                            "Độ lệch {:.1}% > {:.1}% — thêm mẫu {}/{}",
                            current.cv_percent,
                            def.stdev_threshold_pct,
                            target,
                            max_runs(def, full)
                        ),
                    );
                    continue;
                }
                break;
            }
        }

        let stats = summarize(&samples).unwrap_or_default();
        let runs = samples.len() as u32;
        Ok(SampledOutcome {
            name: name.to_string(),
            value: stats.mean,
            stats,
            samples,
            warmup: warmup_values,
            runs,
            skipped: false,
            metrics,
            seconds,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn auto_timeout_bat_dau_tu_cau_hinh() {
        assert_eq!(Runner::auto_timeout(&[], 60), 60);
    }

    #[test]
    fn auto_timeout_la_ba_lan_thoi_gian_trung_binh() {
        // 2 + 4 -> trung bình 3 -> 9 giây.
        assert_eq!(Runner::auto_timeout(&[2.0, 4.0], 60), 9);
    }

    #[test]
    fn auto_timeout_co_tran() {
        assert_eq!(Runner::auto_timeout(&[100.0], 10), 30);
        assert_eq!(Runner::auto_timeout(&[0.0], 10), 5);
    }
}

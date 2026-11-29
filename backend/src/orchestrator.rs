//! State machine điều phối phiên đo theo phương pháp luận mới:
//! định nghĩa bài test tách riêng, warm-up + lặp mẫu + kiểm tra độ lệch chuẩn,
//! timeout tự suy từ thời gian đo, nghỉ hạ nhiệt giữa các bài,
//! lưu đầy đủ mẫu/thống kê/thông tin hệ thống vào kết quả.
//!
//! Giao thức JSON-RPC và các trường kết quả cũ vẫn giữ nguyên để frontend
//! không phải thay đổi.

use crate::ipc::notification;
use crate::methodology::{
    definition,
    planned_units,
    runner::{Runner, SampledOutcome},
};
use crate::safety::{SafetyContext, Settings, STOP_USER};
use crate::scoring;
use crate::storage::{baseline::BaselineStore, RunRecord, SampleStats};
use crate::workers::system;
use anyhow::{anyhow, Result};
use chrono::Local;
use serde::Serialize;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::{mpsc, Mutex};

#[derive(Debug, Clone, Serialize)]
struct AppState {
    state: String,
    run_id: Option<String>,
    current_test: Option<String>,
    progress: f64,
    message: Option<String>,
}

impl Default for AppState {
    fn default() -> Self {
        Self {
            state: "idle".into(),
            run_id: None,
            current_test: None,
            progress: 0.0,
            message: None,
        }
    }
}

/// Kết thúc của một phiên đo; mọi nhánh đều dẫn tới notification SYSTEM cuối.
enum Finish {
    Done(f64),
    Error(String),
    Stopped(String),
}

struct Inner {
    state: Mutex<AppState>,
    events: mpsc::UnboundedSender<Value>,
    event_rx: std::sync::Mutex<Option<mpsc::UnboundedReceiver<Value>>>,
    baseline: Mutex<BaselineStore>,
    // Không có cờ stop riêng: SafetyContext là nguồn sự thật duy nhất.
    safety: Arc<SafetyContext>,
    last_results: Mutex<Option<Value>>,
    temp_dir: PathBuf,
}

#[derive(Clone)]
pub struct Orchestrator {
    inner: Arc<Inner>,
}

/// Dùng bởi IPC server để trả -32601 thay vì lỗi chung.
pub fn is_known_method(method: &str) -> bool {
    matches!(
        method,
        "get_system_info"
            | "get_basic_info"
            | "get_info_field"
            | "preflight"
            | "start_benchmark"
            | "stop"
            | "get_status"
            | "get_results"
            | "list_runs"
            | "compare"
            | "reset_baseline"
            | "acknowledge_crash"
            | "update_settings"
    )
}

fn new_run_id() -> String {
    let now = Local::now();
    format!(
        "run-{}-{:03}",
        now.format("%Y%m%d-%H%M%S"),
        now.timestamp_subsec_millis()
    )
}

impl Orchestrator {
    pub fn new(temp_dir: PathBuf) -> Result<Self> {
        std::fs::create_dir_all(&temp_dir)?;
        let (tx, rx) = mpsc::unbounded_channel();
        let safety = SafetyContext::new(temp_dir.clone(), tx.clone());
        let baseline = BaselineStore::load(temp_dir.join("baseline.json"));
        Ok(Self {
            inner: Arc::new(Inner {
                state: Mutex::new(AppState::default()),
                events: tx,
                event_rx: std::sync::Mutex::new(Some(rx)),
                baseline: Mutex::new(baseline),
                safety: Arc::new(safety),
                last_results: Mutex::new(None),
                temp_dir,
            }),
        })
    }

    pub fn subscribe_events(&self) -> mpsc::UnboundedReceiver<Value> {
        self.inner
            .event_rx
            .lock()
            .unwrap()
            .take()
            .expect("subscribe_events chỉ được gọi một lần")
    }

    fn emit(&self, test: &str, status: &str, progress: f64, message: &str, run_id: &str) {
        let _ = self.inner.events.send(notification(
            "progress",
            json!({
                "run_id": run_id,
                "test": test,
                "status": status,
                "progress": progress,
                "message": message,
            }),
        ));
    }

    fn crash_marker(&self) -> PathBuf {
        self.inner.temp_dir.join("run_state.json")
    }

    /// Đặt chỗ `preparing` ngay trước preflight, đồng thời chặn start chồng lấp.
    async fn reserve_preparing(&self) -> Result<String> {
        let mut s = self.inner.state.lock().await;
        if matches!(s.state.as_str(), "running" | "stopping" | "preparing") {
            return Err(anyhow!(
                "Đang có phiên đo ở trạng thái '{}' — không thể bắt đầu phiên mới",
                s.state
            ));
        }
        let run_id = new_run_id();
        *s = AppState {
            state: "preparing".into(),
            run_id: Some(run_id.clone()),
            current_test: None,
            progress: 0.0,
            message: Some("Đang chuẩn bị phiên đo".into()),
        };
        Ok(run_id)
    }

    async fn revert_to_idle(&self) {
        let mut s = self.inner.state.lock().await;
        if s.state == "preparing" {
            *s = AppState::default();
        }
    }

    fn stop_finish(ctx: &SafetyContext) -> Finish {
        let reason = ctx
            .stop_reason()
            .unwrap_or_else(|| "Đã nhận lệnh dừng khẩn cấp".to_string());
        if ctx.stop_kind() == STOP_USER {
            Finish::Stopped(reason)
        } else {
            Finish::Error(reason)
        }
    }

    pub async fn dispatch(&self, method: &str, params: &Value) -> Result<Value> {
        match method {
            "get_system_info" => Ok(serde_json::to_value(system::collect())?),
            "get_basic_info" => system::collect_basic(&self.inner.safety),
            "get_info_field" => {
                let key = params
                    .get("key")
                    .and_then(serde_json::Value::as_str)
                    .ok_or_else(|| anyhow!("Thiếu tham số 'key' cho get_info_field"))?;
                system::info_field(&self.inner.safety, key)
            }
            "preflight" => self.preflight().await,
            "start_benchmark" => self.start(params).await,
            "stop" => {
                let reason = "Người dùng bấm DỪNG KHẨN CẤP";
                let run_id = {
                    let mut s = self.inner.state.lock().await;
                    if matches!(s.state.as_str(), "running" | "preparing") {
                        s.state = "stopping".into();
                    }
                    s.run_id.clone().unwrap_or_default()
                };
                self.inner.safety.request_user_stop(reason);
                self.emit("SAFETY", "stopped", 0.0, reason, &run_id);
                Ok(json!({ "stopped": true }))
            }
            "get_status" => Ok(serde_json::to_value(self.inner.state.lock().await.clone())?),
            "get_results" => Ok(self.inner.last_results.lock().await.clone().unwrap_or(Value::Null)),
            "list_runs" => Ok(json!({ "runs": self.inner.baseline.lock().await.list_runs() })),
            "compare" => {
                let ids = params
                    .get("run_ids")
                    .and_then(Value::as_array)
                    .map(|a| {
                        a.iter()
                            .filter_map(Value::as_str)
                            .map(String::from)
                            .collect::<Vec<_>>()
                    })
                    .unwrap_or_default();
                Ok(json!({ "runs": self.inner.baseline.lock().await.find_runs(&ids) }))
            }
            "reset_baseline" => {
                self.inner.baseline.lock().await.reset()?;
                let _ = std::fs::remove_file(self.crash_marker());
                Ok(json!({ "ok": true }))
            }
            "acknowledge_crash" => {
                let _ = std::fs::remove_file(self.crash_marker());
                Ok(json!({ "ok": true }))
            }
            "update_settings" => {
                let settings = Settings::from_value(params.clone())
                    .map_err(|e| anyhow!("Cài đặt không hợp lệ: {e}"))?;
                settings.save(&self.inner.temp_dir)?;
                self.inner.safety.apply_settings(settings.clone());
                Ok(serde_json::to_value(settings)?)
            }
            other => Err(anyhow!("Method không tồn tại: {other}")),
        }
    }

    async fn preflight(&self) -> Result<Value> {
        let mut value = system::preflight(&self.inner.safety)?;
        if self.crash_marker().exists() && value.get("warnings").is_some() {
            if let Some(arr) = value.get_mut("warnings").and_then(Value::as_array_mut) {
                arr.push(json!("Phát hiện phiên đo trước chưa hoàn tất — vào Settings để bỏ qua"));
            }
        }
        Ok(value)
    }

    async fn start(&self, params: &Value) -> Result<Value> {
        let run_id = self.reserve_preparing().await?;

        let mode = params
            .get("mode")
            .and_then(Value::as_str)
            .unwrap_or("quick")
            .to_string();
        if mode != "quick" && mode != "full" {
            self.revert_to_idle().await;
            return Err(anyhow!("mode chỉ là 'quick' hoặc 'full'"));
        }
        let full = mode == "full";
        if !params
            .get("acknowledged")
            .and_then(Value::as_bool)
            .unwrap_or(false)
        {
            self.revert_to_idle().await;
            return Err(anyhow!("Bạn phải bấm 'Tôi đã sẵn sàng' trước khi chạy"));
        }

        // Reset cờ stop của phiên trước ngay từ đầu phiên mới.
        self.inner.safety.reset_stop();

        let pre = match self.preflight().await {
            Ok(v) => v,
            Err(e) => {
                self.revert_to_idle().await;
                return Err(e);
            }
        };
        if !pre.get("ready").and_then(Value::as_bool).unwrap_or(false) {
            self.revert_to_idle().await;
            return Err(anyhow!("Pre-flight chưa đạt: hãy cắm sạc trước khi đo"));
        }
        if self.inner.safety.should_stop() {
            let reason = self
                .inner
                .safety
                .stop_reason()
                .unwrap_or_else(|| "Đã nhận lệnh dừng khẩn cấp".to_string());
            {
                let mut s = self.inner.state.lock().await;
                s.state = "stopped".into();
                s.progress = 1.0;
                s.current_test = None;
                s.message = Some(reason.clone());
            }
            self.emit("SYSTEM", "stopped", 1.0, &reason, &run_id);
            return Ok(json!({ "run_id": run_id, "started": false, "stopped": true }));
        }
        let safe_mode = self.inner.safety.settings_snapshot().safe_mode;
        if safe_mode && mode == "full" {
            self.revert_to_idle().await;
            return Err(anyhow!("Chế độ an toàn đang bật — chỉ cho phép chạy nhanh 5 phút"));
        }

        let tests: Vec<String> = params
            .get("tests")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(Value::as_str)
                    .map(String::from)
                    .collect()
            })
            .unwrap_or_else(|| {
                vec![
                    "CPU".into(),
                    "RAM".into(),
                    "GPU".into(),
                    "Storage".into(),
                    "Thermal".into(),
                    "System".into(),
                ]
            });
        if tests.is_empty() {
            self.revert_to_idle().await;
            return Err(anyhow!("Chưa chọn test nào"));
        }

        // Validate tên bài theo bảng định nghĩa và lập kế hoạch số mẫu.
        let mut plan: Vec<(String, u32)> = Vec::new();
        for test in &tests {
            let def = match definition(test) {
                Ok(def) => def,
                Err(_) => {
                    self.revert_to_idle().await;
                    return Err(anyhow!("Test không tồn tại: {test}"));
                }
            };
            plan.push((test.clone(), planned_units(def, full)));
        }
        let total_units: u32 = plan.iter().map(|(_, units)| *units).sum();
        // Chụp cấu hình máy một lần cho mỗi phiên đo (không phải benchmark).
        let system_info = serde_json::to_value(system::collect()).unwrap_or(Value::Null);

        let marker = json!({
            "run_id": run_id,
            "mode": mode,
            "tests": tests,
            "total_units": total_units,
            "started": Local::now().to_rfc3339(),
        });
        let _ = std::fs::write(self.crash_marker(), serde_json::to_string_pretty(&marker)?);

        {
            let mut s = self.inner.state.lock().await;
            *s = AppState {
                state: "running".into(),
                run_id: Some(run_id.clone()),
                current_test: None,
                progress: 0.0,
                message: Some("Bắt đầu phiên đo".into()),
            };
        }
        self.inner.safety.start_monitor();

        let this = self.clone();
        let rid = run_id.clone();
        let m = mode.clone();
        tokio::spawn(async move {
            this.run_tests(rid, m, plan, total_units, system_info).await;
        });

        Ok(json!({ "run_id": run_id, "started": true }))
    }

    /// Nghỉ giữa hai bài nếu nhiệt còn cao (hành vi `watchdog` của PTS).
    /// Không bật cờ dừng khi mới chỉ chờ hạ nhiệt.
    async fn cooldown_before(&self, test: &str, run_id: &str, progress: f64) -> Result<()> {
        let ctx = &self.inner.safety;
        let (cpu_max, gpu_max) = {
            let settings = ctx.settings();
            (settings.cpu_temp_max, settings.gpu_temp_max)
        };
        let too_hot = |cpu: Option<f32>, gpu: Option<f32>| {
            cpu.map(|t| t > cpu_max).unwrap_or(false) || gpu.map(|t| t > gpu_max).unwrap_or(false)
        };
        let (cpu, gpu) = ctx.last_temps.lock().map(|g| *g).unwrap_or((None, None));
        if !too_hot(cpu, gpu) {
            return Ok(());
        }

        self.emit(test, "running", progress, "Nhiệt cao — chờ hạ nhiệt trước bài đo...", run_id);
        for _ in 0..120 {
            tokio::time::sleep(Duration::from_secs(1)).await;
            if ctx.should_stop() {
                return Ok(());
            }
            let (c, g) = ctx.last_temps.lock().map(|v| *v).unwrap_or((None, None));
            if !too_hot(c, g) {
                return Ok(());
            }
        }
        let reason = "Nhiệt độ vẫn vượt ngưỡng sau 120 giây — dừng để bảo vệ phần cứng";
        ctx.request_stop(reason);
        Err(anyhow!(reason))
    }

    fn record_outcome(
        out: SampledOutcome,
        raw_scores: &mut BTreeMap<String, f64>,
        all_metrics: &mut BTreeMap<String, Vec<crate::storage::Metric>>,
        timings: &mut BTreeMap<String, f64>,
        statistics: &mut BTreeMap<String, SampleStats>,
        samples: &mut BTreeMap<String, Vec<f64>>,
    ) {
        raw_scores.insert(out.name.clone(), out.value);
        all_metrics.insert(out.name.clone(), out.metrics);
        timings.insert(out.name.clone(), out.seconds);
        statistics.insert(out.name.clone(), out.stats.clone());
        samples.insert(out.name, out.samples);
    }

    async fn run_tests(
        &self,
        run_id: String,
        mode: String,
        plan: Vec<(String, u32)>,
        total_units: u32,
        system_info: Value,
    ) {
        let ctx = self.inner.safety.clone();
        ctx.start_monitor();
        let full = mode == "full";
        let total = total_units.max(1) as f64;
        let mut completed_units = 0u32;
        let mut raw_scores: BTreeMap<String, f64> = BTreeMap::new();
        let mut all_metrics: BTreeMap<String, Vec<crate::storage::Metric>> = BTreeMap::new();
        let mut timings: BTreeMap<String, f64> = BTreeMap::new();
        let mut statistics: BTreeMap<String, SampleStats> = BTreeMap::new();
        let mut samples: BTreeMap<String, Vec<f64>> = BTreeMap::new();
        let mut finish = Finish::Done(0.0);

        for (test, units) in &plan {
            // Kiểm tra stop ở đầu mỗi vòng: không chạy bài tiếp theo sau khi dừng.
            if ctx.should_stop() {
                finish = Self::stop_finish(&ctx);
                break;
            }
            let base = completed_units as f64 / total;
            {
                let mut s = self.inner.state.lock().await;
                s.current_test = Some(test.clone());
                s.progress = base;
                s.message = Some(format!("Đang đo {test}"));
            }
            self.emit(test, "running", base, "Đang chuẩn bị...", &run_id);

            if let Err(err) = self.cooldown_before(test, &run_id, base).await {
                let msg = format!("{err:#}");
                tracing::error!("{msg}");
                self.emit(test, "error", base, &msg, &run_id);
                finish = if ctx.should_stop() {
                    Self::stop_finish(&ctx)
                } else {
                    Finish::Error(msg)
                };
                break;
            }

            tracing::info!("Bắt đầu test {test} (mode={mode}, units={units})");
            match Runner::new(&ctx, &self.inner.events, &run_id)
                .run(test, full, base, *units as f64 / total)
                .await
            {
                Ok(outcome) => {
                    completed_units += *units;
                    if outcome.skipped {
                        self.emit(test, "skipped", completed_units as f64 / total, "Đã bỏ qua bài test", &run_id);
                        continue;
                    }
                    let message = format!(
                        "{} mẫu · CV {:.1}% · {:.1}s",
                        outcome.runs, outcome.stats.cv_percent, outcome.seconds
                    );
                    Self::record_outcome(
                        outcome,
                        &mut raw_scores,
                        &mut all_metrics,
                        &mut timings,
                        &mut statistics,
                        &mut samples,
                    );
                    self.emit(test, "done", completed_units as f64 / total, &message, &run_id);
                }
                Err(err) => {
                    completed_units += *units;
                    let msg = format!("Lỗi test {test}: {err:#}");
                    tracing::error!("{msg}");
                    let status = if ctx.should_stop() { "stopped" } else { "error" };
                    self.emit(test, status, (completed_units as f64 / total).min(0.99), &msg, &run_id);
                    finish = if ctx.should_stop() {
                        Self::stop_finish(&ctx)
                    } else {
                        Finish::Error(msg)
                    };
                    break;
                }
            }
        }

        if matches!(finish, Finish::Done(_)) && ctx.should_stop() {
            finish = Self::stop_finish(&ctx);
        }

        match &finish {
            Finish::Done(_) => {
                let mapped = scoring::map_raw_scores(&raw_scores);
                let (scores, mut warnings) = scoring::compute_scores(
                    &mapped,
                    &all_metrics,
                    &*self.inner.baseline.lock().await,
                );

                // Độ lệch giữa các mẫu là một phần của kết quả, không được giấu.
                for (test, stats) in &statistics {
                    if let Ok(def) = definition(test) {
                        if stats.cv_percent > def.stdev_threshold_pct {
                            warnings.push(format!(
                                "{test}: độ lệch {:.1}% giữa {} mẫu vượt ngưỡng {:.1}% — điểm tin cậy thấp",
                                stats.cv_percent, stats.count, def.stdev_threshold_pct
                            ));
                        }
                    }
                }

                // Marker của phiên hiện tại đã không còn là "phiên trước chưa xong".
                let _ = std::fs::remove_file(self.crash_marker());
                warnings.append(
                    &mut self
                        .preflight()
                        .await
                        .ok()
                        .and_then(|v| {
                            v.get("warnings")
                                .and_then(Value::as_array)
                                .map(|a| {
                                    a.iter()
                                        .filter_map(Value::as_str)
                                        .map(String::from)
                                        .collect()
                                })
                        })
                        .unwrap_or_default(),
                );

                let record = RunRecord {
                    run_id: run_id.clone(),
                    timestamp: Local::now().to_rfc3339(),
                    mode,
                    scores: scores.clone(),
                    metrics: all_metrics,
                    timings,
                    warnings,
                    system_info: Some(system_info),
                    statistics,
                    samples,
                };
                let results = record.to_value();
                let overall = scores.get("overall").copied().unwrap_or(0.0);
                if let Err(e) = self.inner.baseline.lock().await.add_run(record) {
                    tracing::warn!("Không lưu baseline: {e}");
                }
                *self.inner.last_results.lock().await = Some(results);
                let _ = std::fs::remove_file(self.crash_marker());
                finish = Finish::Done(overall);
            }
            Finish::Error(msg) => {
                let marker = json!({ "run_id": run_id, "error": msg, "recoverable": true });
                let _ = std::fs::write(
                    self.crash_marker(),
                    serde_json::to_string_pretty(&marker).unwrap_or_default(),
                );
            }
            Finish::Stopped(_) => {
                // Dừng có chủ đích: không lưu kết quả sai, dọn marker.
                let _ = std::fs::remove_file(self.crash_marker());
            }
        }

        ctx.stop_monitor();
        let (state, status, message) = match &finish {
            Finish::Done(overall) => (
                "done",
                "done",
                format!("Hoàn tất — điểm tổng {overall:.1}/10"),
            ),
            Finish::Error(msg) => ("error", "error", msg.clone()),
            Finish::Stopped(msg) => ("stopped", "stopped", msg.clone()),
        };
        {
            let mut s = self.inner.state.lock().await;
            s.state = state.into();
            s.current_test = None;
            s.progress = 1.0;
            s.message = Some(message.clone());
        }
        self.emit("SYSTEM", status, 1.0, &message, &run_id);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn run_id_has_millisecond_precision() {
        let id = new_run_id();
        let millis = id.rsplit('-').next().unwrap();
        assert_eq!(millis.len(), 3);
        assert!(millis.chars().all(|c| c.is_ascii_digit()));

        let ids: Vec<String> = (0..5)
            .map(|_| {
                std::thread::sleep(std::time::Duration::from_millis(2));
                new_run_id()
            })
            .collect();
        assert_eq!(ids.iter().collect::<std::collections::BTreeSet<_>>().len(), ids.len());
    }

    #[test]
    fn known_methods_are_listed() {
        assert!(is_known_method("start_benchmark"));
        assert!(is_known_method("update_settings"));
        assert!(!is_known_method("not_a_method"));
    }
}

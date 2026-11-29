//! Safety supervisor: watchdog, thermal guard, memory guard, disk guard,
//! GPU guard, emergency stop và chế độ an toàn. Mọi worker đều phải gọi check().
//! Stop chỉ có MỘT nguồn sự thật: cờ trong SafetyContext.

pub mod disk_guard;
pub mod emergency_stop;
pub mod gpu_guard;
pub mod memory_guard;
pub mod thermal_guard;
pub mod watchdog;

use anyhow::{anyhow, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};
use std::sync::{Arc, Mutex, RwLock, RwLockReadGuard};
use std::thread::JoinHandle;
use std::time::Duration;
use tokio::sync::mpsc::UnboundedSender;

/// Không ai yêu cầu dừng.
pub const STOP_NONE: u8 = 0;
/// Người dùng gọi RPC `stop` (phiên đo kết thúc bằng `stopped`).
pub const STOP_USER: u8 = 1;
/// Watchdog hoặc safety guard (nhiệt/RAM) yêu cầu dừng (kết thúc `error`).
pub const STOP_SAFETY: u8 = 2;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Settings {
    pub cpu_temp_max: f32,
    pub gpu_temp_max: f32,
    /// Tỷ lệ RAM đã dùng tối đa (0..1), không phải phần trăm.
    pub ram_used_max: f32,
    pub test_timeout_secs: u64,
    pub safe_mode: bool,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            cpu_temp_max: 95.0,
            gpu_temp_max: 90.0,
            ram_used_max: 0.85,
            test_timeout_secs: 60,
            safe_mode: false,
        }
    }
}

impl Settings {
    fn path(root: &PathBuf) -> PathBuf {
        root.join("settings.json")
    }

    /// Parse khóa chính xác từ frontend; sai kiểu/thiếu khóa -> Err.
    pub fn from_value(value: Value) -> Result<Self> {
        let parsed: Settings = serde_json::from_value(value)?;
        Ok(parsed.clamped())
    }

    /// Giữ mọi giá trị trong khoảng an toàn, chặn NaN/Inf.
    pub fn clamped(mut self) -> Self {
        if !self.cpu_temp_max.is_finite() {
            self.cpu_temp_max = 95.0;
        }
        if !self.gpu_temp_max.is_finite() {
            self.gpu_temp_max = 90.0;
        }
        if !self.ram_used_max.is_finite() {
            self.ram_used_max = 0.85;
        }
        self.cpu_temp_max = self.cpu_temp_max.clamp(50.0, 110.0);
        self.gpu_temp_max = self.gpu_temp_max.clamp(50.0, 110.0);
        self.ram_used_max = self.ram_used_max.clamp(0.5, 0.99);
        self.test_timeout_secs = self.test_timeout_secs.clamp(5, 600);
        self
    }

    pub fn load(root: &PathBuf) -> Self {
        std::fs::read_to_string(Self::path(root))
            .ok()
            .and_then(|s| serde_json::from_str::<Settings>(&s).ok())
            .map(Settings::clamped)
            .unwrap_or_default()
    }

    pub fn save(&self, root: &PathBuf) -> Result<()> {
        std::fs::write(Self::path(root), serde_json::to_string_pretty(self)?)?;
        Ok(())
    }
}

/// Ngữ cảnh an toàn được clone cho từng worker (chỉ chứa Arc, không copy dữ liệu lớn).
#[derive(Clone)]
pub struct SafetyContext {
    pub stop: Arc<AtomicBool>,
    stop_kind: Arc<AtomicU8>,
    stop_reason: Arc<Mutex<Option<String>>>,
    pub temp_dir: PathBuf,
    pub events: UnboundedSender<Value>,
    /// Cài đặt có interior mutability: update_settings áp dụng ngay cho worker.
    pub settings: Arc<RwLock<Settings>>,
    pub last_temps: Arc<Mutex<(Option<f32>, Option<f32>)>>,
    monitor_stop: Arc<AtomicBool>,
    monitor_handle: Arc<Mutex<Option<JoinHandle<()>>>>,
}

impl SafetyContext {
    pub fn new(temp_dir: PathBuf, events: UnboundedSender<Value>) -> Self {
        std::fs::create_dir_all(&temp_dir).ok();
        let settings = Settings::load(&temp_dir);
        Self {
            stop: Arc::new(AtomicBool::new(false)),
            stop_kind: Arc::new(AtomicU8::new(STOP_NONE)),
            stop_reason: Arc::new(Mutex::new(None)),
            temp_dir,
            events,
            settings: Arc::new(RwLock::new(settings)),
            last_temps: Arc::new(Mutex::new((None, None))),
            monitor_stop: Arc::new(AtomicBool::new(false)),
            monitor_handle: Arc::new(Mutex::new(None)),
        }
    }

    /// Dùng cho worker: `let s = ctx.settings(); s.ram_used_max`.
    pub fn settings(&self) -> RwLockReadGuard<'_, Settings> {
        self.settings
            .read()
            .unwrap_or_else(|e| e.into_inner())
    }

    pub fn settings_snapshot(&self) -> Settings {
        self.settings().clone()
    }

    pub fn apply_settings(&self, settings: Settings) {
        let mut guard = self.settings.write().unwrap_or_else(|e| e.into_inner());
        *guard = settings;
    }

    pub fn should_stop(&self) -> bool {
        self.stop.load(Ordering::SeqCst)
    }

    pub fn stop_kind(&self) -> u8 {
        self.stop_kind.load(Ordering::SeqCst)
    }

    pub fn stop_reason(&self) -> Option<String> {
        self.stop_reason
            .lock()
            .ok()
            .and_then(|guard| guard.clone())
    }

    /// Gọi ở đầu mỗi phiên đo để xóa lệnh dừng của phiên trước.
    pub fn reset_stop(&self) {
        self.stop.store(false, Ordering::SeqCst);
        self.stop_kind.store(STOP_NONE, Ordering::SeqCst);
        if let Ok(mut reason) = self.stop_reason.lock() {
            *reason = None;
        }
        // Nhiệt độ cũ (có thể đã gây trip) không được chặn phiên mới.
        if let Ok(mut temps) = self.last_temps.lock() {
            *temps = (None, None);
        }
    }

    pub fn request_user_stop(&self, reason: &str) {
        self.request_stop_kind(STOP_USER, reason);
    }

    pub fn request_stop(&self, reason: &str) {
        self.request_stop_kind(STOP_SAFETY, reason);
    }

    fn request_stop_kind(&self, kind: u8, reason: &str) {
        self.stop.store(true, Ordering::SeqCst);
        // Lý do đầu tiên là lý do có ý nghĩa nhất (user > watchdog > monitor).
        if self
            .stop_kind
            .compare_exchange(STOP_NONE, kind, Ordering::SeqCst, Ordering::SeqCst)
            .is_ok()
        {
            if let Ok(mut guard) = self.stop_reason.lock() {
                *guard = Some(reason.to_string());
            }
            tracing::warn!("DỪNG KHẨN CẤP: {reason}");
            let _ = self.events.send(crate::ipc::notification(
                "progress",
                serde_json::json!({
                    "run_id": "",
                    "test": "SAFETY",
                    "status": "error",
                    "progress": 0.0,
                    "message": format!("Dừng khẩn cấp: {reason}"),
                }),
            ));
        }
    }

    /// Tương thích với watchdog: dừng vì lý do an toàn, có notification SAFETY.
    pub fn emergency_stop(&self, reason: &str) {
        self.request_stop(reason);
    }

    /// Kiểm tra trước mỗi bước đo và trong các vòng lặp dài.
    pub fn check(&self) -> Result<()> {
        if self.should_stop() {
            return Err(anyhow!(
                "Đã nhận lệnh dừng khẩn cấp: {}",
                self.stop_reason().unwrap_or_default()
            ));
        }
        thermal_guard::assert_safe(self)?;
        memory_guard::assert_safe(self)?;
        gpu_guard::assert_safe(self)?;
        Ok(())
    }

    pub fn memory_usage_ratio(&self) -> f64 {
        memory_guard::usage_ratio()
    }

    pub fn sample_temperatures(&self) {
        let (cpu, gpu) = thermal_guard::sample();
        if let Ok(mut guard) = self.last_temps.lock() {
            *guard = (cpu, gpu);
        }
    }

    /// Monitor nền ~2s/lần; tự dừng khi vượt ngưỡng hoặc khi gọi stop_monitor().
    pub fn start_monitor(&self) {
        if let Ok(mut guard) = self.monitor_handle.lock() {
            if guard.is_some() {
                return;
            }
            let ctx = self.clone();
            let stop = self.monitor_stop.clone();
            stop.store(false, Ordering::SeqCst);
            let handle = std::thread::Builder::new()
                .name("temp-monitor".to_string())
                .spawn(move || {
                    while !stop.load(Ordering::SeqCst) {
                        ctx.sample_temperatures();
                        let (cpu, gpu) = ctx
                            .last_temps
                            .lock()
                            .map(|g| *g)
                            .unwrap_or((None, None));
                        let (cpu_max, gpu_max) = {
                            let s = ctx.settings();
                            (s.cpu_temp_max, s.gpu_temp_max)
                        };
                        let reason = match (cpu, gpu) {
                            (Some(t), _) if t > cpu_max => Some(format!(
                                "CPU {t:.1}°C vượt ngưỡng {cpu_max:.0}°C"
                            )),
                            (_, Some(t)) if t > gpu_max => Some(format!(
                                "GPU {t:.1}°C vượt ngưỡng {gpu_max:.0}°C"
                            )),
                            _ => None,
                        };
                        if let Some(reason) = reason {
                            ctx.emergency_stop(&reason);
                            thermal_guard::cooldown(&ctx);
                            break;
                        }
                        for _ in 0..20 {
                            if stop.load(Ordering::SeqCst) {
                                break;
                            }
                            std::thread::sleep(Duration::from_millis(100));
                        }
                    }
                });
            if let Ok(handle) = handle {
                *guard = Some(handle);
            }
        }
    }

    pub fn stop_monitor(&self) {
        self.monitor_stop.store(true, Ordering::SeqCst);
        if let Ok(mut guard) = self.monitor_handle.lock() {
            if let Some(handle) = guard.take() {
                let _ = handle.join();
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_default_is_strict_enough() {
        let s = Settings::default();
        assert_eq!(s.cpu_temp_max, 95.0);
        assert_eq!(s.gpu_temp_max, 90.0);
        assert!((s.ram_used_max - 0.85).abs() < 1e-9);
        assert_eq!(s.test_timeout_secs, 60);
    }

    #[test]
    fn settings_from_value_clamps_and_rejects_bad_keys() {
        let ok = serde_json::json!({
            "cpu_temp_max": 200.0,
            "gpu_temp_max": 10.0,
            "ram_used_max": 1.5,
            "test_timeout_secs": 1,
            "safe_mode": true,
        });
        let s = Settings::from_value(ok).unwrap();
        assert_eq!(s.cpu_temp_max, 110.0);
        assert_eq!(s.gpu_temp_max, 50.0);
        assert_eq!(s.ram_used_max, 0.99);
        assert_eq!(s.test_timeout_secs, 5);
        assert!(s.safe_mode);

        let missing = serde_json::json!({ "cpu_temp_max": 95.0 });
        assert!(Settings::from_value(missing).is_err());
    }

    #[test]
    fn applied_settings_are_visible_to_workers() {
        let (tx, _rx) = tokio::sync::mpsc::unbounded_channel();
        let ctx = SafetyContext::new(std::env::temp_dir().join("YourBenchmarkTestSettings"), tx);
        let mut s = ctx.settings_snapshot();
        s.ram_used_max = 0.6;
        ctx.apply_settings(s);
        assert!((ctx.settings().ram_used_max - 0.6).abs() < 1e-9);
    }

    #[test]
    fn stop_flag_reset_works() {
        let (tx, _rx) = tokio::sync::mpsc::unbounded_channel();
        let ctx = SafetyContext::new(std::env::temp_dir().join("YourBenchmarkTest"), tx);
        assert!(!ctx.should_stop());
        assert_eq!(ctx.stop_kind(), STOP_NONE);
        ctx.emergency_stop("test");
        assert!(ctx.should_stop());
        assert_eq!(ctx.stop_kind(), STOP_SAFETY);
        assert!(ctx.check().is_err());
        ctx.reset_stop();
        assert!(!ctx.should_stop());
        assert_eq!(ctx.stop_kind(), STOP_NONE);
        assert!(ctx.check().is_ok());
    }
}

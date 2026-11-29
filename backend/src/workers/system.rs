//! System worker: thu thập OS, CPU, RAM, GPU, BIOS, driver, pin, quyền admin,
//! số app đang chạy và trạng thái cập nhật Windows cho pre-flight check.

use super::{average, metric};
use crate::safety::SafetyContext;
use crate::storage::TestOutcome;
use crate::workers::gpu;
use serde::Serialize;
use serde_json::json;
use sysinfo::System;
use anyhow::{bail, Result};

#[derive(Debug, Clone, Serialize)]
pub struct SystemInfo {
    pub os: String,
    pub cpu: String,
    pub cpu_cores: usize,
    pub cpu_threads: usize,
    pub ram_total_gb: f64,
    pub ram_speed_mhz: u32,
    pub gpu: String,
    pub gpu_vram_mb: u64,
    pub storage: String,
    pub bios: String,
    pub refresh_rate_hz: u32,
    pub resolution: String,
    pub hdr: bool,
}

fn ps_value(script: &str) -> String {
    crate::utils::powershell::run(script).unwrap_or_default()
}

pub fn collect() -> SystemInfo {
    let mut sys = System::new_all();
    sys.refresh_all();
    let threads = sys.cpus().len();
    let cores = System::physical_core_count().unwrap_or(threads);
    let ram_total_gb = sys.total_memory() as f64 / 1024.0 / 1024.0 / 1024.0;

    let gpu_info = gpu::query_info();
    let os = ps_value("(Get-CimInstance Win32_OperatingSystem).Caption");
    let cpu = ps_value("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name");
    let ram_speed = ps_value("(Get-CimInstance Win32_PhysicalMemory | Select-Object -First 1).ConfiguredClockSpeed")
        .parse::<u32>()
        .unwrap_or(0);
    let storage = ps_value("(Get-PhysicalDisk | Sort-Object Size -Descending | Select-Object -First 1).FriendlyName");
    let bios = ps_value("(Get-CimInstance Win32_BIOS).SMBIOSBIOSVersion");

    SystemInfo {
        os,
        cpu,
        cpu_cores: cores,
        cpu_threads: threads,
        ram_total_gb,
        ram_speed_mhz: ram_speed,
        gpu: gpu_info.name.clone(),
        gpu_vram_mb: gpu_info.vram_mb,
        storage,
        bios,
        refresh_rate_hz: gpu_info.refresh,
        resolution: format!("{}x{}", gpu_info.width, gpu_info.height),
        hdr: false,
    }
}

pub fn battery_state() -> (bool, i32) {
    let raw = ps_value(
        "$b = Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue; if ($b) { \"$($b.BatteryStatus)|$([int]$b.EstimatedChargeRemaining)\" } else { '0|100' }",
    );
    let parts: Vec<&str> = raw.split('|').collect();
    let status = parts.first().and_then(|s| s.trim().parse::<i32>().ok()).unwrap_or(0);
    let percent = parts.get(1).and_then(|s| s.trim().parse::<i32>().ok()).unwrap_or(100);
    // BatteryStatus = 1 nghĩa là đang xả pin; các giá trị khác coi như có nguồn.
    (status != 1, percent)
}

pub fn is_admin() -> bool {
    let script = "$p = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent()); $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)";
    ps_value(script).to_lowercase().starts_with("true")
}

pub fn visible_app_count() -> i32 {
    let script = "(Get-Process | Where-Object { $_.MainWindowHandle -ne 0 }).Count";
    ps_value(script).parse::<i32>().unwrap_or(0)
}

pub fn windows_update_status() -> String {
    let date = ps_value("(Get-HotFix | Sort-Object InstalledOn -Descending | Select-Object -First 1).InstalledOn");
    if date.is_empty() {
        "Không xác định được bản cập nhật gần nhất".to_string()
    } else {
        format!("Bản cập nhật gần nhất: {date}")
    }
}

/// Điều kiện duy nhất để chạy benchmark là có nguồn điện. Quyền Administrator
/// chỉ được báo cáo, không được dùng để chặn người dùng thường.
fn preflight_ready(on_ac: bool) -> bool {
    on_ac
}

pub fn preflight(ctx: &SafetyContext) -> Result<serde_json::Value> {
    let (on_ac, battery_percent) = battery_state();
    let admin = is_admin();
    let apps = visible_app_count();
    let update = windows_update_status();
    let safe_mode = ctx.settings().safe_mode;

    let mut warnings = Vec::new();
    if !on_ac {
        warnings.push("Máy đang chạy bằng pin — hãy cắm sạc trước khi đo".to_string());
    }
    if apps > 8 {
        warnings.push(format!("Đang có {apps} cửa sổ ứng dụng; hãy tự đóng bớt trước khi đo"));
    }
    if safe_mode {
        warnings.push("Chế độ an toàn đang bật: nên chọn 'Chạy nhanh 5 phút'".to_string());
    }

    let ready = preflight_ready(on_ac);
    Ok(json!({
        "on_ac": on_ac,
        "battery_percent": battery_percent,
        "is_admin": admin,
        "running_user_apps": apps,
        "windows_update_status": update,
        "safe_mode": safe_mode,
        "ready": ready,
        "warnings": warnings,
    }))
}

/// Các trường thông tin cơ bản được cache ở frontend. Mỗi lần gọi
/// `get_info_field` backend chỉ đo ĐÚNG MỘT nhóm ở đây.
pub const BASIC_INFO_FIELDS: &[&str] = &[
    "os",
    "cpu",
    "ram",
    "gpu",
    "bios",
    "power",
    "admin",
    "apps",
    "windows_update",
    "safe_mode",
];

/// Đo một nhóm thông tin cơ bản. Không chạy benchmark, không đo nhiều nhóm
/// trong cùng một request — frontend gọi luân phiên 5 giây/lần.
pub fn info_field(ctx: &SafetyContext, key: &str) -> Result<serde_json::Value> {
    let value = match key {
        "os" => json!({ "os": ps_value("(Get-CimInstance Win32_OperatingSystem).Caption") }),
        "cpu" => {
            let threads = std::thread::available_parallelism()
                .map(|n| n.get())
                .unwrap_or_else(|_| System::physical_core_count().unwrap_or(1));
            let cores = System::physical_core_count().unwrap_or(threads);
            json!({
                "cpu": ps_value("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"),
                "cpu_cores": cores,
                "cpu_threads": threads,
            })
        }
        "ram" => {
            let mut sys = System::new();
            sys.refresh_memory();
            let total_gb = sys.total_memory() as f64 / 1024.0 / 1024.0 / 1024.0;
            let speed = ps_value(
                "(Get-CimInstance Win32_PhysicalMemory | Select-Object -First 1).ConfiguredClockSpeed",
            )
            .parse::<u32>()
            .unwrap_or(0);
            json!({ "ram_total_gb": total_gb, "ram_speed_mhz": speed })
        }
        "gpu" => {
            let info = gpu::query_info();
            json!({
                "gpu": info.name,
                "gpu_vram_mb": info.vram_mb,
                "refresh_rate_hz": info.refresh,
                "resolution": format!("{}x{}", info.width, info.height),
                "hdr": false,
            })
        }
        "bios" => json!({
            "bios": ps_value("(Get-CimInstance Win32_BIOS).SMBIOSBIOSVersion")
        }),
        "power" => {
            let (on_ac, battery_percent) = battery_state();
            json!({ "on_ac": on_ac, "battery_percent": battery_percent })
        }
        "admin" => json!({ "is_admin": is_admin() }),
        "apps" => json!({ "running_user_apps": visible_app_count() }),
        "windows_update" => json!({ "windows_update_status": windows_update_status() }),
        "safe_mode" => json!({ "safe_mode": ctx.settings().safe_mode }),
        _ => bail!("Trường thông tin cơ bản không hợp lệ: {key}"),
    };
    Ok(value)
}

/// Đo toàn bộ thông tin cơ bản một lần (khi mở app / khi vào tab).
pub fn collect_basic(ctx: &SafetyContext) -> Result<serde_json::Value> {
    let mut map = serde_json::to_value(collect())?
        .as_object()
        .cloned()
        .unwrap_or_default();
    if let Some(extra) = preflight(ctx)?.as_object() {
        for (key, value) in extra {
            map.insert(key.clone(), value.clone());
        }
    }
    Ok(serde_json::Value::Object(map))
}

#[cfg(test)]
mod basic_info_tests {
    use super::*;

    #[test]
    fn admin_khong_la_dieu_kien_chay() {
        // Dù chạy ở quyền người dùng, chỉ cần cắm sạc là preflight đạt.
        assert!(preflight_ready(true));
        assert!(!preflight_ready(false));
    }

    #[test]
    fn info_field_rejects_unknown_key() {
        let (tx, _rx) = tokio::sync::mpsc::unbounded_channel();
        let ctx = SafetyContext::new(
            std::env::temp_dir().join("YourBenchmarkTestInfoField"),
            tx,
        );
        assert!(info_field(&ctx, "benchmark").is_err());
        for key in BASIC_INFO_FIELDS {
            assert!(BASIC_INFO_FIELDS.contains(key));
        }
    }

    #[test]
    fn safe_mode_field_reads_live_settings() {
        let (tx, _rx) = tokio::sync::mpsc::unbounded_channel();
        let ctx = SafetyContext::new(
            std::env::temp_dir().join("YourBenchmarkTestInfoFieldSafe"),
            tx,
        );
        let mut settings = ctx.settings_snapshot();
        settings.safe_mode = true;
        ctx.apply_settings(settings);
        let value = info_field(&ctx, "safe_mode").unwrap();
        assert_eq!(value["safe_mode"], true);
    }
}

pub fn run(ctx: &SafetyContext, _full: bool) -> anyhow::Result<TestOutcome> {
    let started = std::time::Instant::now();
    ctx.check()?;
    let info = collect();
    ctx.check()?;

    let s_ram = super::score_high(info.ram_total_gb, 4.0, 64.0);
    let s_speed = super::score_high(info.ram_speed_mhz as f64, 2133.0, 6400.0);
    let s_cores = super::score_high(info.cpu_threads as f64, 4.0, 32.0);

    let metrics = vec![
        metric("OS", info.os.clone(), "", 0.0),
        metric("CPU model", info.cpu.clone(), "", s_cores),
        metric("CPU threads", format!("{}", info.cpu_threads), "", s_cores),
        metric("RAM capacity", format!("{:.1}", info.ram_total_gb), "GB", s_ram),
        metric("RAM speed", format!("{}", info.ram_speed_mhz), "MHz", s_speed),
        metric("GPU model", info.gpu.clone(), "", 0.0),
        metric("Storage model", info.storage.clone(), "", 0.0),
        metric("BIOS", info.bios.clone(), "", 0.0),
        metric("Refresh rate", format!("{}", info.refresh_rate_hz), "Hz", 0.0),
    ];

    Ok(TestOutcome {
        raw_score: average(&[s_ram, s_speed, s_cores]),
        metrics,
        seconds: started.elapsed().as_secs_f64(),
    })
}

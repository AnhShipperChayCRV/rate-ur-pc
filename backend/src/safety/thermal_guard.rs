//! Circuit breaker nhiệt độ: CPU >95°C hoặc GPU >90°C -> dừng, cooldown 60s.
//! Đọc nhiệt độ bằng WMI/nvidia-smi nếu có; nếu Windows không phơi bày cảm biến
//! thì trả None và không chặn giả tạo (tránh từ chối chạy vô lý).

use super::SafetyContext;
use anyhow::{anyhow, Result};

pub fn sample() -> (Option<f32>, Option<f32>) {
    let cpu = sample_cpu();
    let gpu = sample_gpu();
    (cpu, gpu)
}

fn sample_cpu() -> Option<f32> {
    let script = r#"
$raw = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue |
       Select-Object -First 1 -ExpandProperty CurrentTemperature
if ($raw) { [math]::Round(($raw / 10.0) - 273.15, 1) }
"#;
    let txt = crate::utils::powershell::run(script).ok()?;
    txt.parse::<f32>().ok()
}

fn sample_gpu() -> Option<f32> {
    let out = std::process::Command::new("nvidia-smi")
        .args([
            "--query-gpu=temperature.gpu",
            "--format=csv,noheader,nounits",
        ])
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    String::from_utf8_lossy(&out.stdout)
        .lines()
        .next()?
        .trim()
        .parse::<f32>()
        .ok()
}

pub fn assert_safe(ctx: &SafetyContext) -> Result<()> {
    let (cpu, gpu) = ctx
        .last_temps
        .lock()
        .map(|g| *g)
        .unwrap_or((None, None));
    // Chụp ngưỡng rồi thả lock trước khi có thể phát lệnh dừng.
    let (cpu_max, gpu_max) = {
        let settings = ctx.settings();
        (settings.cpu_temp_max, settings.gpu_temp_max)
    };

    if let Some(t) = cpu {
        if t > cpu_max {
            return Err(anyhow!(
                "Nhiệt độ CPU {t:.1}°C vượt ngưỡng {cpu_max:.0}°C -> dừng và cooldown"
            ));
        }
    }
    if let Some(t) = gpu {
        if t > gpu_max {
            return Err(anyhow!(
                "Nhiệt độ GPU {t:.1}°C vượt ngưỡng {gpu_max:.0}°C -> dừng và cooldown"
            ));
        }
    }
    Ok(())
}

/// Được monitor nhiệt gọi ngay khi trip: log + báo frontend.
pub fn cooldown(ctx: &SafetyContext) {
    const MESSAGE: &str = "Thermal guard: yêu cầu cooldown trước phiên đo tiếp theo";
    tracing::warn!("{MESSAGE}");
    let _ = ctx.events.send(crate::ipc::notification(
        "log",
        serde_json::json!({ "message": MESSAGE }),
    ));
}

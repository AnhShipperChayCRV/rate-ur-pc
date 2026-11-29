//! GPU worker: thu thập thông tin adapter + compute proxy bằng rayon.
//! LƯU Ý: Windows không phơi bày DirectX/Vulkan cho Rust std; phần mô phỏng
//! compute ở đây là proxy CPU, không thay 3DMark/Cinebench GPU. Điểm GPU vì
//! thế được tính thận trọng và ghi rõ giới hạn trong báo cáo.

use super::{average, metric, score_high};
use crate::safety::SafetyContext;
use crate::storage::TestOutcome;
use rayon::prelude::*;
use std::hint::black_box;
use std::time::Instant;

#[derive(Debug, Clone)]
pub struct GpuInfo {
    pub name: String,
    pub vram_mb: u64,
    pub driver: String,
    pub width: u32,
    pub height: u32,
    pub refresh: u32,
}

pub fn query_info() -> GpuInfo {
    let script = r#"
$g = Get-CimInstance Win32_VideoController | Select-Object -First 1
$ram = 0
if ($g.AdapterRAM) { $ram = [math]::Round($g.AdapterRAM / 1MB, 0) }
"{0}|{1}|{2}|{3}|{4}|{5}" -f $g.Name, $ram, $g.DriverVersion,
  $g.CurrentHorizontalResolution, $g.CurrentVerticalResolution, $g.CurrentRefreshRate
"#;
    let fallback = GpuInfo {
        name: "Không xác định".into(),
        vram_mb: 0,
        driver: "".into(),
        width: 0,
        height: 0,
        refresh: 0,
    };
    let text = match crate::utils::powershell::run(script) {
        Ok(t) => t,
        Err(_) => return fallback,
    };
    let parts: Vec<&str> = text.split('|').collect();
    if parts.len() < 6 {
        return fallback;
    }
    GpuInfo {
        name: parts[0].trim().to_string(),
        vram_mb: parts[1].trim().parse().unwrap_or(0),
        driver: parts[2].trim().to_string(),
        width: parts[3].trim().parse().unwrap_or(0),
        height: parts[4].trim().parse().unwrap_or(0),
        refresh: parts[5].trim().parse().unwrap_or(0),
    }
}

fn shade(x: u32, y: u32, frame: u64) -> f64 {
    let fx = x as f64 / 255.0;
    let fy = y as f64 / 255.0;
    let v = (fx * fx + fy * fy + frame as f64 * 0.001).sin();
    v * 0.5 + 0.5
}

fn compute_proxy(width: u32, height: u32, frames: u32, ctx: &SafetyContext) -> f64 {
    let t = Instant::now();
    for frame in 0..frames {
        if ctx.should_stop() {
            break;
        }
        let rows: Vec<u32> = (0..height).collect();
        let acc: f64 = rows
            .par_iter()
            .map(|&y| {
                let mut row = 0.0f64;
                for x in 0..width {
                    row += black_box(shade(x, y, frame as u64));
                }
                row
            })
            .sum();
        black_box(acc);
    }
    let pixels = width as f64 * height as f64 * frames as f64;
    pixels / t.elapsed().as_secs_f64() / 1e6
}

pub fn run(ctx: &SafetyContext, full: bool) -> anyhow::Result<TestOutcome> {
    let started = Instant::now();
    ctx.check()?;
    let info = query_info();
    ctx.check()?;

    let (w, h, frames) = if full {
        (1280, 720, 3)
    } else {
        (640, 360, 2)
    };
    let mpix = compute_proxy(w, h, frames, ctx);
    ctx.check()?;

    let s_proxy = score_high(mpix, 20.0, 900.0);
    let s_vram = score_high(info.vram_mb as f64, 512.0, 12_000.0);
    let s_refresh = score_high(info.refresh as f64, 60.0, 165.0);

    let metrics = vec![
        metric("GPU", info.name.clone(), "", s_vram),
        metric("VRAM", format!("{}", info.vram_mb), "MB", s_vram),
        metric("Driver", info.driver.clone(), "", 0.0),
        metric("Compute proxy", format!("{mpix:.1}"), "M px/s", s_proxy),
        metric("Refresh rate", format!("{}", info.refresh), "Hz", s_refresh),
        metric("Resolution", format!("{}x{}", info.width, info.height), "", s_refresh),
    ];

    Ok(TestOutcome {
        raw_score: average(&[s_proxy, s_vram, s_refresh]),
        metrics,
        seconds: started.elapsed().as_secs_f64(),
    })
}

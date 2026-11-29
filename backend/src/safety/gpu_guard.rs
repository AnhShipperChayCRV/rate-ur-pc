//! GPU guard: kiểm tra nhiệt độ GPU và dấu hiệu driver crash.
//! Không can thiệp vào tiến trình của người dùng.

use super::SafetyContext;
use anyhow::Result;

pub fn assert_safe(ctx: &SafetyContext) -> Result<()> {
    // Nhiệt độ GPU đã được thermal_guard kiểm tra; ở đây chỉ bổ sung ngưỡng
    // driver crash do worker báo cáo qua cờ dừng.
    if ctx.should_stop() {
        return Err(anyhow::anyhow!("GPU guard: đã dừng do lỗi driver hoặc lệnh người dùng"));
    }
    Ok(())
}

pub fn gpu_temperature(ctx: &SafetyContext) -> Option<f32> {
    ctx.last_temps.lock().ok().and_then(|g| g.1)
}

//! RAM guard: nếu bộ nhớ đã dùng vượt ngưỡng cài đặt thì từ chối/dừng memory test.

use super::SafetyContext;
use anyhow::{anyhow, Result};
use sysinfo::System;

pub fn usage_ratio() -> f64 {
    // Chỉ refresh memory: check() được gọi mỗi chunk trong storage worker.
    let mut sys = System::new();
    sys.refresh_memory();
    let total = sys.total_memory();
    if total == 0 {
        return 0.0;
    }
    sys.used_memory() as f64 / total as f64
}

pub fn assert_safe(ctx: &SafetyContext) -> Result<()> {
    let limit = ctx.settings().ram_used_max as f64;
    let ratio = usage_ratio();
    if ratio > limit {
        return Err(anyhow!(
            "RAM đang dùng {:.1}% > ngưỡng {:.0}% -> dừng test bộ nhớ",
            ratio * 100.0,
            limit * 100.0
        ));
    }
    Ok(())
}

/// Số byte vẫn nằm dưới ngưỡng RAM guard (đã tính cả buffer đã cấp phát).
pub fn budget_bytes(ctx: &SafetyContext) -> usize {
    let mut sys = System::new();
    sys.refresh_memory();
    let total = sys.total_memory() as usize;
    let used = sys.used_memory() as usize;
    let limit = ctx.settings().ram_used_max as f64;
    let budget = (total as f64 * limit) as usize;
    budget.saturating_sub(used)
}

/// Số byte có thể cấp phát an toàn cho capacity pressure test.
pub fn safe_alloc_bytes(ctx: &SafetyContext, requested: usize) -> usize {
    requested.min(budget_bytes(ctx))
}

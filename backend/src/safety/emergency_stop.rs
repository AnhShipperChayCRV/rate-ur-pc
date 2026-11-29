//! Nút dừng khẩn cấp. Frontend gọi RPC `stop`; hotkey Ctrl+Shift+Esc
//! (và Ctrl+Shift+X dự phòng) được đăng ký ở UI.

use super::SafetyContext;

pub fn stop(ctx: &SafetyContext, reason: &str) {
    ctx.emergency_stop(reason);
}

pub fn is_stopped(ctx: &SafetyContext) -> bool {
    ctx.should_stop()
}

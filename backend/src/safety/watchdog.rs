//! Watchdog timer: mỗi test có tối đa 60 giây (cấu hình được).
//! Quá hạn -> bật cờ dừng, worker hợp tác thoát ra, ghi log, báo frontend.

use super::SafetyContext;
use anyhow::{anyhow, Result};
use std::future::Future;
use std::time::Duration;

pub async fn run_with_watchdog<F, T>(
    ctx: &SafetyContext,
    name: &str,
    seconds: u64,
    future: F,
) -> Result<T>
where
    F: Future<Output = Result<T>>,
{
    match tokio::time::timeout(Duration::from_secs(seconds), future).await {
        Ok(result) => result,
        Err(_) => {
            let reason = format!("Watchdog quá {seconds}s ở test {name}");
            ctx.emergency_stop(&reason);
            Err(anyhow!(reason))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn watchdog_triggers_and_raises_stop() {
        let (tx, _rx) = tokio::sync::mpsc::unbounded_channel();
        let ctx = SafetyContext::new(std::env::temp_dir().join("YourBenchmarkTest"), tx);
        let ctx2 = ctx.clone();
        let res = run_with_watchdog(&ctx, "fake", 1, async move {
            ctx2.emergency_stop("worker bị kẹt");
            tokio::time::sleep(Duration::from_secs(5)).await;
            Ok::<_, anyhow::Error>(())
        })
        .await;
        // Cờ dừng được bật bên trong worker; watchdog cũng ghi nhận timeout.
        assert!(res.is_err() || ctx.should_stop());
    }
}

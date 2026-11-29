//! Điểm vào backend Rust của YourBenchmark.
//! Backend chịu trách nhiệm toàn bộ phần nặng: đo đạc, tính điểm, an toàn, log.
//! Frontend Python chỉ giao tiếp qua JSON-RPC 2.0 trên stdin/stdout.

mod ipc;
mod methodology;
mod orchestrator;
mod safety;
mod scoring;
mod storage;
mod utils;
mod workers;

/// Smoke test an toàn: CPU ngắn, RAM ngắn, disk ngắn (không stress, không cần admin).
#[cfg(test)]
mod smoke_tests {
    use crate::safety::SafetyContext;
    use crate::workers::{cpu, memory, storage};
    use std::path::PathBuf;

    fn context() -> SafetyContext {
        let (tx, _rx) = tokio::sync::mpsc::unbounded_channel();
        SafetyContext::new(
            std::env::temp_dir().join("YourBenchmarkSmokeTest"),
            tx,
        )
    }

    #[tokio::test]
    async fn cpu_short_is_safe() {
        let ctx = context();
        let out = cpu::run(&ctx, false).expect("CPU worker thất bại");
        assert!(!out.metrics.is_empty());
        assert!(out.raw_score >= 0.0 && out.raw_score <= crate::storage::SCORE_MAX);
    }

    #[tokio::test]
    async fn memory_short_is_safe() {
        let ctx = context();
        let out = memory::run(&ctx, false).expect("RAM worker thất bại");
        assert!(out.metrics.iter().any(|m| m.name == "Latency"));
    }

    #[tokio::test]
    async fn storage_short_cleans_temp_file() {
        let ctx = context();
        let out = storage::run(&ctx, false).expect("Storage worker thất bại");
        assert!(out.metrics.iter().any(|m| m.name == "4K Random IOPS"));
        assert!(!PathBuf::from(&ctx.temp_dir).join("storage_probe.bin").exists());
    }
}

use anyhow::Result;
use std::fs::{self, File};
use std::path::PathBuf;

fn temp_root() -> PathBuf {
    std::env::temp_dir().join("YourBenchmark")
}

fn init_logging(root: &PathBuf) -> Result<()> {
    fs::create_dir_all(root)?;
    let log = File::options()
        .create(true)
        .append(true)
        .open(root.join("backend.log"))?;
    tracing_subscriber::fmt()
        .with_writer(log)
        .with_ansi(false)
        .with_target(false)
        .with_thread_ids(false)
        .init();
    Ok(())
}

#[tokio::main]
async fn main() -> Result<()> {
    let root = temp_root();
    init_logging(&root)?;
    tracing::info!("=== YourBenchmark backend khởi động ===");

    // Chỉ hỗ trợ stdio; không mở HTTP.
    let mode = std::env::args()
        .nth(2)
        .or_else(|| std::env::args().nth(1))
        .unwrap_or_else(|| "stdio".to_string());
    if mode != "stdio" {
        anyhow::bail!("Chế độ IPC không được hỗ trợ: {mode} (chỉ hỗ trợ 'stdio')");
    }

    let orchestrator = orchestrator::Orchestrator::new(root)?;
    ipc::server::serve(orchestrator).await?;
    tracing::info!("=== YourBenchmark backend kết thúc ===");
    Ok(())
}

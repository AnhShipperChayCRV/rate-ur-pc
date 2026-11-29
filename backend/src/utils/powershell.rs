//! Gọi PowerShell để lấy thông tin hệ thống mà Rust std không truy cập trực tiếp.
//! Chỉ chạy lệnh đọc; có timeout cứng để không treo backend.

use anyhow::{anyhow, Result};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const COMMAND_TIMEOUT: Duration = Duration::from_secs(15);
const POLL_INTERVAL: Duration = Duration::from_millis(20);

pub fn run(script: &str) -> Result<String> {
    let mut child = Command::new("powershell.exe")
        .arg("-NoProfile")
        .arg("-NonInteractive")
        .arg("-ExecutionPolicy")
        .arg("Bypass")
        .arg("-Command")
        .arg(script)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()?;

    let started = Instant::now();
    loop {
        match child.try_wait()? {
            Some(_) => {
                let output = child.wait_with_output()?;
                if !output.status.success() {
                    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
                    return Err(anyhow!("PowerShell lỗi: {}", stderr));
                }
                return Ok(String::from_utf8_lossy(&output.stdout).trim().to_string());
            }
            None if started.elapsed() >= COMMAND_TIMEOUT => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(anyhow!(
                    "PowerShell vượt quá {}s, đã kill",
                    COMMAND_TIMEOUT.as_secs()
                ));
            }
            None => std::thread::sleep(POLL_INTERVAL),
        }
    }
}

/// Trả về từng dòng, bỏ dòng trống.
pub fn run_lines(script: &str) -> Result<Vec<String>> {
    Ok(run(script)?
        .lines()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(String::from)
        .collect())
}

pub mod powershell;

use std::path::PathBuf;

/// Thư mục tạm duy nhất được phép ghi: %TEMP%\YourBenchmark
pub fn temp_root() -> PathBuf {
    std::env::temp_dir().join("YourBenchmark")
}

/// Máy phát số ngẫu nhiên tuyến tính (LCG) – không cần crate rand.
#[derive(Clone, Debug)]
pub struct Lcg {
    state: u64,
}

impl Lcg {
    pub fn new(seed: u64) -> Self {
        Self { state: seed ^ 0x9E37_79B9_7F4A_7C15 }
    }

    pub fn next_u64(&mut self) -> u64 {
        self.state = self
            .state
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        self.state
    }

    pub fn next_usize(&mut self, max_exclusive: usize) -> usize {
        if max_exclusive == 0 {
            return 0;
        }
        (self.next_u64() % max_exclusive as u64) as usize
    }
}

/// Chuyển giây sang chuỗi dễ đọc.
pub fn fmt_seconds(secs: f64) -> String {
    format!("{:.2}", secs)
}

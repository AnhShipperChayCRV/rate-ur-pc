pub mod baseline;

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Thang điểm dùng cho mọi chỉ số và điểm tổng: 0–10.
pub const SCORE_MAX: f64 = 10.0;

/// Một chỉ số thô trong bảng kết quả.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Metric {
    pub name: String,
    pub value: String,
    pub unit: String,
    pub score: f64,
}

/// Thống kê của các mẫu đo lặp lại cho một bài test.
/// `cv_percent` là hệ số biến đổi (độ lệch chuẩn / giá trị trung bình).
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SampleStats {
    pub count: usize,
    pub mean: f64,
    pub median: f64,
    pub stddev: f64,
    pub cv_percent: f64,
    pub min: f64,
    pub max: f64,
}

/// Kết quả của một nhóm test (CPU, RAM, ...).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TestOutcome {
    pub metrics: Vec<Metric>,
    pub raw_score: f64,
    pub seconds: f64,
}

/// Một phiên đo hoàn chỉnh được lưu trong baseline local.
///
/// Các trường mới đều có `#[serde(default)]` để vẫn đọc được file baseline
/// được ghi bởi phiên bản cũ. Frontend chỉ đọc các trường cũ, nên việc bổ
/// sung thêm thông tin không làm thay đổi giao diện.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RunRecord {
    pub run_id: String,
    pub timestamp: String,
    pub mode: String,
    pub scores: BTreeMap<String, f64>,
    pub metrics: BTreeMap<String, Vec<Metric>>,
    pub timings: BTreeMap<String, f64>,
    pub warnings: Vec<String>,
    #[serde(default)]
    pub system_info: Option<serde_json::Value>,
    #[serde(default)]
    pub statistics: BTreeMap<String, SampleStats>,
    #[serde(default)]
    pub samples: BTreeMap<String, Vec<f64>>,
}

impl RunRecord {
    pub fn to_value(&self) -> serde_json::Value {
        serde_json::to_value(self).unwrap_or(serde_json::Value::Null)
    }
}

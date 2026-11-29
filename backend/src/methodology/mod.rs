//! Phương pháp luận đo lường theo hướng Phoronix Test Suite:
//! định nghĩa bài test tách riêng khỏi worker, mỗi lần chạy trả về một mẫu,
//! bỏ mẫu khởi động, lặp lại và kiểm tra độ lệch chuẩn trước khi chấm điểm.
//!
//! Worker chỉ làm công việc đo và trả số liệu thô; mọi ngưỡng chuẩn hóa nằm
//! hoàn toàn ở bảng `TEST_DEFINITIONS` trong file này.

pub mod runner;

use crate::storage::{Metric, SampleStats, TestOutcome, SCORE_MAX};
use anyhow::{anyhow, Result};

/// Chiều của chỉ số: càng cao càng tốt hoặc càng thấp càng tốt.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Direction {
    HigherIsBetter,
    LowerIsBetter,
}

/// Phép biến đổi trước khi đưa vào thang điểm.
#[derive(Debug, Clone, Copy)]
pub enum Transform {
    None,
    /// Điểm tỉ lệ nghịch: `k / giá trị` (dùng cho độ trễ).
    Inverse(f64),
    /// Giá trị bổ trợ = `100 - phần trăm` (dùng cho throttle, nhiệt độ),
    /// sau đó mới chuẩn hóa về thang 0-10.
    Complement100,
}

/// Một chỉ số trong định nghĩa bài test.
#[derive(Debug, Clone, Copy)]
pub struct MetricRule {
    pub name: &'static str,
    pub direction: Direction,
    /// Giá trị tệ nhất (với HIB) hoặc tốt nhất (với LIB).
    pub good: f64,
    /// Giá trị tốt nhất (với HIB) hoặc tệ nhất (với LIB).
    pub bad: f64,
    pub weight: f64,
    pub transform: Transform,
}

impl MetricRule {
    const fn high(name: &'static str, low: f64, high: f64, weight: f64) -> Self {
        Self {
            name,
            direction: Direction::HigherIsBetter,
            good: low,
            bad: high,
            weight,
            transform: Transform::None,
        }
    }

    const fn low(name: &'static str, good: f64, bad: f64, weight: f64) -> Self {
        Self {
            name,
            direction: Direction::LowerIsBetter,
            good,
            bad,
            weight,
            transform: Transform::None,
        }
    }

    const fn inverse_high(name: &'static str, k: f64, low: f64, high: f64, weight: f64) -> Self {
        Self {
            name,
            direction: Direction::HigherIsBetter,
            good: low,
            bad: high,
            weight,
            transform: Transform::Inverse(k),
        }
    }

    const fn complement_high(name: &'static str, low: f64, high: f64, weight: f64) -> Self {
        Self {
            name,
            direction: Direction::HigherIsBetter,
            good: low,
            bad: high,
            weight,
            transform: Transform::Complement100,
        }
    }
}

/// Định nghĩa đầy đủ của một bài test: số lần lặp, ngưỡng tin cậy và thang điểm.
#[derive(Debug, Clone, Copy)]
pub struct TestDefinition {
    pub name: &'static str,
    /// Key điểm chuẩn dùng trong `scoring`.
    pub component: &'static str,
    pub warmup_runs: u32,
    pub quick_runs: u32,
    pub full_runs: u32,
    pub quick_max_runs: u32,
    pub full_max_runs: u32,
    /// Ngưỡng hệ số biến đổi (%), vượt thì tự tăng số lần chạy.
    pub stdev_threshold_pct: f64,
    pub metrics: &'static [MetricRule],
}

/// Bảng định nghĩa thay thế các ngưỡng từng nằm rải trong worker.
pub const TEST_DEFINITIONS: &[TestDefinition] = &[
    TestDefinition {
        name: "CPU",
        component: "CPU",
        warmup_runs: 1,
        quick_runs: 3,
        full_runs: 6,
        quick_max_runs: 8,
        full_max_runs: 12,
        stdev_threshold_pct: 3.5,
        metrics: &[
            MetricRule::high("Single-core", 40.0, 400.0, 1.0),
            MetricRule::high("Multi-core", 80.0, 1_200.0, 1.0),
            MetricRule::high("Integer/SIMD", 60.0, 600.0, 1.0),
            MetricRule::high("Compression", 100.0, 1_500.0, 1.0),
            MetricRule::high("Encryption", 200.0, 4_000.0, 1.0),
            MetricRule::high("Scheduling", 1.0, 20.0, 1.0),
        ],
    },
    TestDefinition {
        name: "RAM",
        component: "RAM",
        warmup_runs: 1,
        quick_runs: 3,
        full_runs: 6,
        quick_max_runs: 8,
        full_max_runs: 12,
        stdev_threshold_pct: 5.0,
        metrics: &[
            MetricRule::high("Write bandwidth", 2_000.0, 30_000.0, 1.0),
            MetricRule::high("Read bandwidth", 2_000.0, 35_000.0, 1.0),
            MetricRule::high("Copy bandwidth", 1_500.0, 25_000.0, 1.0),
            MetricRule::low("Latency", 45.0, 220.0, 1.0),
            MetricRule::high("Safe capacity", 32.0, 512.0, 1.0),
        ],
    },
    TestDefinition {
        name: "GPU",
        component: "GPU",
        warmup_runs: 1,
        quick_runs: 3,
        full_runs: 6,
        quick_max_runs: 8,
        full_max_runs: 12,
        stdev_threshold_pct: 4.0,
        // GPU là proxy CPU trên Windows: Computed proxy + VRAM + refresh.
        metrics: &[
            MetricRule::high("Compute proxy", 20.0, 900.0, 1.0),
            MetricRule::high("VRAM", 512.0, 12_000.0, 1.0),
            MetricRule::high("Refresh rate", 60.0, 165.0, 1.0),
        ],
    },
    TestDefinition {
        name: "Storage",
        component: "Storage",
        warmup_runs: 1,
        quick_runs: 3,
        full_runs: 6,
        quick_max_runs: 8,
        full_max_runs: 12,
        stdev_threshold_pct: 6.0,
        metrics: &[
            MetricRule::high("Sequential write", 80.0, 3_500.0, 1.0),
            MetricRule::high("Sequential read", 80.0, 7_000.0, 1.0),
            MetricRule::high("4K Random IOPS", 1_000.0, 250_000.0, 1.0),
            MetricRule::inverse_high("4K latency", 100_000.0, 20.0, 1_000.0, 1.0),
        ],
    },
    TestDefinition {
        name: "Thermal",
        component: "Sustained",
        warmup_runs: 1,
        quick_runs: 3,
        full_runs: 6,
        quick_max_runs: 6,
        full_max_runs: 10,
        stdev_threshold_pct: 5.0,
        metrics: &[
            MetricRule::high("Sustained ops", 20.0, 800.0, 1.0),
            MetricRule::complement_high("Throttle", 70.0, 100.0, 1.0),
            MetricRule::complement_high("CPU temperature", 20.0, 70.0, 1.0),
        ],
    },
    TestDefinition {
        name: "System",
        component: "System",
        warmup_runs: 0,
        quick_runs: 2,
        full_runs: 4,
        quick_max_runs: 4,
        full_max_runs: 6,
        stdev_threshold_pct: 2.0,
        metrics: &[
            MetricRule::high("RAM capacity", 4.0, 64.0, 1.0),
            MetricRule::high("RAM speed", 2_133.0, 6_400.0, 1.0),
            MetricRule::high("CPU threads", 4.0, 32.0, 1.0),
        ],
    },
];

/// Lấy định nghĩa theo tên worker. Tên lạ bị từ chối ngay trước khi chạy.
pub fn definition(name: &str) -> Result<&'static TestDefinition> {
    TEST_DEFINITIONS
        .iter()
        .find(|d| d.name == name)
        .ok_or_else(|| anyhow!("Test không tồn tại: {name}"))
}

/// Parse số từ chuỗi metric; trả None với giá trị kiểu "N/A", "1280x720".
fn parse_number(text: &str) -> Option<f64> {
    let cleaned: String = text
        .chars()
        .take_while(|c| c.is_ascii_digit() || *c == '.' || *c == '-' || *c == ',')
        .collect();
    cleaned.replace(',', ".").parse::<f64>().ok()
}

/// Chuẩn hóa một giá trị thô về thang 0-10 theo định nghĩa của chỉ số.
pub fn normalize_metric(rule: &MetricRule, raw: f64) -> f64 {
    if !raw.is_finite() || rule.bad <= rule.good || rule.weight <= 0.0 {
        return 0.0;
    }
    let value = match rule.transform {
        Transform::None => raw,
        Transform::Inverse(k) => {
            if raw <= 0.0 {
                0.0
            } else {
                k / raw
            }
        }
        Transform::Complement100 => 100.0 - raw,
    };
    if !value.is_finite() {
        return 0.0;
    }
    match rule.direction {
        Direction::HigherIsBetter => ((value - rule.good) / (rule.bad - rule.good) * SCORE_MAX).clamp(0.0, SCORE_MAX),
        Direction::LowerIsBetter => ((rule.bad - value) / (rule.bad - rule.good) * SCORE_MAX).clamp(0.0, SCORE_MAX),
    }
}

fn metric_number<'a>(metrics: &'a [Metric], name: &str) -> Option<f64> {
    metrics
        .iter()
        .find(|m| m.name == name)
        .and_then(|m| parse_number(&m.value))
}

/// Giá trị của một mẫu: trung bình có trọng số các chỉ số trong định nghĩa.
/// Nếu worker không trả chỉ số nào dùng được, rơi về `raw_score` để tương thích.
pub fn sample_value(def: &TestDefinition, outcome: &TestOutcome) -> f64 {
    let mut total = 0.0;
    let mut weight = 0.0;
    for rule in def.metrics {
        if let Some(raw) = metric_number(&outcome.metrics, rule.name) {
            let normalized = normalize_metric(rule, raw);
            if normalized.is_finite() {
                total += normalized * rule.weight;
                weight += rule.weight;
            }
        }
    }
    if weight > 0.0 {
        (total / weight).clamp(0.0, SCORE_MAX)
    } else {
        outcome.raw_score.clamp(0.0, SCORE_MAX)
    }
}

/// Thống kê mẫu: trung bình, trung vị, độ lệch chuẩn và hệ số biến đổi.
pub fn summarize(samples: &[f64]) -> Option<SampleStats> {
    if samples.is_empty() {
        return None;
    }
    let count = samples.len();
    let mean = samples.iter().sum::<f64>() / count as f64;
    let mut sorted = samples.to_vec();
    sorted.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let median = if count % 2 == 1 {
        sorted[count / 2]
    } else {
        (sorted[count / 2 - 1] + sorted[count / 2]) / 2.0
    };
    let variance = samples.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / count as f64;
    let stddev = variance.sqrt();
    let cv_percent = if mean.abs() > 1e-9 {
        stddev / mean.abs() * 100.0
    } else if stddev > 0.0 {
        100.0
    } else {
        0.0
    };
    Some(SampleStats {
        count,
        mean,
        median,
        stddev,
        cv_percent,
        min: sorted[0],
        max: sorted[count - 1],
    })
}

/// Số mẫu dự kiến ban đầu (chưa kể mẫu khởi động).
pub fn planned_runs(def: &TestDefinition, full: bool) -> u32 {
    if full {
        def.full_runs
    } else {
        def.quick_runs
    }
}

/// Trần số mẫu khi độ lệch vẫn vượt ngưỡng.
pub fn max_runs(def: &TestDefinition, full: bool) -> u32 {
    if full {
        def.full_max_runs
    } else {
        def.quick_max_runs
    }
}

/// Có cần thêm một mẫu không (giống `DynamicRunCount` của PTS).
pub fn should_extend(stats: &SampleStats, def: &TestDefinition, current: u32, full: bool) -> bool {
    current < max_runs(def, full) && stats.cv_percent > def.stdev_threshold_pct
}

/// Tổng số "đơn vị" tiến độ của một bài gồm cả mẫu khởi động.
pub fn planned_units(def: &TestDefinition, full: bool) -> u32 {
    def.warmup_runs + planned_runs(def, full)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn outcome(name: &str, value: &str) -> TestOutcome {
        TestOutcome {
            metrics: vec![Metric {
                name: name.to_string(),
                value: value.to_string(),
                unit: "".to_string(),
                score: 0.0,
            }],
            raw_score: 0.0,
            seconds: 0.1,
        }
    }

    #[test]
    fn co_dinh_nghia_cho_sau_bai() {
        assert_eq!(TEST_DEFINITIONS.len(), 6);
        for name in ["CPU", "RAM", "GPU", "Storage", "Thermal", "System"] {
            let def = definition(name).unwrap();
            assert_eq!(def.name, name);
            assert!(!def.metrics.is_empty());
            assert!(super::max_runs(def, false) >= def.quick_runs);
        }
        assert!(definition("Network").is_err());
    }

    #[test]
    fn chuan_hoa_hai_chieu() {
        let hib = MetricRule::high("x", 0.0, 100.0, 1.0);
        assert_eq!(normalize_metric(&hib, 0.0), 0.0);
        assert_eq!(normalize_metric(&hib, 100.0), 10.0);
        assert_eq!(normalize_metric(&hib, 200.0), 10.0);

        let lib = MetricRule::low("x", 45.0, 220.0, 1.0);
        assert_eq!(normalize_metric(&lib, 45.0), 10.0);
        assert_eq!(normalize_metric(&lib, 220.0), 0.0);
        assert_eq!(normalize_metric(&lib, 1_000.0), 0.0);
    }

    #[test]
    fn bien_doi_nghich_va_complement() {
        let inv = MetricRule::inverse_high("lat", 100_000.0, 20.0, 1_000.0, 1.0);
        // 100000/1000 = 100 nằm giữa 20 và 1000 -> ~0.82 điểm / 10.
        assert!((normalize_metric(&inv, 1_000.0) - 0.8163265306122449).abs() < 1e-9);
        assert_eq!(normalize_metric(&inv, 10_000.0), 0.0);

        let comp = MetricRule::complement_high("throttle", 70.0, 100.0, 1.0);
        assert_eq!(normalize_metric(&comp, 0.0), 10.0);
        assert_eq!(normalize_metric(&comp, 40.0), 0.0);
    }

    #[test]
    fn thong_ke_mau_dung() {
        let stats = summarize(&[10.0, 20.0, 30.0]).unwrap();
        assert_eq!(stats.count, 3);
        assert_eq!(stats.mean, 20.0);
        assert_eq!(stats.median, 20.0);
        assert!(stats.stddev > 0.0);
        assert!(stats.cv_percent > 0.0);
        assert!(summarize(&[]).is_none());
    }

    #[test]
    fn tu_tang_so_mau_khi_cv_vuot_nguong() {
        let def = definition("CPU").unwrap();
        let stable = SampleStats {
            count: 3,
            cv_percent: 1.0,
            ..Default::default()
        };
        let noisy = SampleStats {
            count: 3,
            cv_percent: 20.0,
            ..Default::default()
        };
        assert!(!should_extend(&stable, def, 3, false));
        assert!(should_extend(&noisy, def, 3, false));
        assert!(!should_extend(&noisy, def, def.quick_max_runs, false));
    }

    #[test]
    fn mau_doc_tu_dinh_nghia_khong_dung_raw_score() {
        let def = definition("CPU").unwrap();
        let out = outcome("Single-core", "400.0");
        assert_eq!(sample_value(def, &out), 10.0);
        let numeric_only = outcome("KhongCoTrongDinhNghia", "999");
        assert_eq!(sample_value(def, &numeric_only), 0.0);
    }
}

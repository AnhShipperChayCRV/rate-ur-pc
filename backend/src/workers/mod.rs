pub mod cpu;
pub mod gpu;
pub mod memory;
pub mod storage;
pub mod system;
pub mod thermal;

use crate::storage::{Metric, SCORE_MAX};

pub fn metric(name: &str, value: String, unit: &str, score: f64) -> Metric {
    Metric {
        name: name.to_string(),
        value,
        unit: unit.to_string(),
        score: score.clamp(0.0, SCORE_MAX),
    }
}

/// Ánh xạ tuyến tính giá trị thô sang điểm 0-10 (càng cao càng tốt).
pub fn score_high(value: f64, low: f64, high: f64) -> f64 {
    if high <= low {
        return 0.0;
    }
    ((value - low) / (high - low) * SCORE_MAX).clamp(0.0, SCORE_MAX)
}

/// Ánh xạ tuyến tính giá trị thô sang điểm 0-10 (càng thấp càng tốt).
pub fn score_low(value: f64, good: f64, bad: f64) -> f64 {
    if bad <= good {
        return 0.0;
    }
    ((bad - value) / (bad - good) * SCORE_MAX).clamp(0.0, SCORE_MAX)
}

pub fn average(scores: &[f64]) -> f64 {
    if scores.is_empty() {
        0.0
    } else {
        scores.iter().sum::<f64>() / scores.len() as f64
    }
}

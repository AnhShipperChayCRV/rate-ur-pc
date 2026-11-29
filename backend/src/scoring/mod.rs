//! Hệ thống chấm điểm "gắt": thang 0-10, percentile so với baseline local.
//! Không cộng điểm goodwill; có phạt throttling, RAM latency cao, IOPS thấp.

use crate::storage::{baseline::BaselineStore, Metric, SCORE_MAX};
use serde_json::Value;
use std::collections::BTreeMap;

pub const WEIGHTS: [(&str, f64); 6] = [
    ("CPU", 0.30),
    ("GPU", 0.25),
    ("RAM", 0.15),
    ("Storage", 0.15),
    ("Sustained", 0.10),
    ("System", 0.05),
];

/// Xếp hạng percentile của giá trị trong phân bố baseline (0-10).
pub fn percentile_score(value: f64, distribution: &[f64]) -> f64 {
    if distribution.is_empty() {
        return value.clamp(0.0, SCORE_MAX);
    }
    let mut sorted = distribution.to_vec();
    sorted.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let count = sorted.iter().filter(|v| **v <= value).count();
    (SCORE_MAX * count as f64 / sorted.len() as f64).clamp(0.0, SCORE_MAX)
}

fn parse_number(text: &str) -> Option<f64> {
    text.chars()
        .take_while(|c| c.is_ascii_digit() || *c == '.' || *c == '-' || *c == ',')
        .collect::<String>()
        .replace(',', ".")
        .parse::<f64>()
        .ok()
}

fn metric_number(metrics: &BTreeMap<String, Vec<Metric>>, group: &str, name: &str) -> Option<f64> {
    metrics
        .get(group)?
        .iter()
        .find(|m| m.name == name)
        .and_then(|m| parse_number(&m.value))
}

/// Ánh xạ tên worker sang key điểm chuẩn. Metrics vẫn giữ tên worker gốc.
pub fn normalize_component(worker: &str) -> Option<&'static str> {
    match worker {
        "CPU" => Some("CPU"),
        "GPU" => Some("GPU"),
        "RAM" => Some("RAM"),
        "Storage" => Some("Storage"),
        "Thermal" => Some("Sustained"),
        "System" => Some("System"),
        _ => None,
    }
}

/// Gộp điểm worker thành các key chuẩn; mỗi worker ánh xạ đúng một key.
pub fn map_raw_scores(raw: &BTreeMap<String, f64>) -> BTreeMap<String, f64> {
    let mut groups: BTreeMap<&'static str, Vec<f64>> = BTreeMap::new();
    for (worker, score) in raw {
        if let Some(key) = normalize_component(worker) {
            groups.entry(key).or_default().push(*score);
        }
    }
    groups
        .into_iter()
        .map(|(key, values)| {
            let score = values.iter().sum::<f64>() / values.len().max(1) as f64;
            (key.to_string(), score)
        })
        .collect()
}

/// Cảnh báo thành phần có trọng số nhưng người dùng không chọn test tương ứng.
pub fn missing_component_warnings(raw: &BTreeMap<String, f64>) -> Vec<String> {
    WEIGHTS
        .iter()
        .filter(|(name, _)| !raw.contains_key(*name))
        .map(|(name, weight)| {
            format!(
                "Thiếu kết quả {name} (trọng số {:.0}%): điểm tổng tính 0 cho phần này",
                weight * 100.0
            )
        })
        .collect()
}

/// Áp dụng các khoản phạt bắt buộc vào điểm thô trước khi lấy percentile.
pub fn apply_penalties(
    raw: &mut BTreeMap<String, f64>,
    metrics: &BTreeMap<String, Vec<Metric>>,
) -> Vec<String> {
    let mut warnings = Vec::new();

    if let Some(throttle) = metric_number(metrics, "Thermal", "Throttle") {
        if throttle > 0.0 {
            let cut = (throttle * 0.05).min(3.0);
            if let Some(s) = raw.get_mut("Sustained") {
                *s = (*s - cut).max(0.0);
            }
            warnings.push(format!("Throttling {throttle:.1}% -> trừ {cut:.1} điểm Sustained"));
        }
    }

    if let Some(latency) = metric_number(metrics, "RAM", "Latency") {
        if latency > 120.0 {
            let cut = ((latency - 120.0) / 100.0).min(1.5);
            if let Some(s) = raw.get_mut("RAM") {
                *s = (*s - cut).max(0.0);
            }
            warnings.push(format!("RAM latency {latency:.0}ns -> trừ {cut:.1} điểm RAM"));
        }
    }

    if let Some(iops) = metric_number(metrics, "Storage", "4K Random IOPS") {
        if iops < 50_000.0 {
            let cut = ((50_000.0 - iops) / 100_000.0).min(1.0);
            if let Some(s) = raw.get_mut("Storage") {
                *s = (*s - cut).max(0.0);
            }
            warnings.push(format!("IOPS 4K {iops:.0} thấp -> trừ {cut:.1} điểm Storage"));
        }
    }

    warnings
}

/// Tính điểm cuối cho từng thành phần và điểm tổng theo trọng số.
pub fn compute_scores(
    raw: &BTreeMap<String, f64>,
    metrics: &BTreeMap<String, Vec<Metric>>,
    baseline: &BaselineStore,
) -> (BTreeMap<String, f64>, Vec<String>) {
    let mut adjusted = raw.clone();
    let mut warnings = apply_penalties(&mut adjusted, metrics);
    warnings.extend(missing_component_warnings(raw));

    let mut scores = BTreeMap::new();
    for (component, _) in WEIGHTS {
        let dist = baseline.distribution(component);
        scores.insert(
            component.to_string(),
            percentile_score(adjusted.get(component).copied().unwrap_or(0.0), &dist),
        );
    }

    let overall = WEIGHTS
        .iter()
        .map(|(name, w)| scores.get(*name).copied().unwrap_or(0.0) * w)
        .sum::<f64>()
        .clamp(0.0, SCORE_MAX);
    scores.insert("overall".to_string(), overall);

    (scores, warnings)
}

pub fn to_value(scores: &BTreeMap<String, f64>) -> Value {
    serde_json::to_value(scores).unwrap_or(Value::Null)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn weights_sum_to_one() {
        let sum: f64 = WEIGHTS.iter().map(|(_, w)| w).sum();
        assert!((sum - 1.0).abs() < 1e-9);
    }

    #[test]
    fn percentile_is_monotonic_and_bounded() {
        let dist = vec![1.0, 2.0, 3.0, 4.0];
        assert!(percentile_score(0.5, &dist) < percentile_score(2.5, &dist));
        assert!(percentile_score(2.5, &dist) < percentile_score(5.0, &dist));
        assert_eq!(percentile_score(5.0, &dist), SCORE_MAX);
    }

    #[test]
    fn no_goodwill_points() {
        let raw = BTreeMap::new();
        let metrics = BTreeMap::new();
        let store = BaselineStore::default();
        let (scores, _) = compute_scores(&raw, &metrics, &store);
        assert_eq!(scores.get("overall").copied().unwrap(), 0.0);
    }

    #[test]
    fn worker_keys_map_to_standard_scoring_keys() {
        let mut raw = BTreeMap::new();
        raw.insert("Thermal".to_string(), 8.0);
        raw.insert("System".to_string(), 8.0);
        let mapped = map_raw_scores(&raw);
        assert_eq!(mapped.get("Sustained"), Some(&8.0));
        assert_eq!(mapped.get("System"), Some(&8.0));
        assert!(!mapped.contains_key("Thermal"));
        assert!(!mapped.contains_key("Network"));
    }

    #[test]
    fn missing_components_are_reported() {
        let raw = BTreeMap::new();
        let warnings = missing_component_warnings(&raw);
        assert_eq!(warnings.len(), WEIGHTS.len());
        assert!(warnings.iter().any(|w| w.contains("CPU")));
    }

    #[test]
    fn throttling_penalty_reduces_sustained() {
        let mut raw = BTreeMap::new();
        raw.insert("Sustained".to_string(), 9.0);
        let metric = Metric {
            name: "Throttle".into(),
            value: "20.0".into(),
            unit: "%".into(),
            score: 0.0,
        };
        let mut metrics = BTreeMap::new();
        metrics.insert("Thermal".to_string(), vec![metric]);
        let warnings = apply_penalties(&mut raw, &metrics);
        assert!(raw["Sustained"] < 9.0);
        assert!(warnings.iter().any(|w| w.contains("Throttling")));
    }
}

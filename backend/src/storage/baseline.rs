//! Cơ sở dữ liệu baseline local (JSON), không cần internet.
//! Bao gồm các phân bố mẫu đại diện cho các tầm máy + kết quả người dùng chạy.

use super::{RunRecord, SCORE_MAX};
use anyhow::Result;
use serde::{Deserialize, Serialize};
use std::path::PathBuf;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct BaselineStore {
    pub runs: Vec<RunRecord>,
    #[serde(skip)]
    path: PathBuf,
}

/// Phân bố điểm mẫu (0-10) theo từng thành phần: máy văn phòng → flagship.
/// Dùng để tính percentile mà không cần internet.
const SEEDED: &[(&str, &[f64])] = &[
    ("CPU", &[2.5, 4.0, 5.2, 6.5, 7.8, 8.8, 9.6]),
    ("GPU", &[2.0, 3.5, 5.0, 6.2, 7.5, 8.8, 9.6]),
    ("RAM", &[3.0, 4.5, 5.8, 7.0, 8.2, 9.2, 9.8]),
    ("Storage", &[2.8, 4.2, 5.5, 6.8, 8.0, 9.0, 9.7]),
    ("Sustained", &[2.5, 4.0, 5.5, 6.8, 8.0, 9.0, 9.6]),
    ("System", &[3.5, 5.0, 6.2, 7.4, 8.5, 9.3, 9.8]),
];

impl BaselineStore {
    pub fn load(path: PathBuf) -> Self {
        let mut store: BaselineStore = std::fs::read_to_string(&path)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default();
        store.path = path;
        // Baseline của bản cũ dùng thang 0-100: chia 10 một lần rồi lưu lại.
        let legacy = store
            .runs
            .iter()
            .flat_map(|r| r.scores.values())
            .any(|v| *v > SCORE_MAX);
        if legacy {
            for run in &mut store.runs {
                for score in run.scores.values_mut() {
                    *score /= 10.0;
                }
            }
            let _ = store.save();
        }
        store
    }

    pub fn path(&self) -> &PathBuf {
        &self.path
    }

    pub fn add_run(&mut self, run: RunRecord) -> Result<()> {
        self.runs.push(run);
        if self.runs.len() > 50 {
            self.runs.remove(0);
        }
        self.save()
    }

    pub fn save(&self) -> Result<()> {
        if let Some(parent) = self.path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        std::fs::write(&self.path, serde_json::to_string_pretty(self)?)?;
        Ok(())
    }

    pub fn reset(&mut self) -> Result<()> {
        self.runs.clear();
        if self.path.exists() {
            std::fs::remove_file(&self.path)?;
        }
        Ok(())
    }

    pub fn list_runs(&self) -> Vec<serde_json::Value> {
        self.runs
            .iter()
            .map(|r| {
                serde_json::json!({
                    "run_id": r.run_id,
                    "timestamp": r.timestamp,
                    "mode": r.mode,
                    "overall": r.scores.get("overall").copied().unwrap_or(0.0),
                })
            })
            .collect()
    }

    pub fn distribution(&self, component: &str) -> Vec<f64> {
        let mut values: Vec<f64> = SEEDED
            .iter()
            .find(|(name, _)| *name == component)
            .map(|(_, v)| v.to_vec())
            .unwrap_or_else(|| vec![0.0, SCORE_MAX]);
        values.extend(
            self.runs
                .iter()
                .filter_map(|r| r.scores.get(component).copied()),
        );
        values
    }

    pub fn find_runs(&self, ids: &[String]) -> Vec<serde_json::Value> {
        self.runs
            .iter()
            .filter(|r| ids.contains(&r.run_id))
            .map(RunRecord::to_value)
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn seeded_distribution_covers_all_components() {
        let store = BaselineStore::default();
        for c in ["CPU", "GPU", "RAM", "Storage", "Sustained", "System"] {
            assert!(store.distribution(c).len() >= 2);
        }
    }

    #[test]
    fn chuyen_baseline_cu_sang_thang_10() {
        let dir = std::env::temp_dir().join("YourBenchmarkBaselineScaleTest");
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("baseline.json");
        let legacy = serde_json::json!({
            "runs": [{
                "run_id": "old",
                "timestamp": "x",
                "mode": "quick",
                "scores": { "CPU": 80.0, "overall": 40.0 },
                "metrics": {},
                "timings": {},
                "warnings": []
            }]
        });
        std::fs::write(&path, legacy.to_string()).unwrap();

        let store = BaselineStore::load(path.clone());
        assert_eq!(store.runs[0].scores["CPU"], 8.0);
        assert_eq!(store.runs[0].scores["overall"], 4.0);
        // Lần load sau không được chia tiếp.
        let again = BaselineStore::load(path);
        assert_eq!(again.runs[0].scores["CPU"], 8.0);
    }
}

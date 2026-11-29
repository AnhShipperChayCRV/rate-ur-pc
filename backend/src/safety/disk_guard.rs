//! Disk guard: mọi file tạm chỉ nằm trong %TEMP%\YourBenchmark\ và tự xóa.

use anyhow::{anyhow, Result};
use std::path::{Path, PathBuf};

pub fn ensure_temp_path(root: &Path, path: &Path) -> Result<()> {
    let root = std::fs::canonicalize(root).unwrap_or_else(|_| root.to_path_buf());
    let parent = path.parent().unwrap_or(path);
    let parent = std::fs::canonicalize(parent).unwrap_or_else(|_| parent.to_path_buf());
    if !parent.starts_with(&root) {
        return Err(anyhow!("Đường dẫn {path:?} nằm ngoài thư mục tạm cho phép"));
    }
    Ok(())
}

pub fn temp_file(root: &Path, name: &str) -> Result<PathBuf> {
    std::fs::create_dir_all(root)?;
    let path = root.join(name);
    ensure_temp_path(root, &path)?;
    Ok(path)
}

/// Giữ file tạm và xóa khi drop (kể cả khi test lỗi/panic).
pub struct TempFileGuard {
    path: PathBuf,
}

impl TempFileGuard {
    pub fn create(root: &Path, name: &str) -> Result<Self> {
        let path = temp_file(root, name)?;
        let file = std::fs::File::create(&path)?;
        drop(file);
        Ok(Self { path })
    }

    pub fn path(&self) -> &Path {
        &self.path
    }
}

impl Drop for TempFileGuard {
    fn drop(&mut self) {
        if let Err(e) = std::fs::remove_file(&self.path) {
            tracing::debug!("Không xóa được file tạm {:?}: {e}", self.path);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn temp_file_is_inside_root() {
        let root = std::env::temp_dir().join("YourBenchmarkTestDisk");
        std::fs::create_dir_all(&root).unwrap();
        let guard = TempFileGuard::create(&root, "probe.bin").unwrap();
        assert!(guard.path().starts_with(&root));
        assert!(guard.path().exists());
        drop(guard);
        assert!(!root.join("probe.bin").exists());
    }
}

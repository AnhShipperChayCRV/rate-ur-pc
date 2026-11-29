//! Máy chủ JSON-RPC 2.0 trên stdio. Không dùng HTTP.
//! Đọc từng dòng từ stdin, gọi Orchestrator, ghi một dòng kết quả ra stdout.
//! Notification (progress/log) được chuyển tiếp từ kênh event của Orchestrator.

use super::{notification, prepare_request, RequestCheck, RpcResponse};
use crate::orchestrator::Orchestrator;
use anyhow::Result;
use serde_json::Value;
use std::sync::Arc;
use tokio::io::{stdin, stdout, AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::sync::Mutex;

type Out = Arc<Mutex<tokio::io::Stdout>>;

async fn write_line(out: &Out, value: &Value) -> Result<()> {
    let mut s = out.lock().await;
    let mut line = serde_json::to_string(value)?;
    line.push('\n');
    s.write_all(line.as_bytes()).await?;
    s.flush().await?;
    Ok(())
}

async fn write_error(out: &Out, id: Value, code: i32, message: impl Into<String>) -> Result<()> {
    let resp = RpcResponse::err(id, code, message);
    write_line(out, &serde_json::to_value(resp)?).await
}

pub async fn serve(orchestrator: Orchestrator) -> Result<()> {
    let out: Out = Arc::new(Mutex::new(stdout()));
    let orch = Arc::new(orchestrator);

    // Chuyển tiếp event nội bộ thành notification cho frontend.
    let mut events = orch.subscribe_events();
    let out_events = out.clone();
    tokio::spawn(async move {
        while let Some(event) = events.recv().await {
            let method = event
                .get("method")
                .and_then(Value::as_str)
                .unwrap_or("log")
                .to_string();
            let params = event
                .get("params")
                .cloned()
                .unwrap_or_else(|| serde_json::json!({}));
            if let Err(e) = write_line(&out_events, &notification(&method, params)).await {
                tracing::warn!("Ghi notification thất bại: {e}");
            }
        }
    });

    let reader = BufReader::new(stdin());
    let mut lines = reader.lines();

    while let Some(line) = lines.next_line().await? {
        let line = line.trim();
        if line.is_empty() {
            continue;
        }

        // Lỗi parse JSON vẫn trả -32700.
        let value: Value = match serde_json::from_str(line) {
            Ok(v) => v,
            Err(e) => {
                write_error(&out, Value::Null, -32700, format!("JSON không hợp lệ: {e}")).await?;
                continue;
            }
        };

        let request = match prepare_request(value) {
            RequestCheck::Valid(r) => r,
            RequestCheck::Rejected { id, code, message } => {
                // Notification (không có id) KHÔNG được trả response.
                if let Some(id) = id {
                    write_error(&out, id, code, message).await?;
                }
                continue;
            }
        };

        let has_id = request.id.is_some();
        let id = request.id.clone().unwrap_or(Value::Null);
        let orch_call = orch.clone();
        let out_call = out.clone();

        // Mỗi request được xử lý trên task riêng để không chặn vòng đọc.
        tokio::spawn(async move {
            let result: Result<Value, String> =
                match orch_call.dispatch(&request.method, &request.params).await {
                    Ok(v) => Ok(v),
                    Err(e) => {
                        tracing::error!("{} -> {}", request.method, e);
                        Err(format!("{e:#}"))
                    }
                };
            // Notification: vẫn thực hiện nhưng không gửi response.
            if !has_id {
                return;
            }
            let resp = match result {
                Ok(v) => RpcResponse::ok(id, v),
                Err(msg) => RpcResponse::err(id, -32000, msg),
            };
            if let Ok(value) = serde_json::to_value(resp) {
                if let Err(e) = write_line(&out_call, &value).await {
                    tracing::warn!("Ghi response thất bại: {e}");
                }
            }
        });
    }

    Ok(())
}

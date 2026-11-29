pub mod server;

use crate::orchestrator;
use serde::{Deserialize, Serialize};
use serde_json::Value;

/// Yêu cầu JSON-RPC 2.0, một dòng JSON trên stdin.
#[derive(Debug, Deserialize)]
pub struct RpcRequest {
    pub jsonrpc: String,
    pub id: Option<Value>,
    pub method: String,
    #[serde(default)]
    pub params: Value,
}

/// Phản hồi JSON-RPC 2.0, một dòng JSON trên stdout.
#[derive(Debug, Serialize)]
pub struct RpcResponse {
    pub jsonrpc: &'static str,
    pub id: Value,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub result: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<RpcError>,
}

#[derive(Debug, Serialize)]
pub struct RpcError {
    pub code: i32,
    pub message: String,
}

impl RpcResponse {
    pub fn ok(id: Value, result: Value) -> Self {
        Self {
            jsonrpc: "2.0",
            id,
            result: Some(result),
            error: None,
        }
    }

    pub fn err(id: Value, code: i32, message: impl Into<String>) -> Self {
        Self {
            jsonrpc: "2.0",
            id,
            result: None,
            error: Some(RpcError {
                code,
                message: message.into(),
            }),
        }
    }
}

/// Tạo notification không có id để frontend cập nhật tiến độ/log.
pub fn notification(method: &str, params: Value) -> Value {
    serde_json::json!({
        "jsonrpc": "2.0",
        "method": method,
        "params": params,
    })
}

/// Kết quả validate một request: hợp lệ, hoặc bị từ chối kèm id (nếu có).
pub enum RequestCheck {
    Valid(RpcRequest),
    Rejected {
        id: Option<Value>,
        code: i32,
        message: String,
    },
}

/// Parse `Value` TRƯỚC rồi mới validate JSON-RPC: batch -> -32600,
/// method lạ -> -32601, request sai -> -32600. Notification giữ id = None.
pub fn prepare_request(value: Value) -> RequestCheck {
    if value.is_array() {
        return RequestCheck::Rejected {
            id: None,
            code: -32600,
            message: "Batch request không được hỗ trợ".into(),
        };
    }
    let has_id = value
        .as_object()
        .map(|obj| obj.contains_key("id"))
        .unwrap_or(false);
    let id = value.get("id").cloned();

    let request: RpcRequest = match serde_json::from_value(value) {
        Ok(r) => r,
        Err(e) => {
            return RequestCheck::Rejected {
                id: if has_id { id } else { None },
                code: -32600,
                message: format!("Request không hợp lệ: {e}"),
            }
        }
    };
    if request.jsonrpc != "2.0" {
        return RequestCheck::Rejected {
            id,
            code: -32600,
            message: "jsonrpc phải là 2.0".into(),
        };
    }
    if !orchestrator::is_known_method(&request.method) {
        return RequestCheck::Rejected {
            id,
            code: -32601,
            message: format!("Method không tồn tại: {}", request.method),
        };
    }
    RequestCheck::Valid(request)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn batch_is_invalid_request() {
        let value = serde_json::json!([{"jsonrpc":"2.0","id":1,"method":"preflight"}]);
        match prepare_request(value) {
            RequestCheck::Rejected { code, id, .. } => {
                assert_eq!(code, -32600);
                assert!(id.is_none());
            }
            RequestCheck::Valid(_) => panic!("batch phải bị từ chối"),
        }
    }

    #[test]
    fn unknown_method_is_method_not_found() {
        let value = serde_json::json!({"jsonrpc":"2.0","id":7,"method":"nope"});
        match prepare_request(value) {
            RequestCheck::Rejected { code, id, .. } => {
                assert_eq!(code, -32601);
                assert_eq!(id, Some(serde_json::json!(7)));
            }
            RequestCheck::Valid(_) => panic!("method lạ phải bị từ chối"),
        }
    }

    #[test]
    fn notification_keeps_no_id() {
        let value = serde_json::json!({"jsonrpc":"2.0","method":"nope","params":{"x":1}});
        match prepare_request(value) {
            RequestCheck::Rejected { id, .. } => assert!(id.is_none()),
            RequestCheck::Valid(r) => assert!(r.id.is_none()),
        }
    }

    #[test]
    fn valid_request_is_accepted() {
        let value = serde_json::json!({"jsonrpc":"2.0","id":1,"method":"preflight"});
        match prepare_request(value) {
            RequestCheck::Valid(r) => {
                assert_eq!(r.method, "preflight");
                assert_eq!(r.id, Some(serde_json::json!(1)));
            }
            RequestCheck::Rejected { message, .. } => panic!("request hợp lệ: {message}"),
        }
    }
}

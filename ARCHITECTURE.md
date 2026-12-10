# Architecture Record · Day 24 · Track 3

Tài liệu mô tả đúng những gì `src/student_agent/workflow.py` làm. Chỉ ghi quyết định có thể kiểm chứng trong code và trace; không ghi prompt hay chuỗi suy luận.

## 1. System overview

`day24 run` đọc `inputs/<case_id>.json`, ghi `case_received`, rồi gọi `solve_case(case, gateway, trace)`. Coordinator giao việc lần lượt cho các specialist; mỗi specialist gọi MCP qua `ResilientGateway` (idempotency, retry, timeout) bằng `CaseCtx.call`, hàm này chặn tool ngoài phạm vi của agent và ghi `tool_result_consumed`. Draft output đi qua verifier rồi CLI ghi `outputs/`, `traces/` và `case_finalized`.

```text
inputs/<case>.json
   │  case_received (CLI)
   ▼
Coordinator ── task_assigned ──► order-agent ──► (order không tồn tại?) ──► draft insufficient_evidence
   │                               │ handoff                                         │
   │         status canceled / unavailable            status delivered               │
   │              │                                        │                         │
   │   payment-agent, refund-agent             payment-agent, shipment-agent         │
   │              └────────────┬───────────────────────────┘                         │
   │                      policy-agent (get_policy theo loại vấn đề)                  │
   ▼                           │ handoff                                             │
 draft output ◄────────────────┴─────────────────────────────────────────────────────┘
   │ task_assigned (VERIFY_DRAFT)
   ▼
Verifier (không gọi tool) ── PASS hoặc hạ cấp ──► verification_completed ──► outputs/ + case_finalized (CLI)
```

Toàn bộ dữ liệu đi qua 9 tool MCP; code không đọc `world.json` hay `audit.jsonl`. Lời khách chỉ được đọc bằng luật regex (`claim_hint`) để ghi nhận *lời khai* vào trace; kết luận không dựa vào nó. Không dùng LLM.

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff |
| --- | --- | --- | --- |
| Coordinator | `case` (id, `referenced_order_ids`, lời khách) | Chọn nhánh theo `order_status`, giao việc (`task_assigned`), ghép draft output, gọi verifier. Không gọi tool. | Draft output theo schema `l3a-output-v2` |
| Order/item | `order_id` | Tools: `get_order`, `get_order_items`, `get_seller` (chỉ khi đơn `unavailable` có item). Báo đơn có tồn tại không, trạng thái, item. | `handoff` `ORDER_FOUND` / `ORDER_NOT_FOUND` / `ORDER_UNREACHABLE` |
| Payment | `order_id`, danh sách item | Tool: `get_payments`. Tính tổng capture so với tổng `price + freight_value`, nhận diện capture trùng (cùng `authorization_id` và số tiền), thu thừa, trả nhiều phần hợp lệ. | `handoff` `PAYMENT_DUPLICATE` / `OVERCHARGE` / `SPLIT` / `EXACT` / `SHORT` |
| Shipment | `order_id`, item, order | Tool: `get_shipment`. Số ngày trễ theo ngày lịch (`delivered_at` so với `estimated_delivery_date`), bên chịu trách nhiệm (so thời điểm `handed_to_carrier_at` với `shipping_limit_date` muộn nhất, cả giờ), lệch `delivered_at` giữa order và shipment. | `handoff` `SHIPMENT_FOUND` / `SHIPMENT_ABSENT` kèm `late_days`, `conflict` |
| Refund | `order_id`, `received_at` | Tool: `get_refunds`. Phân loại `failed` / `pending` / không có; so `expected_by` với ngày nhận khiếu nại để biết còn trong hạn xử lý không. | `handoff` `REFUND_FAILED` / `REFUND_PENDING` / `REFUND_NONE` |
| Policy | `topic` | Tool: `get_policy`. Topic dùng: `refund`, `refund_sla`, `payments`, `late_delivery`, `data_sources`. Ghi `policy_decided`. | `handoff` `POLICY_FOUND` / `POLICY_UNREACHABLE` |
| Verifier | draft output, tập ref đã nhận và đã trace | Không gọi tool. Chạy các invariant ở mục 6. | `verification_completed` với `PASS` hoặc `DOWNGRADED_<lý do>` |

Quyền gọi tool được ép bằng bảng `TOOLS_BY_AGENT`: agent gọi tool ngoài bảng thì `CaseCtx.call` raise `ScopeError` (lỗi lập trình, không retry). Ví dụ payment-agent không gọi được `get_order`, verifier không gọi được tool nào.

## 3. Giao tiếp giữa các agent

- **Message envelope**: coordinator giao việc bằng `task_assigned(target, decision_code)`; agent trả bằng `handoff(target="coordinator", decision_code, attributes)`. `attributes` chỉ chứa con số và mã quan sát được (`order_status`, `captures`, `late_days`, `conflict`), không có nội dung suy luận.
- **Correlation**: mọi event và mọi lời gọi tool mang `case_id` của case đang xử lý; `ResilientGateway` đưa `case_id` vào idempotency key nên evidence không dùng chéo case, và CLI gọi `forget_case` sau mỗi case.
- **Điều kiện handoff**: order-agent chạy trước. Nếu `found=false` thì dừng, không giao việc cho agent khác. Nếu `order_status` là `canceled`/`unavailable` thì giao payment-agent, refund-agent rồi policy-agent. Ngược lại thì giao payment-agent và shipment-agent rồi policy-agent. Mỗi agent chỉ chạy khi nhánh cần nó (không gọi `get_shipment` cho đơn huỷ, không gọi `get_refunds` cho đơn đã giao).
- **Timeout và vòng lặp**: mỗi tool call bị giới hạn bởi `RetryPolicy.call_timeout` (60 s, tối đa 3 lần thử). Luồng là một chuỗi tuyến tính, mỗi agent chạy tối đa một lần cho mỗi topic hoặc tool, nên không có vòng lặp giao việc.

## 4. Evidence lifecycle

1. `EvidenceGateway.call` kiểm response theo `mcp-evidence-response-v1`; response sai contract thành `GatewayError(invalid_response)`.
2. `CaseCtx.call` nhận `ToolOutcome`. Nếu thành công thì thêm `evidence_ref` vào `received` (server đã cấp ref này trong case này) và `consumed`, rồi emit `tool_result_consumed(actor, tool_name, evidence_refs=[ref])`.
3. Mỗi nhánh chọn tập ref **cần để chứng minh kết luận** (ví dụ `duplicate_charge`: payments + policy `payments`; `late_delivery_*`: order, items, shipment, policy `late_delivery`, thêm policy `data_sources` khi có xung đột). Evidence đã đọc nhưng không hỗ trợ kết luận (ví dụ `get_refunds` trả `refunds: []` ở case `canceled_order_paid`) vẫn nằm trong trace nhưng không được trích dẫn.
4. Entity `found=false` vẫn là evidence: `insufficient_evidence` trích chính ref của `get_order` trả `found=false`.
5. Evidence nằm trong `CaseCtx` của đúng một case và không được tái sử dụng sang case khác.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`). Lỗi quan sát được của mock server: `503 service unavailable, try again`, khớp `TRANSIENT_MARKERS` (`503`, `unavailable`, `try again`), nên không phải sửa marker. | Agent dùng `try_call`, không raise. Thiếu tool bắt buộc thì coordinator trả `insufficient_evidence` / `needs_investigation`, confidence 0,2, hoàn 0, chỉ trích ref đã nhận (`degraded()`). Case vẫn có `task_assigned`, `handoff`, `verification_completed`. | `handoff` `ORDER_UNREACHABLE`; `verification_completed` có `attributes.missing_tools`; cause `EVIDENCE_UNREACHABLE` / `ORDER_SOURCE_UNREACHABLE` / `POLICY_UNREACHABLE` |
| Not found | Không: cache âm theo idempotency key | `found=false` của `get_order` là evidence hợp lệ: `insufficient_evidence`, confidence 0,4, trích ref đó. Lỗi `not_found` ở tầng gateway (ngoài thiết kế dữ liệu) chỉ rơi vào nhánh `try_call` thất bại như trên. | `handoff` `ORDER_NOT_FOUND`; cause `ORDER_NOT_FOUND` |
| Response sai evidence contract | Không | Không dùng dữ liệu đó, hạ cấp như trên | `verification_completed` có `missing_tools` |
| LLM lỗi / timeout / JSON hỏng | Không áp dụng: workflow không dùng LLM | Luật regex (`claim_hint`) | Không có |
| Source conflict | Không (không phải lỗi tạm thời) | Hỏi `get_policy(data_sources)`: carrier tracking (shipment) là nguồn đúng cho ngày giao. Dùng `shipment.delivered_at`, ghi `data_conflicts[{field: delivered_at, sources: [order, shipment], selected_source: shipment, resolution_code: CARRIER_TRACKING_WINS}]`, hạ confidence từ 0,95 xuống 0,90, trích thêm ref policy `data_sources`. Nếu không lấy được policy này thì hạ cấp. | `task_assigned` `LOOKUP_POLICY_DATA_SOURCES`, `handoff` `SHIPMENT_FOUND` với `conflict=true` |
| Invalid specialist result | Không | Verifier không sửa draft mà hạ cấp: `needs_investigation`, confidence 0,2, hoàn 0, chỉ giữ ref hợp lệ. Specialist gọi tool ngoài quyền thì `ScopeError` (bug, không nuốt). | `verification_completed` `DOWNGRADED_<REFUND_SUM \| REF_NOT_FROM_CASE \| ...>` |

Kiểm thử offline: `day24 simulate` và `pytest` (xem `docs/resilience.md`).

Retry có giới hạn và idempotent (cùng `case_id`, tool, tham số chỉ chạm server một lần khi thành công). Thiếu evidence không bao giờ được chuyển thành dữ liệu phỏng đoán.

## 6. Verification invariants

Verifier chạy sau khi coordinator ghép draft và trước `verification_completed`. Một invariant sai thì kết luận bị hạ cấp (mục 5, dòng cuối), không bị chỉnh cho khớp:

1. **Schema**: do CLI kiểm ngay sau khi `solve_case` trả về (`validate_output`); verifier kiểm thêm `confidence` trong [0, 1] (`CONFIDENCE_RANGE`).
2. **Entity scope**: `affected_entities.order_ids` chỉ được chứa order id của case (`ENTITY_OUT_OF_SCOPE`); `payment_references`, `item_ids`, `seller_ids` được lấy từ chính evidence của order đó.
3. **Evidence ownership**: mọi `evidence_ref` đã trích phải nằm trong tập ref gateway trả cho case này (`REF_NOT_FROM_CASE`).
4. **Claim linkage**: mọi ref đã trích phải có event `tool_result_consumed` (`REF_NOT_TRACED`).
5. **Money totals**: tổng `refund_lines[].amount_brl` bằng `recommended_refund_brl` đến 2 chữ số (`REFUND_SUM`); số hoàn không vượt tổng đã capture (`REFUND_ABOVE_CAPTURED`).
6. **Status/action consistency**: `no_action` không có tiền hoàn; `action_required` có ít nhất một `resolution_actions` (`NO_ACTION_WITH_REFUND`, `ACTION_MISSING`).
7. **Responsibility/action**: bên chịu trách nhiệm và hành động do cùng một nhánh quyết định nên khớp nhau (ví dụ `late_delivery_seller` đi với `party_type=seller` và `REFUND_FREIGHT`); chưa có kiểm chéo riêng ngoài việc dùng chung nhánh.
8. **Confidence bounds**: `insufficient_evidence` phải có confidence ≤ 0,5 và hoàn 0 (`INSUFFICIENT_NOT_LOW`).

## 7. Reproducibility

- **Model/config**: không dùng LLM; mọi quyết định là luật xác định trong `workflow.py`. Không có seed của thuật toán. Jitter của backoff dùng `random.Random()` mặc định trong `ResilientGateway`, nên số `retries` ở `fault>0` thay đổi giữa các lần chạy (lỗi của mock server cũng ngẫu nhiên).
- **Dependency**: `pyproject.toml` giới hạn phiên bản (`mcp>=2,<3`, `httpx2>=2,<3`, `jsonschema>=4.25,<5`, ...); chạy bằng Python 3.12 trong `.venv`. Dữ liệu: Olist từ Kaggle + `day26-cases-v2.zip` (kiểm SHA-256 trong `scripts/download_data.sh`).
- **Concurrency**: các case chạy tuần tự, mỗi case gọi tool tuần tự (một lời gọi tại một thời điểm), nên không có vấn đề thứ tự khi retry.
- **Lệnh chạy**: `day24 mock-server [--fault-rate F]` rồi `day24 run --note "..."`, `day24 validate`, `day24 package`, `day24 verify --mssv 2A202603568`. Lần chạy fault-free cho 100 case mất khoảng 1,5 giây ở máy này; `fault=0.2` mất khoảng 70 giây vì backoff.
- **Giới hạn tài nguyên**: một kết nối MCP, `call_timeout` 60 s, tối đa 3 lần thử mỗi lời gọi, khoảng 470 lời gọi cho 100 case.
- Không ghi API key trong tài liệu hay trace; `.env` không commit.

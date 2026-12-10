# Báo cáo Day 24 · Track 3 · Nguyễn Hoàng Cường · 2A202603568

Fork: https://github.com/olivercuongnguyen-ca/K5-L3A-Track3-Day24-NguyenHoangCuong-2A202603568-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `ff9b168` (commit lúc 05:44:05Z ngày 2026-12-10; lần chạy `fault=...` đầu tiên trong `results/runs.csv` lúc 05:44:15Z, sau commit)

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi, mọi lời gọi thành công ngay lần đầu. Lần chạy `dev` gần nhất: 470 `requests`, 470 `server_calls`, 0 retry. |
| `fault=0.05` | ≈ 25 (khoảng 17–33) | 0 | Mỗi lời gọi lỗi 503 với xác suất p = 0,05, độc lập. Một request cần retry với xác suất p, cần retry lần hai với xác suất p², nên retry kỳ vọng = 470 × (p + p²) = 470 × 0,0525 ≈ 24,7. Request hết 3 lần thử (p³ = 0,000125) kỳ vọng 0,06 request, tức gần như chắc chắn 0 `failures`. |
| `fault=0.2` | ≈ 113 (khoảng 90–135) | 0 (nhưng ≈ 4 case bị hạ cấp) | Cùng công thức với p = 0,2: retry = 470 × (0,2 + 0,04) ≈ 113. Request hết 3 lần thử có xác suất p³ = 0,008, kỳ vọng 470 × 0,008 ≈ 3,8 → `failures` ≈ 4 (khoảng 1–8). `server_calls` ≈ `requests` + `retries` ≈ 583. `fallback_cases` của CLI vẫn bằng 0 vì agent dùng `try_call`: khi thiếu evidence, agent tự hạ cấp case về `insufficient_evidence` (confidence 0,2) và trace ghi `missing_tools`, chứ không raise `GatewayError`. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

Đối chiếu với `results/runs.csv`, một lần chạy cho mỗi điều kiện, 100 case mỗi lần:

- `fault=0`: đúng. `retries` = 0, `fallback_cases` = 0.
- `fault=0.05`: `retries` = 17, dự đoán ≈ 25 (khoảng 17–33), nên số đo nằm đúng cận dưới của khoảng. Độ lệch chuẩn của số retry theo mô hình độc lập là √(470 × 0,0525 × 0,9475) ≈ 4,8, nên 17 thấp hơn kỳ vọng 24,7 khoảng 1,6 độ lệch chuẩn. Một lần chạy không đủ để nói công thức p + p² sai; tôi không chạy lại để tìm số "đẹp" hơn. `fallback_cases` = 0 và `failures` = 0 như dự đoán.
- `fault=0.2`: `retries` = 112, dự đoán ≈ 113: đúng. `failures` = 4 (4 request hết 3 lần thử), dự đoán ≈ 4: đúng. `fallback_cases` = 0 như dự đoán, nhưng 4 case bị agent hạ cấp (mục 1).
- Chỗ tôi chưa lường trước: `requests` giảm từ 470 xuống 464 ở `fault=0.2`, vì case bị hạ cấp bỏ qua các lời gọi phía sau (xem mục 1). Công thức dự đoán coi 470 là hằng số.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `256147bab5eb` | 470 | 470 | 0 | 0 | 0 |
| `fault=0.05` | `256147bab5eb` | 470 | 487 | 17 | 0 | 0 |
| `fault=0.2` | `256147bab5eb` | 464 | 576 | 112 | 4 | 0 |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? Ở `fault=0.05` (470 request, 3 lần thử mỗi request) retry che hết: 17 retry, `failures` = 0, không case nào mất evidence. Ở `fault=0.2` retry che phần lớn nhưng không hết: 112 retry cứu 460 trong 464 request, còn 4 request (0,86 %, kỳ vọng p³ = 0,8 %) hết 3 lần thử và thành `failures`. Với mô hình lỗi độc lập, số request kỳ vọng thất bại là 470 × p³, nên `failures` ≥ 1 bắt đầu khi p ≥ (1/470)^(1/3) ≈ 0,13; điều này khớp với việc `fault=0.05` có 0 `failures` và `fault=0.2` có 4.
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? `requests` đếm lời gọi logic của agent, `server_calls` đếm lần thực sự chạm server, mỗi retry thêm một lần. Vì vậy `server_calls` − `requests` = `retries` ở cả hai điều kiện có lỗi: 487 − 470 = 17 (`fault=0.05`, +3,6 %) và 576 − 464 = 112 (`fault=0.2`, +24,1 %). `cache_hits` = 0 ở mọi điều kiện vì `solve_case` không gọi cùng `(case_id, tool, args)` hai lần, nên idempotency trong workflow này không giảm lời gọi (khác kịch bản `duplicate_calls` ở mục 2).
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? `fallback_cases` của CLI = 0 ở cả ba điều kiện, vì agent dùng `try_call` và tự hạ cấp thay vì raise `GatewayError`; mỗi case hạ cấp vẫn có đủ `task_assigned`, `handoff`, `verification_completed` (trace ghi `missing_tools`). Bốn case hạ cấp ở `fault=0.2`, so với kết luận của lần chạy `final` không lỗi:

  | Case | Tool hết 3 lần thử | Kết luận ở `fault=0.2` | Kết luận ở lần `final` | Số ref được trích |
  |---|---|---|---|---|
  | `L3A_MOCK_002` | `get_order_items` | `insufficient_evidence`, hoàn 0 | `late_delivery_logistics`, hoàn 23,70 BRL | 3 so với 4 |
  | `L3A_MOCK_013` | `get_order` | `insufficient_evidence`, hoàn 0 | `duplicate_charge`, hoàn 126,33 BRL | 0 so với 2 |
  | `L3A_MOCK_018` | `get_refunds` | `insufficient_evidence`, hoàn 0 | `canceled_order_paid`, hoàn 433,59 BRL | 3 so với 3 |
  | `L3A_MOCK_042` | `get_order` | `insufficient_evidence`, hoàn 0 | `insufficient_evidence`, hoàn 0 | 0 so với 1 |

  Ba trong bốn case mất kết luận đúng và 583,62 BRL tiền hoàn (23,70 + 126,33 + 433,59). Case `L3A_MOCK_042` cho cùng nhãn nhưng vì lý do sai: order thật sự không tồn tại, mà ở `fault=0.2` agent không lấy được evidence của sự vắng mặt đó nên trích 0 ref. `requests` giảm 470 → 464 vì bốn case bỏ qua các lời gọi phía sau (002 và 018 bỏ 1 lần, 013 bỏ 4 lần). Bài được chấm theo lần chạy `final` không lỗi, nên các case này không ảnh hưởng điểm nộp.

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:

- `transient_timeout`: naive crash (`TimeoutError: MCP tool get_payments timed out`, 2 lần gọi) còn resilient chạy xong sau 1 retry (3 lần gọi). Cơ chế: `classify()` xếp `TimeoutError` vào `ErrorKind.TRANSIENT`, `_call_with_retry` ngủ `RetryPolicy.delay(attempt)` (backoff mũ + jitter) rồi gọi lại, tối đa `max_attempts` = 3.
- `duplicate_calls`: naive gọi server 5 lần, resilient gọi 2 lần (`dedup` = 3). Cơ chế: `idempotency_key(case_id, tool, args)` cộng với bảng `_results` (cache kết quả) và `_inflight` (gộp lời gọi song song cùng key). Trong workflow thật của tôi `cache_hits` = 0 nên cơ chế này không tạo ra khác biệt đo được.

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

`L3A_MOCK_007` (lần chạy `final`, `fault=0`).

- Lời khách: "I paid for order 17730abfa8d9d28e57620c6e99043790 and never heard back. What happened?" Khách không nói loại vấn đề.
- Agent và tool: coordinator giao `LOOKUP_ORDER` cho order-agent, gọi `get_order`, nhận `data.found=false` kèm `warnings`. Order-agent bàn giao `ORDER_NOT_FOUND`; coordinator dừng tại đó, không giao cho payment, shipment hay refund-agent.
- Evidence được trích: `ev_MOCK_ez7Rn9AHo_NDifJPcdzzM7av2mVGcY6u` (`get_order`, `found=false`), có `tool_result_consumed` tương ứng.
- Kết luận: `insufficient_evidence`, `needs_investigation`, confidence 0,4, hoàn 0 BRL, hành động `ESCALATE_TO_MANUAL_REVIEW`.
- Vì sao không phải `unsupported_claim`: `unsupported_claim` cần evidence nói ngược lời khách (ví dụ khách nói trễ nhưng giao đúng hạn). Ở đây không có đơn nào để so, nên không thể nói lời khách sai; chỉ có thể nói chưa kiểm chứng được. Tôi chọn confidence 0,4 chứ không phải 0,2 của fallback vì việc đơn không tồn tại là chắc chắn (evidence trực tiếp), còn điều chưa chắc là khiếu nại đúng hay sai. Đây là chỗ tôi chấp nhận đánh đổi với calibration: nếu đáp án là `insufficient_evidence`, confidence 0,4 bị trừ điểm so với 0,9, nhưng hướng dẫn verifier yêu cầu confidence thấp cho nhãn này.
- Chín case cùng kiểu (`found=false`) đều đi nhánh này.

### 3.2 Một case có `data_conflicts`

`L3A_MOCK_022` (lần chạy `final`, `fault=0`).

- Lời khách: "Order e6b23db78d4473c921fb9315e04b5c0f arrived 11 days late. I want compensation."
- Agent và tool: order-agent `get_order`, `get_order_items`; payment-agent `get_payments` (1 capture 65,14 BRL, đúng bằng tiền hàng + ship, loại bỏ nhóm thanh toán); shipment-agent `get_shipment`; policy-agent `get_policy(late_delivery)` rồi `get_policy(data_sources)`.
- Xung đột: `order.order_delivered_customer_date` = 2017-05-17 09:30:02, `shipment.delivered_at` = 2017-05-18 18:30:02, hạn `estimated_delivery_date` = 2017-05-12. Policy `data_sources` nói carrier tracking (shipment) là nguồn đúng, nên dùng ngày 2017-05-18: trễ 6 ngày lịch (nguồn order chỉ cho 5 ngày). Lời khách "11 ngày" không khớp cả hai nguồn nhưng đơn vẫn trễ nên không phải `unsupported_claim`.
- Trách nhiệm: `handed_to_carrier_at` = 2017-05-04 11:36:47, muộn hơn `shipping_limit_date` muộn nhất của 2 item (2017-04-26 21:01:54), nên lỗi seller (cả hai seller của đơn).
- Evidence được trích (5 ref): `ev_MOCK_yO50hLNLkMXZ0tUwiwu2YwFyrugy4RxT` (order), `ev_MOCK_ZWW1dzR49D9fqnIjP1Z37wTvbNI4xix1` (items), `ev_MOCK_S1BLPMBLYCRtjKI6bnJSG3sW0cel2aa1` (shipment), `ev_MOCK_io31sb1TX0sfWVOZlp9qSwTQ_l4miQYO` (policy `late_delivery`), `ev_MOCK_79WYniRbxj_35N64AFF7L6qjPFu_s0IQ` (policy `data_sources`). Ref payments được đọc nhưng không trích vì không hỗ trợ kết luận.
- Kết luận: `late_delivery_seller`, `action_required`, hoàn 32,65 BRL (tổng `freight_value` 19,21 + 13,44 theo policy), `data_conflicts` = [`delivered_at`, nguồn `order` và `shipment`, chọn `shipment`, `CARRIER_TRACKING_WINS`], confidence 0,90 (thấp hơn 0,95 của case không xung đột vì phải dựa vào một luật chọn nguồn).
- Sáu case có xung đột (`021`, `022`, `046`, `063`, `092`, `094`): ở cả sáu, ngày giao của order lệch với shipment từ 1 ngày lịch trở lên và số ngày trễ đổi, nhưng nhãn late/seller/logistics không đổi.

### 3.3 Một case bạn làm sai hoặc không chắc

`L3A_MOCK_040` (lần chạy `final`): tôi không chắc kết luận `refund_pending` là đầy đủ.

- Lời khách: "My order 943625151a5d8d00da80e96a90930e03 was canceled and I still haven't received my refund." Đơn nhận lúc 2018-02-24.
- Evidence: đơn `canceled`, capture 50,63 BRL, refund `pending` (yêu cầu 2018-02-20 10:10:26, hạn xử lý `expected_by` 2018-03-07, còn trong 15 ngày SLA). Kết luận của tôi: `refund_pending`, `no_action`, hoàn 0 BRL, hành động `INFORM_CUSTOMER_EXPECTED_REFUND_DATE`, confidence 0,95; evidence trích: `ev_MOCK_Qe6zIZmi4t8g3OxhUX0hQ85a_nawKNt3` (refunds), `ev_MOCK_mRdcNRkXd_AEe-1BSdVE9GymkXFyk2-A` (policy `refund_sla`).
- Điều tôi không kiểm: đơn này (cùng `L3A_MOCK_056`, `L3A_MOCK_067`) đã được bàn giao cho hãng vận chuyển và `get_shipment` trả trạng thái `in_transit` (bàn giao 2018-02-20 16:48:58, sau thời điểm yêu cầu hoàn tiền 10:10:26). Một đơn đã huỷ mà hàng vẫn đang đi là một bất thường thật, nhưng coordinator không giao việc cho shipment-agent ở nhánh đơn huỷ, nên output không nhắc tới nó. Nếu đáp án mong đợi một hành động thu hồi hàng hoặc một `data_conflicts` giữa trạng thái đơn và trạng thái vận chuyển thì tôi sai ở trường này, dù `primary_issue` có thể đúng.
- Confidence 0,95 là hằng số tôi đặt cho nhánh luật, không hiệu chỉnh trên dữ liệu có đáp án; với case này con số cao hơn mức tôi thực sự chắc.
- Sẽ sửa: cho shipment-agent chạy ở nhánh `canceled`, nếu `get_shipment` có `found=true` và trạng thái chưa `delivered` thì thêm `resolution_actions` (ví dụ `RECALL_SHIPMENT`) và hạ confidence xuống khoảng 0,8; tôi không làm vì chưa có policy nào trong 5 topic nói về trường hợp này, nên đây sẽ là luật tôi tự bịa.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Các loại vấn đề phân bố gần đều (9 case mỗi loại, 10 cho `canceled_order_paid`), refund và capture trùng là dữ liệu sinh với `authorization_id` trùng nhau, nên luật "cùng `authorization_id` và cùng số tiền" tách được `duplicate_charge` khỏi `valid_split_payment` gần như tuyệt đối. Việc 100 case ra nhãn gọn gàng không cho biết tỉ lệ đúng trên dữ liệu thanh toán thật, nơi capture trùng hiếm và nhập nhằng hơn nhiều. |
| Lời khiếu nại sinh từ mẫu câu | Chỉ có 18 mẫu câu tiếng Anh, mỗi case một order id, và nhiều mẫu cố ý mơ hồ ("Something is wrong with the payment"). Workflow của tôi quyết định `primary_issue` hoàn toàn từ evidence và chỉ ghi `claim_hint` vào trace, nên chưa được thử với tin nhắn đa ngôn ngữ, thiếu order id hay nhiều order id; khi không có order id, code chỉ biết hạ cấp (`NO_ORDER_REFERENCED`). |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi là 503 độc lập theo từng lời gọi, nên công thức retry = N × (p + p²) dự đoán khá tốt (112 so với 113 ở `fault=0.2`). Hệ thật có lỗi tương quan (cả dịch vụ sập 30 giây), khi đó 3 lần thử cách nhau 0,5 s và 1 s sẽ cùng thất bại và `failures` cao hơn nhiều so với 470 × p³. Mỗi điều kiện tôi chỉ chạy một lần, nên chưa đo được phương sai (số retry ở `fault=0.05` là 17 so với dự đoán 25). Thời gian chạy 1,5 s (`fault=0`) so với khoảng 70 s (`fault=0.2`) chỉ phản ánh backoff trên máy local. |
| Chấm bằng scorer so với đáp án có sẵn | Tôi không có đáp án nên `day24 validate` chỉ kiểm schema và trace, không kiểm nghiệp vụ; "đúng" ở đây là đúng theo cách tôi đọc 5 policy. Các lựa chọn không có trong policy là phỏng đoán có thể bị trừ điểm `semantic`: bên chịu trách nhiệm cho `payment_mismatch` (`platform`) và `duplicate_charge` (`payment_provider`), mã hành động và `reason_code`, `case_status` `no_action` kèm hành động thông báo cho `refund_pending`, và `entity_id` của dòng hoàn tiền (order, payment reference hoặc refund id). Confidence 0,95/0,90/0,4 là hằng số, chưa hiệu chỉnh. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- **AI**: Claude Code (model Claude Sonnet 5.5) trong ứng dụng Claude desktop. AI đọc đề, khảo sát dữ liệu qua các lời gọi MCP, viết `src/student_agent/workflow.py`, `ARCHITECTURE.md` và bản nháp báo cáo này, và chạy các lệnh `day24`. Số liệu trong báo cáo lấy từ `results/runs.csv`, `day24 simulate` và `outputs/` do chính code này sinh ra, không nhập tay. Tôi chịu trách nhiệm đọc lại và phải giải thích được từng dòng của `workflow.py`.
- **Tài liệu**: `README.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `RUBRIC.md`, `RULES.md`, `SUBMISSION.md`, `CHECKPOINTS.md`, các schema trong `contracts/`.
- **Người trao đổi**: không có.

## 6. Bonus (nếu làm)

Không làm bonus (MCP Apps, AG-UI) trong lần nộp này.

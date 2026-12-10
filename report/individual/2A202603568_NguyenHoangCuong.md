# Báo cáo Day 24 · Track 3 · Nguyễn Hoàng Cường · 2A202603568

Fork: https://github.com/olivercuongnguyen-ca/K5-L3A-Track3-Day24-NguyenHoangCuong-2A202603568-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit>

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi, mọi lời gọi thành công ngay lần đầu. Lần chạy `dev` gần nhất: 470 `requests`, 470 `server_calls`, 0 retry. |
| `fault=0.05` | ≈ 25 (khoảng 17–33) | 0 | Mỗi lời gọi lỗi 503 với xác suất p = 0,05, độc lập. Một request cần retry với xác suất p, cần retry lần hai với xác suất p², nên retry kỳ vọng = 470 × (p + p²) = 470 × 0,0525 ≈ 24,7. Request hết 3 lần thử (p³ = 0,000125) kỳ vọng 0,06 request, tức gần như chắc chắn 0 `failures`. |
| `fault=0.2` | ≈ 113 (khoảng 90–135) | 0 (nhưng ≈ 4 case bị hạ cấp) | Cùng công thức với p = 0,2: retry = 470 × (0,2 + 0,04) ≈ 113. Request hết 3 lần thử có xác suất p³ = 0,008, kỳ vọng 470 × 0,008 ≈ 3,8 → `failures` ≈ 4 (khoảng 1–8). `server_calls` ≈ `requests` + `retries` ≈ 583. `fallback_cases` của CLI vẫn bằng 0 vì agent dùng `try_call`: khi thiếu evidence, agent tự hạ cấp case về `insufficient_evidence` (confidence 0,2) và trace ghi `missing_tools`, chứ không raise `GatewayError`. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu sau khi chạy thí nghiệm>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>

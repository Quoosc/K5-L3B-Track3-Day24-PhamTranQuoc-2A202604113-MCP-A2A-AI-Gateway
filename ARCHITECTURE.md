# Architecture Record · Day 24 · Track 3

## 1. Luồng xử lý

```text
case-set + inputs → CLI → solve_case → Investigation.decide
                                      ├─ specialist → ResilientGateway → MCP
                                      │                         └─ audit do server ghi
                                      └─ render → verify → output
                       trace vòng đời + trace giao việc → traces/trace.jsonl
outputs + trace + audit được lọc theo ref → day24 package → submission.zip
```

CLI xác thực case-set, phát `case_received`, chạy từng case, kiểm schema trước khi ghi JSON và phát `case_finalized`. Bộ luật dùng nội dung khiếu nại để chọn miền kiểm tra. Mọi số tiền, ngày giao, trạng thái và trách nhiệm đều xuất phát từ evidence có phạm vi case và policy phù hợp.

## 2. Quyền và đầu ra của từng actor

| Actor | Input | Tool giới hạn trong workflow | Bàn giao |
|---|---|---|---|
| `coordinator` | Case, một order ID trong `referenced_order_ids`, lời khách | Điều phối gọi qua `Investigation.ask` theo bảng `TOOLS` | Chọn nhánh, ghép output và chuyển verifier |
| `order-agent` | Case ID, order ID | `get_order`, `get_order_items` | Trạng thái và mốc hẹn, item, seller, giá, freight và hạn bàn giao |
| `payment-agent` | Case ID, order ID đã xác nhận | `get_payments` | Capture, giá trị, authorization và payment reference |
| `shipment-agent` | Case ID, order ID đã xác nhận | `get_shipment` | Carrier, timestamp bàn giao, timestamp giao và shipment ID |
| `refund-agent` | Case ID, order ID đã xác nhận, yêu cầu tra tình trạng hoàn | `get_refunds` | Trạng thái, số tiền, hạn và refund ID của hồ sơ có sẵn |
| `policy-agent` | Case ID, topic của nhánh | `get_policy` | Quy tắc refund, thanh toán, giao hàng, SLA hoặc ưu tiên nguồn |
| `verifier` | Output nháp, quyết định và danh sách `Finding` | Kiểm nội bộ | PASS hoặc hạ xuống hồ sơ cần điều tra |

## 3. Giao tiếp nội bộ

Các actor là vai trò trong cùng tiến trình Python. Task mang `case_id`, tool và một đối số có scope gồm order ID hoặc topic. `Finding` giữ `case_id`, actor, tool, đối số đã kiểm, ref và payload. Dấu `found=false` là kết quả bàn giao xác nhận vắng entity. Mỗi yêu cầu hợp lệ phát `task_assigned`, `tool_result_consumed`, rồi `handoff` về coordinator. Handoff mang decision code, trạng thái sẵn có hoặc vắng nguồn và ref. Phát hiện cụ thể được chuyển trong đối tượng Python, giữ trace ở mức thao tác quan sát được.

Luồng tuần tự hoàn thành từng task rồi mới giao task tiếp theo. Các nhánh `decide` có số bước hữu hạn, giữ một scope trong mỗi `Investigation` và gọi mỗi cặp tool/đối số tối đa một lần. Lớp gateway giới hạn 60 giây mỗi attempt và tối đa 3 attempt cho lỗi tạm thời. Case có nhiều order chưa xác định được ưu tiên sẽ cần điều tra tiếp. Các miền nguồn hợp lệ và tham số được MCP áp scope ở phía server.

## 4. Vòng đời evidence

`EvidenceGateway.call` xác thực JSON Schema của envelope. `ask` so `domain` và định danh trả về với yêu cầu trước khi tạo `Finding` và phát `tool_result_consumed`. Mỗi quyết định dùng dữ liệu theo miền. Ví dụ một đơn giao trễ cần mốc hẹn từ order, timestamp từ shipment, mốc hạn bàn giao và freight từ items, cùng policy điều kiện bồi hoàn. Nếu mốc giao của carrier khác đơn, thêm policy `data_sources` để chứng minh cách chọn carrier. Ref xuất hiện trong claim, output và trace verifier. Server cấp ref và ghi audit gắn case, team, tool và run. `package` lọc audit theo ref được dùng trong output hoặc trace.

## 5. Xử lý lỗi

| Tín hiệu | Xử lý | Dấu vết |
|---|---|---|
| Timeout, 429, 503 `service unavailable, try again` | Gateway thử tối đa 3 attempt, backoff cơ sở 0,5 s, nhân đôi và jitter ±25%. Hết attempt thì CLI ghi fallback cho case và tiếp tục batch | `FALLBACK_TOOL_TRANSIENT` |
| Lỗi tool vĩnh viễn hoặc envelope sai schema | Sử dụng phân loại starter. `not_found` và `invalid_request` được cache âm, lỗi response được báo ngay. CLI ghi fallback | `FALLBACK_TOOL_NOT_FOUND`, `FALLBACK_TOOL_INVALID_REQUEST` hoặc `FALLBACK_TOOL_INVALID_RESPONSE` |
| Tool xác nhận `found=false` | Giữ ref, chuyển `needs_investigation` nếu thiếu nguồn bắt buộc | `*_ABSENT`, `NEEDS_EVIDENCE_...` |
| Xung đột timestamp giao | Tra `data_sources`, chọn carrier nếu policy xác nhận và ghi `data_conflicts`. Policy thiếu căn cứ thì hạ cấp | `APPLY_DATA_SOURCES` khi có quy tắc |
| Kết quả sai domain, sai entity hoặc không hỗ trợ claim | Dừng nhánh. Giữ các ref đã tiếp nhận hợp lệ rồi dùng `insufficient_evidence`. Lỗi lập trình bất ngờ được phát hiện ở entry point | `INVALID_SOURCE_SCOPE` hoặc `NEEDS_EVIDENCE_...` |
| Request trùng | Gateway lập idempotency key từ case, tool và args. Cache trong bộ nhớ hoặc dùng chung in-flight call. CLI dọn cache khi xong case | `cache_hits` trong số đo CLI |

## 6. Invariant của verifier

`verify` đối chiếu ref của claim với ledger của case, actor của tool và các tool bắt buộc theo loại kết luận. Đối chiếu entity với bản ghi đã lấy, refund line với order/payment/refund ID hợp lệ và tổng với số centavo của quyết định. Phải dùng BRL, mỗi refund line có tiền dương, `no_action` có 0 tiền hoàn, `action_required` có action, seller chịu trách nhiệm phải hiện diện trong `seller_ids` và action không lặp. Confidence 0,99 khi evidence trực tiếp xác nhận nhánh, 0,96 khi phải áp policy ưu tiên nguồn, và 0,2 khi thiếu căn cứ. Đây là mức tin cậy theo luật của bài lab. Lỗi invariant chuyển sang `needs_investigation`, 0 BRL, kèm quyết định cần xem lại. CLI kiểm schema và ID sau khi solver hoàn tất.

## 7. Tái lập

- Starter `8355a6de550d73faeb50fa14ad410922046a6b68`, `l3a / olist-v2`, schema `day24-l3a-output-v2`. Python 3.12 trong venv, MCP 2.3.0, httpx2 2.18.1, jsonschema 4.26.0 và AG-UI 1.0.0 theo các khoảng version trong `pyproject.toml`.
- Solver chạy bằng luật. CLI concurrency 1 case, một lời gọi logic tại một thời điểm, độ trễ tiêm 0 ms. Các lần chạy CLI dùng seed mặc định do hệ thống chọn cho lỗi tiêm và jitter. Vì seed và ref ngẫu nhiên nên chỉ tái lập điều kiện, số đo retry có thể dao động. SHA workflow trong CSV là SHA-256 12 ký tự của byte gốc `workflow.py`, phụ thuộc kiểu xuống dòng của working tree.
- Dựng dữ liệu bằng `scripts/download_data.ps1`, rồi `day24 validate-inputs`. Kiểm cơ chế offline bằng `day24 simulate`. Mỗi mức lỗi dùng tiến trình server mới, `day24 mcp-tools`, rồi `day24 run --note "fault=<mức>"`. Khởi động lại server mặc định, chạy `day24 run --note final`, `day24 validate`, `day24 package`, `day24 verify --mssv 2A202604113`. ZIP giới hạn 1 MiB mỗi tệp và 12 MiB tổng chưa nén.
- Demo MCP Apps đọc output và trace đã sinh. Demo AG-UI chạy lại solver qua gateway có quan sát, ghi `traces/agui-trace.jsonl`. Cả hai ứng dụng demo chạy loopback. Lượt nộp dùng trace do CLI quản lý.

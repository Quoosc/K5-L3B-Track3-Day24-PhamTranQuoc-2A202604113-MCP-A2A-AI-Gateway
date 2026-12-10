# Báo cáo Day 24 · Track 3 · Phạm Trấn Quốc · 2A202604113

K5 L3B · Bài cá nhân · Starter `l3a` / `olist-v2` / `day24-l3a-output-v2`.

[Fork cá nhân](https://github.com/Quoosc/K5-L3B-Track3-Day24-PhamTranQuoc-2A202604113-MCP-A2A-AI-Gateway)

## 0. Dự đoán (viết và commit trước thí nghiệm)

Dự đoán điểm cho một lượt 100 case tại mỗi mức lỗi, với cùng code và cấu hình.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Căn cứ |
|---|---:|---:|---|
| `fault=0` | 0 | 0 | Lượt `dev` với server không tiêm lỗi chạy 333 yêu cầu và không có lỗi gateway. |
| `fault=0.05` | 17 | 0 | Nếu từng attempt độc lập, kỳ vọng khoảng 17,5 retry và 0,04 tool cạn retry trên 333 yêu cầu. |
| `fault=0.2` | 79 | 3 | Nếu từng attempt độc lập, kỳ vọng 79,9 retry và 2,66 tool cạn retry trên 333 yêu cầu. Một vài case có thể dừng sớm, làm giảm nhẹ số yêu cầu và retry. |

`RetryPolicy.max_attempts=3` tính cả lần gọi đầu. Với xác suất tiêm lỗi (p) mỗi attempt, xác suất cần lần gọi lại thứ nhất là (p), xác suất cần lần gọi lại thứ hai là (p^2), xác suất cạn cả ba attempt là (p^3). `dev` có 0 cache hit vì solver hỏi mỗi cặp tool/tham số tối đa một lần trong case. Với cùng định tuyến, tôi kỳ vọng phần chênh giữa `server_calls` và `requests` đến từ retry. `fallback_cases` đếm case gặp `GatewayError` lên CLI. Case có evidence `found=false` vẫn có thể ra `insufficient_evidence` mà không tăng bộ đếm này.

**Commit dự đoán** `4e58a55ba119ce6ee29acc4acdb9bfe4ccbd16aa` lúc 19:06:57 ngày 10/12/2026 (UTC+7). Commit chỉ chứa báo cáo và đủ ba dự đoán. Lượt ghi `fault=0` vào CSV lúc 19:07:57 (UTC+7), sau commit đúng 60 giây.

Khi tiêm 0, dự đoán khớp với 0 retry và 0 fallback. Ở 0,05, đo 23 retry thay vì 17, lệch +6, còn số fallback đúng dự đoán 0. Random của server chọn độc lập theo mỗi attempt nên 17,5 là kỳ vọng trên nhiều lượt, còn 23 là số quan sát trong một lượt. Ở 0,2, đo 81 retry thay vì 79 (+2) và 4 fallback thay vì 3 (+1). Bốn chuỗi cạn budget làm 4 case dừng sớm. Số yêu cầu giảm từ 333 ở mức 0 xuống 329 ở mức 0,2 nhưng số retry vẫn cao hơn dự đoán vì nhiều attempt gặp 503 trong lần lấy mẫu này.

## 1. Thí nghiệm độ bền

Mỗi dòng là lượt CLI hoàn tất trên 100 case, chạy với tiến trình mock server mới và latency tiêm 0 ms. Các số sau lấy từ [runs.csv](../../results/runs.csv). `at` dùng UTC, `workflow_sha` là hash nội dung workflow do CLI ghi.

| `note` | `at` | `workflow_sha` | `requests` | `server_calls` | `cache_hits` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---:|---:|---:|---:|---:|---:|
| `fault=0` | 2026-12-10T12:07:57Z | `e341fff46c2f` | 333 | 333 | 0 | 0 | 0 | 0 |
| `fault=0.05` | 2026-12-10T12:08:16Z | `e341fff46c2f` | 333 | 356 | 0 | 23 | 0 | 0 |
| `fault=0.2` | 2026-12-10T12:09:09Z | `e341fff46c2f` | 329 | 410 | 0 | 81 | 4 | 4 |

- Ở 0,05, cả 23 attempt lỗi dẫn đến gọi lại và mọi yêu cầu hồi phục. Mỗi yêu cầu có tối đa 2 retry nên 12–23 yêu cầu logic được khôi phục sau lỗi. Chênh `server_calls − requests` là 356 − 333 = 23. Ở 0,2 chênh là 410 − 329 = 81. Cả ba mức đều có 0 cache hit và 0 in-flight join, nên trong các lượt này mỗi attempt gọi lại cộng thẳng vào chênh lệch.
- Ở 0,2, có 4 lần hết cả 3 attempt. Tám retry thuộc 4 yêu cầu thất bại. 73 retry còn lại thuộc 37–73 yêu cầu logic cuối cùng thành công. Console báo `L3A_MOCK_007`, `L3A_MOCK_056`, `L3A_MOCK_062` hết retry ở `get_order`, và `L3A_MOCK_069` hết retry ở `get_policy`. CLI ghi `insufficient_evidence`, 0 BRL và confidence 0,2 cho bốn case ở riêng lượt đo này. Bằng chứng vắng order của `L3A_MOCK_007` được kiểm lại vào lượt final không tiêm lỗi.
- Hai lượt `dev` dùng để kiểm schema và nhánh nghiệp vụ trước đo. Lượt thứ hai kiểm lại sau khi tách verdict cho số ngày trễ trong lời khách và sửa lỗi lint. Lần khởi động đầu ở mức 0 gặp kiểm tra readiness do tìm sai chuỗi log, nên chưa chạy CLI. Sau khi sửa kiểm tra bằng log session manager và discovery tool, mỗi mức chạy `day24 run` đúng một lần. Demo AG-UI chạy độc lập với lượt đo.

## 2. Naive so với resilient (`day24 simulate`)

Các số trong bảng được in bởi một lượt `day24 simulate` offline. Lượt này chạy từng kịch bản riêng, cùng số lỗi loại sẵn theo kịch bản.

| Kịch bản | Naive | Calls | Resilient | Calls | Retry | Dedup | LLM |
|---|---|---:|---|---:|---:|---:|---|
| `happy_path` | OK | 4 | OK | 4 | 0 | 0 | — |
| `transient_timeout` | CRASH | 2 | OK | 3 | 1 | 0 | — |
| `server_503_twice` | CRASH | 1 | OK | 4 | 2 | 0 | — |
| `hung_call` | OK | 2 | OK | 3 | 1 | 0 | — |
| `full_outage` | CRASH | 2 | FALLBACK | 4 | 2 | 0 | — |
| `not_found` | CRASH | 1 | FALLBACK | 1 | 0 | 0 | — |
| `bad_response` | CRASH | 2 | FALLBACK | 2 | 0 | 0 | — |
| `duplicate_calls` | OK | 5 | OK | 2 | 0 | 3 | — |
| `llm_primary_down` | CRASH | 1 | OK | 1 | 0 | 0 | `secondary` |
| `llm_bad_json` | CRASH | 1 | OK | 1 | 0 | 0 | `secondary` |
| `llm_all_down` | CRASH | 1 | FALLBACK | 1 | 0 | 0 | `rule_fallback` |

Trong `server_503_twice`, naive dừng sau 1 lời gọi. `ResilientGateway._call_with_retry` nhận diện 503 là `transient`, backoff rồi gọi lại đủ 2 lần. Attempt thứ ba của tool đầu thành công, tool tiếp theo chạy được, tổng cộng 4 lời gọi. Trong `duplicate_calls`, các request cùng `case_id/tool/args` chia sẻ cache hoặc future đang chạy qua `ResilientGateway.call`, giảm từ 5 xuống 2 server call và dedup 3 lần. Các kịch bản LLM dùng provider giả lập trong simulator. Solver nộp bài dùng luật.


## 3. Phân tích 3 case

Các ref trong mục này lấy từ [submission.zip](../../submission/submission.zip), lượt `final` lúc 2026-12-10T12:16:17Z với lỗi tiêm 0. Lượt này có **100 case, 333 yêu cầu, 333 server call, 0 retry, 0 lỗi gateway, 0 fallback CLI**, và 1.396 sự kiện trace. Có 9 case thiếu evidence do order vắng, 9 case bị bác bỏ vì có bằng chứng giao đúng hạn và 6 case có xung đột nguồn. Tôi đã đối chiếu lại 333 ref với audit cùng key và cùng run `run_69dee212011c`, khớp đúng case và `tool_result_consumed`. File ZIP nộp bài gồm 103 mục (khoảng 632 KiB chưa nén).

### 3.1 `L3A_MOCK_007` · thiếu đơn hàng

Khách nói đã trả tiền rồi mà chưa có tin tức về đơn. `order-agent` gọi `get_order` với order ID có trong input. Ref `ev_MOCK_9tN9j7UuOEtKFTpZ7zBiNq5nGPFfzaoO` ghi `found=false` và audit `not_found`. Không có bản ghi để đối chiếu khoản đã trừ hoặc tình trạng giao. Verifier ghi `NEEDS_EVIDENCE_ORDER_NOT_FOUND`. Output là `insufficient_evidence`, `needs_investigation`, confidence **0,20**, hoàn **0 BRL**. Đơn vắng khỏi nguồn là một quan sát có ref và không xác định được lời khách đúng hay sai.

Trong cùng lượt final, `L3A_MOCK_033` có dữ liệu bác bỏ lời khách nói trễ hơn 1 tuần. `order-agent` thấy ngày hẹn 23/05/2018 (`ev_MOCK_hvcHoRlcynzvAJYmSlI47qMkMRZvgE-e`) và `shipment-agent` thấy đã giao 18/05/2018 (`ev_MOCK_jVGw-hK4V4ujwWvAxYcKR6pEtPJUcJIk`). Giao sớm 5 ngày theo lịch nên kết luận `unsupported_claim`, confidence **0,99**, hoàn **0 BRL**.

### 3.2 `L3A_MOCK_021` · hai nguồn báo ngày giao khác nhau

Khách nói giao trễ 22 ngày và yêu cầu bồi hoàn. Các bản ghi sau có `result_hash` khớp bằng chứng đã đối chiếu qua MCP.

| Agent · tool | `evidence_ref` | Kết quả dùng trong quyết định |
|---|---|---|
| `order-agent` · `get_order` | `ev_MOCK__MmJWjklQgfMZk0yxC3g-hI9ZybUBj5W` | Hẹn giao 18/12/2017. Bản ghi đơn đánh dấu đã giao 08/01/2018 17:35:24. |
| `shipment-agent` · `get_shipment` | `ev_MOCK_ftSKZe0lAejhifpyLL2PZyh_ZIptR1Bk` | Loggi ghi giao 09/01/2018 19:35:24 và nhận hàng 29/11/2017 18:59:01. |
| `policy-agent` · `get_policy(data_sources)` | `ev_MOCK_hRWJmHSKyH_OYIybpo5UAMxWPE0JQeo5` | Ưu tiên carrier cho ngày giao. |
| `policy-agent` · `get_policy(late_delivery)` | `ev_MOCK_CskMUuCppRdUHEkJGPDqdDt0sjxGDYUn` | So ngày lịch để xác định trễ, so timestamp để phân trách nhiệm và hoàn freight. |
| `order-agent` · `get_order_items` | `ev_MOCK_6-_Gekzgdp5No6yxP7__nlj-R7aSv7qP` | Hạn bàn giao 04/12/2017 03:31:44, phí vận chuyển 14,10 BRL. |

Theo shipment, ngày giao 09/01/2018 muộn 22 ngày so với hẹn 18/12/2017. Nếu dùng order, chênh lệch là 21 ngày. Output ghi `delivered_at`, `sources=["order","shipment"]`, `selected_source="shipment"` và `PREFER_CARRIER_TRACKING`. Timestamp bàn giao thực tế sớm hơn hạn hơn 4 ngày (khoảng 4 ngày 8,5 giờ), nên kết luận `late_delivery_logistics`, `action_required`, bên chịu trách nhiệm `carrier_loggi`, hoàn **14,10 BRL** tiền vận chuyển. Confidence **0,96** phản ánh việc đã giải quyết chênh lệch nguồn bằng policy.

### 3.3 `L3A_MOCK_047` · đề xuất hoàn lại khi tài khoản đã đóng

Khách hỏi tiền hoàn cho đơn đã hủy đang ở đâu. `order-agent` xác nhận trạng thái hủy qua `get_order` với `ev_MOCK_8vZ72ArFbYT_jtbwClIITMBb8_arvhkq`. `refund-agent` gọi `get_refunds`, ref `ev_MOCK_3MV9iSBmEl7NX7a1hwGaLhlOxpqepD0C`, thấy refund `rf_8db69b37b0163805` đã `failed`, lý do `account_closed`, số tiền **517,64 BRL**. `policy-agent` lấy `refund_sla` qua `get_policy`, ref `ev_MOCK_Z5Z_u3YGpjUwyMRwfc3jZYeXxrngzdtJ`. Policy quy định xử lý hoàn thất bại bằng đề xuất hoàn lại toàn bộ. Output là `refund_failed`, `action_required`, confidence **0,99** cho chẩn đoán thất bại, action `REISSUE_REFUND` và trách nhiệm thuộc `payment_provider`.

Điểm chưa chắc là đích nhận mới của khoản hoàn. Bản ghi chỉ cho biết đích trước đã đóng. Trước khi thực thi hoàn trong hệ thống thật, cần xác minh phương thức hoàn với cổng thanh toán, dành trạng thái riêng cho đích chưa xác minh và dùng khóa idempotency khi thực hiện giao dịch. Với dữ liệu hiện tại, đầu ra chỉ là đề xuất theo policy mô phỏng.

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Olist 2016–2018 kết hợp tình huống do khóa học sinh | Các capture trùng và refund lỗi được tạo theo mẫu. Tỷ lệ 9 case refund lỗi trên 100 case final là cơ cấu của lab, chưa cho biết tần suất lỗi refund của Olist khi vận hành. |
| Lời khiếu nại sinh từ mẫu tiếng Anh | Regex phân miền theo từ khóa. Tin nhắn thật có thể nói về hoàn tiền và giao chậm trong cùng câu hoặc dùng đại từ ám chỉ đơn khác, làm rẽ sai nhánh nếu không làm rõ scope. |
| Gateway local, 503 ngẫu nhiên theo mức lỗi | Ở 0,05, lượt đo có 0 fallback trên 100 case. Nếu lỗi thực tế kéo dài theo cụm, 3 attempt có thể cùng rơi vào một đợt gián đoạn, nên 0/100 không dự báo tỷ lệ thành công khi vận hành. |
| Scorer đối chiếu bộ đáp án cố định | Schema, provenance và logic có thể kiểm cục bộ. Điểm chính thức còn phụ thuộc ràng buộc riêng của scorer và đánh giá Coach, chẳng hạn cách chấm đúng bên chịu trách nhiệm khi đơn thiếu seller. |

## 5. Ghi nhận hỗ trợ

Bài lab này được tôi thực hiện độc lập (solo). Trong quá trình làm, tôi dùng **Codex** làm công cụ hỗ trợ thực hiện một số tác vụ kỹ thuật như: gợi ý cấu trúc code cho solver/trace/verifier và phần bonus, hỗ trợ viết unit test, chạy các lệnh CLI thu thập số liệu và rà soát chính tả/trình bày. Toàn bộ việc đọc hiểu yêu cầu, định hướng thiết kế, lập dự đoán thí nghiệm, kiểm tra đối chiếu số liệu từ `runs.csv` và `submission.zip`, cũng như rà soát và chốt nội dung cuối cùng của báo cáo và `ARCHITECTURE.md` đều do tôi trực tiếp thực hiện và chịu trách nhiệm giải thích trước Coach.

Tài liệu đã dùng gồm [RULES](../../RULES.md), [RUBRIC](../../RUBRIC.md), [SUBMISSION](../../SUBMISSION.md), [CHECKPOINTS](../../CHECKPOINTS.md), [GUIDE](../../docs/GUIDE.md), [mock server](../../docs/mock-server.md), [resilience](../../docs/resilience.md), [scoring policy](../../contracts/scoring/scoring-policy-v2.json), [đề MCP Apps](../../docs/advanced/01-mcp-apps.md) và [đề AG-UI](../../docs/advanced/02-ag-ui.md). Phần giao thức tham khảo [MCP Apps](https://github.com/modelcontextprotocol/ext-apps) và [AG-UI](https://docs.ag-ui.com/introduction).

## 6. Bonus

### MCP Apps

[Hướng dẫn](../../advanced/mcp_apps/README.md). Chạy `python -m uvicorn advanced.mcp_apps.host:app --host 127.0.0.1 --port 8010`. Test in-process `python -m pytest -q advanced/mcp_apps` đạt **1 passed**. Host mở 3 hồ sơ `L3A_MOCK_001`, `L3A_MOCK_033`, `L3A_MOCK_021` và lưu đúng 1 cờ `CHECK_DATA_CONFLICT` cho `L3A_MOCK_021` sau thao tác lặp. Ảnh hiển thị hồ sơ và ref của lượt demo trước final. Mục 3 dùng ref từ ZIP final.

![MCP Apps hiển thị xung đột shipment, timeline và một cờ đã lưu sau khi mở 3 hồ sơ](../../advanced/mcp_apps/demo.png)

### AG-UI

[Hướng dẫn](../../advanced/agui/README.md). Chạy `day24 mock-server --fault-rate 0.05`, sau đó `python -m uvicorn advanced.agui.server:app --host 127.0.0.1 --port 8011`. `python -m pytest -q advanced/agui` đạt **2 passed**. Ảnh cho thấy `L3A_MOCK_021` hoàn tất 5 tool call với 1 retry thực tại `get_shipment`. Chat cùng thread trả lời 14,10 BRL từ output (ảnh chụp lại sau khi chỉnh phần hiển thị giao diện). Demo ghi trace riêng.

![AG-UI hiển thị get_shipment retry một lần, run hoàn tất và câu trả lời về khoản hoàn 14,10 BRL](../../advanced/agui/demo.png)

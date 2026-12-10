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

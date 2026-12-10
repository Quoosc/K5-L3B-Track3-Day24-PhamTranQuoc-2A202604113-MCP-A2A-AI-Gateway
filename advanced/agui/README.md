# AG-UI · Điều tra trực tiếp

Chạy solver thật qua MCP Evidence Gateway. Backend dùng `RunAgentInput` và `EventEncoder` của AG-UI. Trình duyệt đọc SSE bằng Fetch và áp JSON Patch lên timeline, status và output. Mỗi tool hiện kết quả và số retry của lời gọi đó. Chat tra kho kết quả cuối trong cùng `threadId`, lưu tối đa 128 thread trong bộ nhớ của tiến trình. Dữ liệu gửi sang UI chỉ gồm tóm tắt và ref, trace demo nằm ở `traces/agui-trace.jsonl`.

## Chạy demo

Từ gốc repo, trong venv có `pip install -e ".[dev,advanced]"`, bộ dữ liệu và `.env` của lab:

```sh
day24 mock-server --fault-rate 0.05
```

Trong terminal khác:

```sh
python -m uvicorn advanced.agui.server:app --host 127.0.0.1 --port 8011
```

Mở http://127.0.0.1:8011, chọn `L3A_MOCK_021`, bấm **Chạy điều tra**, rồi hỏi **Hoàn bao nhiêu?**. Lỗi được tiêm ngẫu nhiên. Có thể chạy lại trên giao diện để thấy một tool retry và run hoàn tất. Demo không dùng `day24 run`, nên số đo thí nghiệm trong CSV giữ nguyên.

## Test và ảnh demo

```sh
python -m pytest -q advanced/agui
```

Test kiểm thứ tự event, replay state với đủ sự kiện rubric, câu hỏi tiếp theo trong đúng thread, phân cách giữa các thread và terminal `RUN_ERROR` khi solver lỗi. Ảnh chụp run có retry từ server mức `0.05` và câu hỏi sau điều tra. [Ảnh demo](demo.png)


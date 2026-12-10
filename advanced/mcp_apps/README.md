# MCP Apps · Duyệt hồ sơ

`case-review` đọc kết quả và trace của `day24 run`. Màn hình có assessment, các dòng hoàn tiền, trách nhiệm, xung đột nguồn, timeline và actor tiêu thụ từng ref. Ref chỉ có trong output hiển thị **không liên kết**. `review_case` có cả nội dung text và structured content.

## Chạy demo

Từ gốc repo, trong venv có `pip install -e ".[dev,advanced]"` và đã chạy `day24 run`:

```sh
python -m uvicorn advanced.mcp_apps.host:app --host 127.0.0.1 --port 8010
```

Mở http://127.0.0.1:8010, chọn hồ sơ rồi bấm **Mở hồ sơ**. Để xem xung đột nguồn, mở `L3A_MOCK_021` và bấm **Đánh dấu hồ sơ** với mã `CHECK_DATA_CONFLICT`. Lặp cùng case và mã thì vẫn chỉ có một dòng ở `review/flags.jsonl`. Host local dùng MCP Client in-process để đọc resource và gọi tool, hiển thị resource trong iframe sandbox và bridge JSON-RPC bằng `postMessage`. Host kiểm nguồn message theo iframe và chỉ chuyển `flag_case` từ view cho hồ sơ đang mở.

Nếu dùng host MCP Apps khác hỗ trợ MCP stdio, cấu hình command `python -m advanced.mcp_apps.server` với working directory là gốc repo. Mã UI tự chứa và dùng MCP Apps stable `2026-01-26`. `flag_case` có visibility `["app"]`. Model có `list_cases`, `list_flagged` và có thể đọc text từ `review_case`. Chạy một tiến trình server cho mỗi kho cờ local để lock tuần tự hóa thao tác ghi.

## Test và ảnh demo

```sh
python -m pytest -q advanced/mcp_apps
```

Test client in-process kiểm discovery, MIME, text fallback, ref không liên kết, tham số sai và thao tác đánh dấu trùng đồng thời. Ảnh chụp host sau khi mở 3 case và đánh dấu `L3A_MOCK_021`. [Ảnh demo](demo.png)


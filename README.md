# VN Macro Terminal

Dashboard vĩ mô và Ma trận Truyền dẫn 14 ngành. Chạy bằng GitHub Actions và Pages trên repo public, với runner Linux tiêu chuẩn. Có thể bật Gemini Free Tier để sắp thứ tự tin.

## Lịch cập nhật

Ba slot mỗi ngày theo giờ Việt Nam gồm 07:37, 12:17 và 20:17. Workflow ghi slot theo lịch kích hoạt vào snapshot. GitHub có thể trì hoãn lượt chạy. Dùng `workflow_dispatch` để chạy bù.

## Dữ liệu và trạng thái phát hành

- Yahoo Finance, Vietcombank XML, FRED, U.S. Treasury, EIA và Fed H.10 cung cấp các quan sát thị trường. Treasury 2Y, 10Y và spread dùng ID riêng. Spread chỉ dùng cặp lợi suất cùng ngày. Giá Brent spot EIA và Brent futures có chuỗi riêng.
- Bản ghi giữ giá trị, ngày quan sát và lần tải thành công khi nguồn lỗi. Snapshot ghi riêng trạng thái thu thập và tuổi dữ liệu. Các rule engine nhận đầu vào đủ mới. Dữ liệu nhập tay giữ trong `data/manual_overrides.json`.
- `DEGRADED` trên dashboard nêu các nguồn hoặc đầu vào quan trọng đang suy giảm. Mỗi feed RSS có trạng thái riêng trong snapshot.
- Workflow kiểm tra snapshot khi đóng gói và đối chiếu manifest cùng checksum của tệp sau deploy.

## Cấu hình Gemini và thông báo

- **Repository variable** `GEMINI_MODEL` và **secret** `GEMINI_API_KEY` là tùy chọn. Dùng một model văn bản được xác nhận có quota Free Tier trong AI Studio của dự án chưa bật billing. Mỗi lần cache miss có tối đa một yêu cầu và thời hạn 12 giây. Python tạo mọi số liệu và gắn URL từ nguồn gốc. Bản tin theo quy tắc hoạt động khi Gemini bị tắt, hết quota hoặc gặp lỗi.
- `TELEGRAM_BOT_TOKEN` và `TELEGRAM_CHAT_ID` dùng cho thông báo tùy chọn. Workflow điền `DASHBOARD_URL` từ GitHub Pages.

## Kiểm tra cục bộ

```sh
python -m pip install -r requirements.txt pytest
python -m pytest -q
```

Để thử toàn bộ pipeline, chạy `fetch_macro_daily.py` trên bản sao dữ liệu với `NO_AI=1` và các biến Telegram để trống. Chạy `python scripts/pages_artifact.py build _site` từ gốc bản sao để kiểm tra artifact trong thư mục staging mới.

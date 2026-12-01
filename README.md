# VN Macro Terminal

Hệ thống Web Dashboard theo dõi Vĩ mô & Ma trận Truyền dẫn thị trường Việt Nam, vận hành 100% miễn phí trên **GitHub Actions + GitHub Pages**.

## Kiến trúc Pipeline 3 lớp (`fetch_macro_daily.py`)
1. **Lớp 1 — API định lượng trực tiếp:** `yfinance` (DXY, US10Y, Brent, Vàng, Ngô, Đồng) + Vietcombank XML chính thức (USD/VND).
2. **Lớp 2 — RSS chính thống & Google News RSS:** VnEconomy, CafeF, Vietstock, CNBC Economy + các cụm từ khóa chuyên biệt (OMO/NHNN, HRC/Quặng/Than cốc, Ure, Drewry WCI/BDI).
3. **Lớp 3 — AI Agent (`gemini-2.5-flash`):** Trích xuất chỉ số VN & hàng hóa công nghiệp (bật Google Search grounding + fallback RSS), lọc 8–10 tin vĩ mô trọng yếu giữ nguyên URL gốc, sinh tóm tắt điều hành (`daily_brief`), pha chu kỳ kinh tế (`cycle_phase`) và 6 điểm truyền dẫn (`matrix_inputs`).

## Lịch chạy tự động (Thứ 2 – Thứ 6, giờ Việt Nam)
- `07:30` sáng (`30 0 * * 1-5` UTC)
- `12:00` trưa (`0 5 * * 1-5` UTC)
- `16:00` chiều (`0 9 * * 1-5` UTC)

## Biến môi trường / GitHub Secrets
- `GEMINI_API_KEY` *(bắt buộc)*: API Key miễn phí từ Google AI Studio.
- `TELEGRAM_BOT_TOKEN` *(tùy chọn)*: Bot token để gửi tóm tắt nhanh qua Telegram.
- `TELEGRAM_CHAT_ID` *(tùy chọn)*: Chat ID nhận tin nhắn Telegram.
- `DASHBOARD_URL` *(tùy chọn)*: Link GitHub Pages gắn trong tin nhắn Telegram.

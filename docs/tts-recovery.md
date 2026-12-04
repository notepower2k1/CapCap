# Khôi phục tiến độ tạo giọng đọc

Các cải thiện này dùng luồng và giao diện hiện có, không thêm nút hay cài đặt mới.

## Khi chạy lại

- Giữ âm thanh đã tạo thành công khi nội dung, giọng đọc và các tham số trong khóa cache không đổi.
- Tạo lại các câu thiếu âm thanh, file WAV lỗi/bị cắt dở hoặc chỉ có im lặng.
- File im lặng thay thế câu TTS lỗi vẫn dùng cho luồng xử lý hiện tại, nhưng được đánh dấu `synthesis_succeeded: false` và không đưa vào cache thành công.
- Cache cũ chưa có cờ thành công vẫn được kiểm tra WAV trước khi sử dụng.
- Thử lại tác vụ chỉ xuất video trong hàng đợi vẫn giữ loại tác vụ `export`.

## Lưu tiến độ

Manifest TTS được ghi qua file tạm rồi thay thế nguyên tử, tránh làm hỏng bản đang có nếu ghi thất bại. Các kết quả đã thu nhận được lưu tối đa khoảng một lần mỗi giây trong lúc tổng hợp và lưu lần cuối khi hoàn tất/hủy có kiểm soát. Nếu ứng dụng bị dừng đột ngột, có thể phải tạo lại những câu chưa kịp ghi vào manifest.

Khi hủy, các yêu cầu chưa chạy được dừng; âm thanh hợp lệ vừa hoàn thành được giữ để lần sau dùng lại. Yêu cầu đang gửi tới dịch vụ có thể cần kết thúc trước khi worker dừng.

## CapCut TTS

- Tải âm thanh bằng GET thử lại thêm một lần nếu gặp timeout, mất kết nối hoặc HTTP 408/429/500/502/503/504, có kiểm tra hủy trong lúc chờ.
- Lần thử lại tải xuống không gửi lại yêu cầu tạo giọng.
- Khi một batch lỗi một phần, giữ các file đã tải/chuyển đổi thành công; cơ chế chia batch/thử lại chỉ xử lý phần còn thiếu.
- Giữ cơ chế báo lỗi giọng không hợp lệ và cơ chế fallback sẵn có; không thêm chuỗi tự chuyển engine hoặc tự thử lại yêu cầu ElevenLabs có tính phí.

Đây là khôi phục dựa trên cache khi người dùng chạy lại, chưa phải tự khởi động lại mọi bước sau mất điện.

## Kiểm chứng

`tests/test_tts_recovery.py` mô phỏng lỗi mạng, hủy tác vụ, cache cũ/hỏng và lỗi ghi manifest; không gọi API hoặc tạo chi phí TTS.

# Browser Bridge: giao diện kết nối nhưng worker không gửi prompt

Issue: https://github.com/notepower2k1/CapCap/issues/70

Hai log `capcap_logs_20261202_192354.txt` và `capcap_logs_20261202_193454.txt` đều ghi batch dịch đầu tiên thất bại sau khoảng 20 giây vì `Browser AI Extension is not connected`, trên cả ChatGPT và Gemini. Đây là thời gian chờ heartbeat trước khi enqueue prompt, không phải timeout chờ AI trả lời.

## Nguyên nhân và tái hiện

`BrowserBridgeServer.allow_reuse_address=True` bật SO_REUSEADDR trên Windows, cho phép hai tiến trình listen cùng cổng. Giao diện chính nhận heartbeat từ extension, nhưng worker có thể tạo thêm server với trạng thái heartbeat và hàng đợi riêng thay vì chuyển sang `RemoteBridgeClient`.

Đã tái hiện bằng hai tiến trình Python trên Windows: cùng cổng, bridge của tiến trình chính báo `extension_connected=true`, bridge của worker báo `false`. Cổng Remote API ngẫu nhiên như 51085 khác cổng Browser Bridge 18765 là thiết kế bình thường.

## Sửa

- Windows tắt reuse address và bật SO_EXCLUSIVEADDRUSE trước khi bind. Worker gặp cổng đã có bridge sẽ dùng RemoteBridgeClient; kiểm tra status trước khi chấp nhận một dịch vụ có sẵn trên cổng.
- Status bổ sung định danh dịch vụ và PID chủ bridge. Log ghi PID client, PID chủ, cổng và lỗi/phục hồi IPC; không in prompt.
- Gửi tác vụ IPC thất bại báo lỗi ngay, không chờ một task ID rỗng.
- Phân biệt lỗi kết nối worker tới bridge với mất heartbeat của extension trong thông báo fallback tiếng Việt.

## Kiểm tra

Kiểm tra tự động dùng server HTTP thật và tiến trình con riêng cho GPT/Gemini: worker phải là RemoteBridgeClient, nhìn thấy heartbeat của chủ bridge, gửi prompt tới hàng đợi của chủ và nhận lại kết quả qua HTTP mô phỏng extension. Kiểm tra thêm cổng không bind trùng, khởi động lại cùng cổng sau shutdown, cổng do dịch vụ khác sử dụng và hai loại lỗi kết nối.

Chưa thử lại trên máy KH hoặc gọi GPT/Gemini thật; kiểm tra này xác nhận đường giao tiếp đa tiến trình. Chưa commit hoặc build installer cho bản sửa này.

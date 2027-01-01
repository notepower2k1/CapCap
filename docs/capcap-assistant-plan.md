# CapCap Assistant — Kế hoạch và nghiệm thu

Trợ lý dành cho Supporter hướng dẫn sử dụng CapCap. Trợ lý chỉ mở hướng dẫn hoặc đưa người dùng tới vị trí được chọn. Người dùng tự quyết định việc chỉnh sửa dự án.

Ngày 26/12/2026, backend Assistant đã được triển khai trên Cloudflare Pages ở bản `fa5a9d37`, sau bản tối ưu D1 `2a89e48`. Assistant đang tắt để quản trị viên chủ động bật khi thử nghiệm. Mã desktop đang ở thư mục làm việc trên nhánh `test/capcap-assistant`.

## 1. Kho kiến thức

- [x] Lập chỉ mục BM25 trên máy từ 66 mục hướng dẫn và 31 tình huống, hỗ trợ tiếng Việt có dấu, không dấu, tiếng Anh và từ đồng nghĩa.
- [x] Tìm đúng mục Ngữ cảnh và Duyệt & chỉnh sửa khi người dùng hỏi cách gán nhiều giọng.
- [x] Xuất dữ liệu theo phiên bản để máy chủ tự lấy tài liệu từ các mã mục trợ giúp.

Khi cập nhật kho kiến thức, chạy từ thư mục CapCap và kiểm tra thay đổi JSON trong repo web.

```powershell
.\.venv\Scripts\python.exe scripts/export_assistant_catalog.py --output ..\CapCapLandingPage\server\assistant-catalog.json
```

## 2. Chat và lịch sử

- [x] Nút trò chuyện cạnh chuông trên cửa sổ biên tập và mục hỏi trợ lý trong menu luôn hiển thị và bật. Khi key chưa được xác thực, chưa còn hiệu lực hoặc thiếu mã hợp lệ, thao tác mở cổng quyền lợi Supporter trong `SupporterDialog` (không chặn, dùng chung tối đa một cửa sổ hiển thị), không tạo chat, lịch sử hay gọi AI. Key đã lưu nhưng offline/bận được hướng dẫn xác minh/làm mới thay vì mời mua lại.
- [x] `SupporterDialog` có danh sách quyền lợi gọn (Trợ lý CapCap, Early Access, hỗ trợ ưu tiên, bình chọn tính năng, thông báo phát hành/thông báo chung), nút trực tiếp tới trang tài khoản theo ngôn ngữ (`Trở thành Supporter`/`Become a Supporter`) và ô nhập key; nội dung cuộn được, chân trang có nút tài khoản luôn cố định và vừa màn hình 1366×768.
- [x] Hỗ trợ tạo, xem và xóa từng cuộc trò chuyện hoặc xóa toàn bộ lịch sử của key hiện tại. SQLite lưu ở `%LOCALAPPDATA%\CapCap\assistant\history.sqlite3` theo từng key.
- [x] Enter gửi, Shift+Enter xuống dòng. Giới hạn 500 ký tự mỗi câu hỏi và 30 lượt mỗi cuộc trò chuyện.
- [x] Hiển thị câu trả lời dần, báo lỗi và số lượt còn lại. Hộp thoại giải thích việc gửi nội dung tới AI trước khi dùng.

## 3. API và quyền sử dụng

- [x] Backend xác thực thiết bị, trạng thái key và phiên bản tài liệu. Mỗi key được gửi một yêu cầu tại một thời điểm.
- [x] Hạn mức mặc định 5 lượt/phút, 30 lượt/ngày và 300 lượt/tháng. Ngày và tháng tính theo giờ Việt Nam.
- [x] Chỉ gửi câu hỏi, tối đa 3 lượt trao đổi trước và các trích đoạn trợ giúp cần thiết đến nhà cung cấp. Giới hạn đầu ra 600 token. Không tự đính kèm nội dung dự án.
- [x] Kiểm thử luồng TokenHarbor qua phản hồi giả lập, gồm mất kết nối, lỗi, hết hạn mức và thu hồi key. D1 chỉ giữ số liệu sử dụng và cấu hình của Assistant.

## 4. Điều hướng

- [x] Kiểm tra mã trợ giúp với danh mục local, mở tab và đánh dấu vị trí khi có thể. Mở tài liệu khi không tìm được điều khiển.
- [x] Cho phép người dùng bấm nút mở trình chỉnh sửa nhân vật. Không chạy phân tích hoặc tạo giọng tự động.

## 5. Quản trị

- [x] Tab Trợ lý trên trang quản trị Việt và Anh. Cho phép bật/tắt, chọn model, hạ hạn mức và đặt đơn giá ước tính.
- [x] Hiển thị số yêu cầu, token và chi phí tháng theo từng key đã che. Key nhà cung cấp chỉ đặt trong bí mật của môi trường backend.

## 6. Nghiệm thu

- [x] Desktop đạt 83 kiểm thử và 42 kiểm thử con, gồm giao diện, tìm kiếm, SQLite, giao thức chat và hồi quy cửa sổ biên tập.
- [x] Backend đạt 95 kiểm thử. Kiểm tra web bằng Edge với chiều rộng 390 và 1440 px trên cả hai ngôn ngữ.
- [x] Kiểm thử kết nối HTTP nội bộ giữa Python và API JavaScript dùng SQLite tạm, thiết bị giả và phản hồi AI giả lập. Kiểm tra chuyển lượt, thu hồi key, chi phí và không lưu nội dung chat trên máy chủ.
- [ ] Đánh giá độ chính xác, thời gian phản hồi và chi phí với model thật khi được phép.

Nhật ký 26/12/2026: nút/mục Trợ lý luôn bật cho mọi trạng thái key; người chưa có key mở cổng Supporter có thông báo tiếng Việt/Anh, danh sách quyền lợi, nút trang tài khoản theo ngôn ngữ và ô nhập key mà không tạo chat/lịch sử hay gửi AI; key đã lưu nhưng offline/bận hiển thị hướng dẫn xác minh/làm mới. Kiểm thử offscreen PySide6: bộ Trợ lý (SQLite, tìm kiếm, giao thức, giao diện) và `test_supporter_client.py` cùng `test_help_system.py` đều đạt; chưa kiểm tra trên màn hình 1366×768 thật (chỉ kiểm tra giới hạn kích thước và cuộn trong Qt offscreen).
- [x] Đã áp dụng migration 0016, lưu secret TokenHarbor và triển khai backend. Kiểm tra trang quản trị và xác nhận hai API từ chối yêu cầu chưa xác thực. Giá trị `enabled` trên D1 sau khi triển khai là 0.

Backend hiện hỗ trợ một phiên bản tài liệu tại một thời điểm. Nếu phiên bản không khớp, người dùng vẫn có thể mở trợ giúp local bằng F1. Lịch sử SQLite lưu nội dung dạng văn bản trên máy nên cần tránh nhập thông tin nhạy cảm.

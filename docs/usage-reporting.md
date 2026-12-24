# Thống kê sử dụng desktop

Thống kê chạy nền, mặc định ON cho cấu hình mới, không tạo nút, mục thiết lập hay popup trong app và không cần đăng nhập. Giữ nguyên lựa chọn OFF và endpoint đã lưu trước đó. Endpoint mặc định hiện là API production `https://capcap-3al.pages.dev`, đã test thật với D1. Test local vẫn đặt riêng `http://127.0.0.1:4175` trong profile tách biệt, không gửi dữ liệu local cũ lên production.

App gửi mã bản cài đặt ngẫu nhiên, phiên bản, thời gian thao tác/xử lý, mã dự án đã băm và sự kiện xuất video thành công. Không gửi tên file, đường dẫn, lời thoại, phụ đề, âm thanh hay video. Quốc gia được API suy ra từ Cloudflare khi triển khai thật. Một bản cài đặt không đồng nghĩa một người hay một tài khoản.

Request dùng User-Agent `CapCap/<version>` để định danh đúng ứng dụng. Khi test production, User-Agent mặc định `Python-urllib` bị Cloudflare chặn mã 1010; không cần tắt bảo vệ Cloudflare hoặc giả User-Agent của trình duyệt.

Thao tác được lấy mẫu trên máy mỗi 30 giây, loại trừ lúc không có tương tác quá 60 giây; **không ping API theo nhịp này**. Thời gian xử lý được tính riêng. Mẫu hoạt động cùng ngày được gom thành một bản ghi trước khi gửi. Xuất thành công mới tăng Export Count; preview và lần xuất lỗi không tăng. Mỗi dự án chỉ tính một lần/ngày theo giờ Việt Nam.

App gửi tín hiệu mở phiên khi khởi động, rồi gom số liệu trên máy. Khi thoát, app lưu tín hiệu đóng và thử gửi nền, **không chờ API**, không thêm UI hay thông báo. Nếu process thoát trước khi gửi xong, hàng đợi được gửi ở lần mở sau. Một phiên bình thường chỉ có lượt gửi đầu/cuối, cộng thêm đăng ký lần đầu hoặc các lô backlog nếu có.

Online Now ước tính theo phiên đã mở nhưng chưa nhận tín hiệu đóng; phiên hết hạn sau 24 giờ. App crash/mất điện/chưa gửi được lúc tắt có thể còn hiện online. Phiên mở liên tục quá 24 giờ cũng hết hạn vì không ping định kỳ. Chấp nhận độ trễ này để ưu tiên trải nghiệm và quota.

Mất mạng: lưu hàng đợi tối đa 4.000 sự kiện trong sáu ngày, gửi nền theo lô tối đa 40 (tối đa năm lô mỗi lượt để giải phóng backlog). Chỉ xóa sự kiện đã được API xác nhận, chống đếm lặp qua event ID. Các process dùng chung credential bản cài đặt. Không có thao tác mạng trên UI thread; lỗi thống kê không làm hỏng workflow. Tắt chia sẻ sẽ ngừng thu thập/gửi; dữ liệu đã gửi không bị xóa tự động.

Khi offline, app giữ hàng đợi để thử lại ở lượt mở/đóng sau; không bật popup lỗi làm gián đoạn xử lý. Không có giao diện thống kê trong app; xem dữ liệu tại dashboard local. Dashboard tự làm mới mỗi 5 phút, dùng cache ngắn để giảm đọc D1; nút Làm mới chủ động lấy số liệu mới.

API dùng bảng tổng hợp theo bản cài/ngày và bộ đếm toàn thời gian. Biên nhận chống trùng giữ khoảng 8 ngày (dài hơn cửa sổ retry 7 ngày); bảng theo ngày giữ khoảng 90 ngày. Dọn dữ liệu chạy theo từng đợt giới hạn, nên thời gian giữ có thể dài hơn khi ít request. Các tổng số toàn thời gian không mất khi dọn. Vẫn có thể chạm quota Cloudflare nếu lượng dùng đủ lớn; chưa benchmark quota D1 production.

Thiết lập và queue nằm ở `%LOCALAPPDATA%/CapCap/usage`. Có thể tắt bằng `"enabled": false` trong `settings.json` rồi khởi động lại app; địa chỉ server lưu ở trường `endpoint`. Không đóng gói thư mục này hoặc copy credential sang máy khác.

## Chỉ số xuất video và engine ẩn danh

Sự kiện `export` thành công gửi thêm thời lượng video đã làm tròn (0–86400 giây), thời gian xuất, chế độ xuất (`subtitle`/`voice`/`both`), bộ mã hóa (`nvenc`/`qsv`/`amf`/`libx264`) và danh sách tính năng đã dùng (`blur`, `delogo`, `transform`, `layout`, `time_warp`, `lufs`). Lần xuất lỗi/hủy gửi `export_failed`/`export_canceled` với phân loại lỗi ngắn (`ffmpeg`/`disk`/`audio`/`other`), không gửi thông báo lỗi gốc hay tên/đường dẫn tệp. Sự kiện `engine` ghi nhận tên engine ẩn danh cho từng giai đoạn `asr`/`translate`/`tts`, chống trùng theo ngày cho cùng dự án; không gửi tên tệp, đường dẫn hay nội dung. Các trường mới là tùy chọn nên vẫn tương thích với client cũ.

## Test

Trong `D:/CodingTime/CapCapLandingPage` chạy `npm run test:desktop`, mở `http://127.0.0.1:4175/vi/admin/`. Đây là server loopback dùng API thật và SQLite, có admin local để test; không thay đổi đăng nhập production.

Trong CapCap chạy `.venv/Scripts/python.exe scripts/check_usage_integration.py`. Script dùng cấu hình riêng tại `temp/usage_integration/usage`, tạo video một giây rồi xuất bằng FFmpeg thật. Không đổi cấu hình hoặc project của người dùng. Sau đó chạy `node scripts/check-desktop-metrics.mjs` trong repository web để kiểm tra UI và CSV với dữ liệu thật.

## Test production đã thực hiện

`.venv/Scripts/python.exe scripts/check_usage_production.py` dùng profile UUID riêng trong `temp/usage_production/`, không đọc cookie/mật khẩu admin. Script gửi phiên mở qua HTTPS, xuất video một giây qua ExportWorkflow/FFmpeg thật, xác nhận chưa có request trong lúc render, rồi thử gửi phiên đóng và thống kê. D1 được kiểm tra qua Wrangler đã đăng nhập trong repository web liền kề; script xóa đúng installation ID do nó tạo và các event/rollup/project key liên quan trong `finally`.

Lượt kiểm tra thành công ghi nhận quốc gia VN, một project, một export, 30 giây hoạt động; ba request tổng cộng (đăng ký, mở phiên, đóng + số liệu). Đo riêng thao tác xếp hàng khi thoát khoảng 16 ms trên máy test; đây không phải benchmark cho mọi máy. Product UI không chờ phản hồi HTTP. Không dùng profile test này để đo số người dùng thật.

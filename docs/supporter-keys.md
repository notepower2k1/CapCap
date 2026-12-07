# Key Supporter

Người dùng mở **Supporter** ở chân cửa sổ launcher, nhập key do admin cấp và nhấn **Kích hoạt / đổi key**. Không cần đăng nhập Google trong app. Thời hạn mặc định 30 ngày, bắt đầu từ lần kích hoạt thành công đầu tiên; admin có thể cấp thời hạn khác.

Mỗi key chỉ kích hoạt một bản cài đặt. Máy khác nhập key đã dùng sẽ thấy **Key này đã được kích hoạt**. App lưu mã xác thực riêng để các lần mở sau không phải nhập lại key. Nếu mất mạng ngay sau khi gửi, nhập lại cùng key trên bản cài đặt đó để tiếp tục lần kích hoạt đang chờ.

Popup hiển thị trạng thái, hạn dùng, mã bản cài đặt và phần key đã che. **Làm mới** kiểm tra trạng thái mới nhất từ server. **Gỡ key** chỉ xóa dữ liệu xác thực trên máy, không trả lại lượt kích hoạt. Đổi máy hoặc mất dữ liệu kích hoạt cần admin cấp key thay thế; key cũ bị thu hồi, key thay thế giữ hạn còn lại.

Admin quản lý tại `/vi/admin/` → **Key Supporter** trong repo `CapCapLandingPage`: tạo, sửa, gia hạn, đặt hạn, tạm khóa/mở khóa, thu hồi và cấp lại. Có thể liên kết tài khoản Supporter/đơn đã duyệt hoặc cấp giveaway không cần tài khoản. Key đầy đủ chỉ hiện một lần lúc tạo; admin tự sao chép và gửi cho người nhận. Mỗi thay đổi có lịch sử và lý do.

## Lưu trữ và kiểm tra

- Mã bản cài đặt là UUID ngẫu nhiên, không phải dấu vân tay phần cứng; hiện tách biệt mã thống kê sử dụng ẩn danh.
- `%LOCALAPPDATA%/CapCap/supporter/activation.bin` được mã hóa bằng Windows DPAPI, không chứa key/mã xác thực dạng văn bản thuần. Sau kích hoạt, app bỏ key gốc và dùng mã xác thực thiết bị.
- Trạng thái đã lưu chỉ phục vụ hiển thị. Quyền online phải được server xác minh; lỗi mạng không ảnh hưởng quy trình xử lý video miễn phí.
- App kiểm tra nền khi launcher mở và khi nhấn Làm mới, không polling liên tục.
- API mặc định: `https://capcap-3al.pages.dev`. Cần áp migration `0007_supporter_keys.sql` và deploy backend mới trước khi dùng với server thật. Không đổi `AUTH_SECRET` tùy tiện vì sẽ làm mất hiệu lực mã xác thực đã cấp.
- Server trả quyền `early_access`, `updates`, `priority_support`, `feature_voting`. Đã nối `updates` với thông báo phiên bản mới và `priority_support` với gửi log hỗ trợ. Feature Voting vẫn thực hiện trên web.

## Thông báo phiên bản mới

Admin thêm bản phát hành trong dashboard → **Bản phát hành**, nhập phiên bản lớn hơn bản đang cài (ví dụ app `9.3.0`, bản mới `9.3.1`), nội dung thay đổi và link GitHub Releases. Dữ liệu kiểm tra được trả cùng lần xác minh key, không gọi GitHub API ở mỗi máy.

Khi key còn hạn và được xác minh online, launcher hiện thanh **Có phiên bản CapCap mới**, còn editor hiện nút **Cập nhật** nhỏ trên thanh đầu. Hai giao diện dùng chung một controller và kết quả, nên chuyển giữa launcher/editor không gọi API thêm. Nhấn để xem phiên bản và nội dung thay đổi; bản public có nút mở link tải. Bản Early Access chỉ hiện cho key có quyền tương ứng; chưa tích hợp tải file riêng tư bằng key, nên popup hướng dẫn liên hệ admin.

Không có popup tự bật, tải hoặc cài đặt tự động. Có thể ẩn thanh ở launcher trong phiên làm việc; nút trong editor vẫn còn để xem lại. Khi chưa kích hoạt, mất kết nối xác minh, key hết hạn/bị khóa/thu hồi thì không hiển thị thông báo mới. Sau khi admin sửa trạng thái hoặc đăng bản phát hành, nhấn **Làm mới** trong popup Supporter hoặc mở lại app để kiểm tra; không dùng polling hoặc thông báo push.

Phiên bản so theo thứ tự số (`9.3.10` mới hơn `9.3.9`), có hỗ trợ `-rc.1`. Server chỉ gửi bản mới hơn; không gửi key R2 riêng tư hay thông tin người nhận. Lỗi đọc danh sách phát hành không làm lỗi hoặc mất lần kích hoạt key vừa thành công.

## Gửi log hỗ trợ ưu tiên

Mở **Supporter → Gửi log hỗ trợ (Supporter)**, hoặc trong editor chọn **Thêm → Phản hồi → Hỗ trợ ưu tiên · gửi log (Supporter)**. Hai nút mặc định bị vô hiệu hóa; chỉ bật sau khi key được xác minh còn hiệu lực và có quyền hỗ trợ ưu tiên. Tooltip giải thích điều kiện khi chưa có quyền. Nhập tiêu đề, mô tả và thông tin liên hệ tùy chọn; xem/sửa log trước khi nhấn **Gửi log**. Không tự tải log lên khi gặp lỗi.

App lấy tối đa 128 KiB cuối của `temp/capcap_runtime.log` hoặc các log trong bộ nhớ nếu chưa có file. Mã xác thực nhận biết được và các secret đang cấu hình được che trước khi gửi; server che lại các mẫu nhận biết được. Người dùng vẫn có thể sửa log để loại bỏ nội dung riêng khác. Không gửi video, file project hoặc `.env`.

Mỗi lần gửi đều phải có mã xác thực thiết bị hợp lệ. Server kiểm tra key còn hạn, đúng bản cài đặt và có quyền `priority_support` **trước khi đọc nội dung log**, rồi kiểm tra lại trạng thái key khi ghi báo cáo. Key giả, hết hạn, bị khóa/thu hồi hoặc dùng sai máy bị từ chối dù sửa app để tự báo là Supporter. Key giveaway dùng được mà không cần tài khoản web.

Khi thành công, app hiện mã báo cáo. Nếu mất phản hồi, thử lại trong cùng popup với nội dung giữ nguyên sẽ dùng lại mã yêu cầu để tránh gửi trùng. Tối đa 5 báo cáo/key trong 24 giờ. Gửi diễn ra ở luồng nền, không chặn UI.

Admin mở dashboard → **Contact / Liên hệ** để xem mô tả, liên hệ, key đã che, bản cài đặt, phiên bản và log; có thể tải log và đổi trạng thái Mới / Đang xem xét / Đã xử lý. Log chỉ dành cho admin, không có link công khai. Chức năng này ghi vào hộp nhận trên dashboard, chưa gửi thông báo email cho admin.

Cần áp migration `0008_support_tickets.sql` và deploy API/web mới trước khi dùng trên server thật. Phản hồi thông thường từ web vẫn có luồng riêng; quyền key được bắt buộc cho endpoint gửi log ưu tiên từ app.

## Kiểm tra local

Trong process test, đặt `CAPCAP_SUPPORTER_API=http://127.0.0.1:<port>` và `CAPCAP_SUPPORTER_DIR=<thư mục tạm>` để không dùng trạng thái thật. Chỉ loopback được phép dùng HTTP. Không đưa thư mục thử, key hay mã xác thực vào Git.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_supporter_client.py -v
```

Các kiểm thử bao gồm dữ liệu DPAPI thật trên Windows, retry khi mất phản hồi, giữ kích hoạt cũ nếu đổi key lỗi, không chuyển mã xác thực theo HTTP redirect và thao tác nền không chặn GUI. Backend có kiểm thử riêng cho hai máy tranh cùng một lượt kích hoạt, vòng đời key, quyền admin và liên kết tài khoản.

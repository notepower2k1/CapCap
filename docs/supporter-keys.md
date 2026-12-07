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
- Bản này cung cấp kích hoạt, quản lý và trả quyền `early_access`, `updates`, `priority_support`, `feature_voting`. Việc dùng từng quyền trong tính năng tương ứng của app là bước tiếp theo.

## Kiểm tra local

Trong process test, đặt `CAPCAP_SUPPORTER_API=http://127.0.0.1:<port>` và `CAPCAP_SUPPORTER_DIR=<thư mục tạm>` để không dùng trạng thái thật. Chỉ loopback được phép dùng HTTP. Không đưa thư mục thử, key hay mã xác thực vào Git.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_supporter_client.py -v
```

Các kiểm thử bao gồm dữ liệu DPAPI thật trên Windows, retry khi mất phản hồi, giữ kích hoạt cũ nếu đổi key lỗi, không chuyển mã xác thực theo HTTP redirect và thao tác nền không chặn GUI. Backend có kiểm thử riêng cho hai máy tranh cùng một lượt kích hoạt, vòng đời key, quyền admin và liên kết tài khoản.

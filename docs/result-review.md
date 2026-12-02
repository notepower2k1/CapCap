# Đánh giá kết quả

Chạy thủ công từ tab **Đánh giá kết quả**. Nhận xét chỉ để tham khảo, không chặn xuất và không tự sửa nội dung/thời gian của project.

## Danh sách và mức độ

- Mỗi câu hoặc layer chỉ có một hàng. Các vấn đề về chữ, thời gian và giọng của cùng một câu nằm trong phần chi tiết. Phụ đề chính và phụ được giữ riêng.
- **Cần xem lại** được xếp trước: thời gian không hợp lệ, nội dung rỗng, tốc độ đọc vượt nhiều so với ngưỡng gợi ý, giọng chồng lên câu sau hoặc vượt cuối timeline, tài nguyên không đọc được và layer nằm ngoài canvas.
- **Gợi ý**: câu hiển thị ngắn, tốc độ đọc hơi cao, nhiều dòng, giọng vượt ô thời gian nhưng chưa chồng câu sau, tốc độ phát giọng cao, v.v.
- Có thể lọc kết hợp theo nhóm và mức độ. Một hàng chứa cả phụ đề và giọng vẫn xuất hiện ở cả hai bộ lọc. **Đến vị trí** giữ điều hướng tới câu/layer và cuộn timeline.

## Cách tính

Giọng dùng cùng hàm `app/voice_timing_status.py` với timeline: metadata audio, phần đã kéo dài video, chế độ đồng bộ và ngưỡng vượt 0,05 giây. Snapshot lấy trạng thái trực tiếp từ layer timeline thay vì chỉ đọc cache trong danh sách câu. Giọng đã mute được bỏ qua. Các câu chia nhỏ dùng chung một nhóm TTS không bị báo chồng giọng với chính nhóm đó.

Chữ được đo bằng font, cỡ chữ, tỷ lệ font, chế độ một dòng và kích thước canvas của export. Phép đo dùng cùng font metrics và cách ước tính xuống dòng của phần nền ASS; hiệu chỉnh font bằng một mẫu libass nhỏ được cache theo style. Không dùng giới hạn cố định 52 ký tự/dòng. Đây vẫn là phép ước tính bố cục, không render lại từng câu của toàn bộ video; font thay thế hoặc cách ngắt dòng đặc biệt của libass có thể tạo khác biệt.

Phép đo chạy trong worker khi bấm đánh giá; việc phát video không kích hoạt đánh giá. Chỉnh nội dung, kiểu chữ hoặc timing chỉ đánh dấu kết quả cũ cần chạy lại. Riêng khi áp dụng đề xuất rút gọn bằng AI, ứng dụng tự đánh giá lại và cập nhật số lượng, danh sách chi tiết cùng cache; Hoàn tác/Làm lại thao tác rút gọn cũng cập nhật lại. Giọng đọc đã đổi lời vẫn được đánh dấu cần tạo lại. Cache đánh giá dùng schema version 2; kết quả version trước cần được tạo lại.

## Rút gọn bằng AI

Giữ Ctrl/Shift để chọn một hoặc nhiều câu trong bảng, rồi nhấn **Rút gọn bằng AI**. Chỉ các câu chưa khóa có nhận xét chữ dài, chữ vượt vùng hiển thị, tốc độ đọc cao hoặc giọng vượt thời lượng mới được đưa vào cửa sổ so sánh.

Nhấn **Tạo đề xuất** mới gửi yêu cầu tới dịch vụ AI đang chọn trong Cài đặt. Gửi các câu đã chọn, thời lượng, nhãn người nói, lời thoại lân cận và ngữ cảnh/xưng hô đã lưu; không tự phân tích lại hoặc cập nhật các quy tắc này. Mỗi lượt tối đa 20 câu, có giới hạn kích thước dữ liệu mỗi batch. Không fallback sang Google Translate cho tác vụ rút gọn.

GPT/Gemini dùng một phiên hội thoại tạm thời cho các batch của một lần tạo đề xuất. Chỉ lượt đầu cần mở chat mới; các lượt tiếp theo dùng cơ chế xác minh và tái sử dụng hội thoại của extension, tránh refresh giữa các lượt. Prompt hướng dẫn và ngữ cảnh/xưng hô đã lưu nằm trong phần dùng chung, chỉ gửi AI ở lượt đầu của hội thoại đã xác minh. Mỗi batch tiếp theo gửi các câu mới kèm hợp đồng JSON/ID ngắn. Nếu hội thoại bị mất, extension gửi lại đầy đủ phần hướng dẫn để khôi phục. Với API không lưu hội thoại, mỗi yêu cầu vẫn nhận đủ hướng dẫn/ngữ cảnh. Luồng tóm tắt/recap giữ cách tạo chat riêng hiện có.

Đề xuất được chuyển về giao diện ngay sau từng batch hoàn thành. Nếu một lượt sau lỗi, các đề xuất đã nhận vẫn được giữ để duyệt/áp dụng; **Thử lại phần còn thiếu** chỉ gửi các câu chưa có đề xuất. Project chỉ đổi khi nhấn Áp dụng.

Kết quả chỉ chứa ID và nội dung đề xuất, được kiểm tra đủ câu, không trùng ID, không rỗng và không dài hơn bản hiện tại. Phản hồi sai định dạng thử lại một lần. AI có thể giữ nguyên câu nếu không thể rút gọn an toàn; người dùng vẫn cần duyệt ý nghĩa và xưng hô trong phần trước/sau.

**Áp dụng các đề xuất đã chọn** chỉ sửa nội dung của những câu được tích, giữ thời gian hiển thị và speaker. Phụ đề phụ độc lập với giọng chính. Sửa phụ đề chính đánh dấu câu/nhóm TTS liên quan cần tạo lại, không tự tạo giọng hay sửa audio đang có. Cả lần áp dụng là một thao tác Hoàn tác/Làm lại. Chế độ một dòng lưu các câu đang hiển thị thành câu đã chỉnh để giữ timing và nội dung khi mở lại project.

Nếu project, câu, ngữ cảnh hoặc nhãn speaker đổi trong lúc chờ thì đề xuất cũ không được áp dụng. Hủy hoặc đóng cửa sổ bỏ qua phản hồi đang chờ. Hoàn tác/Làm lại không ghi đè những chỉnh sửa hoặc kết quả tạo giọng mới hơn; các thay đổi cache do xem trước không cản trở hoàn tác.

Chưa gọi dịch vụ AI thật trong bộ kiểm tra này; API được giả lập để xác nhận hợp đồng dữ liệu, thao tác duyệt, ghi project và lịch sử chỉnh sửa.

## Kiểm tra hồi quy

Kiểm tra chữ dài nhưng vừa khung, khung hẹp/cỡ chữ lớn, chế độ một dòng; đối chiếu trạng thái giọng với timeline, các câu cùng nhóm TTS, giọng đã khớp và ưu tiên timeline. Kiểm tra gộp hàng, bộ lọc kết hợp, cache/stale, giữ nguyên style chính/phụ sau đánh giá và điều hướng tới câu.

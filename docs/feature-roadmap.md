# Feature Roadmap — CapCap

Kế hoạch phát triển tính năng cho CapCap. Danh sách tính năng và mô tả từng tính năng đối chiếu tại [`chuc-nang-capcap.md`](chuc-nang-capcap.md).

## Quy tắc đánh dấu

- Mỗi mục là một dòng `- [ ]` (checkbox) kèm **kết quả mong muốn** dễ kiểm tra.
- Chỉ đánh dấu `- [x]` **sau khi kiểm thử đạt tiêu chí nghiệm thu**; ghi nhật ký kết quả vào mục **Nhật ký** tương ứng cuối mỗi giai đoạn (ngày kiểm thử, môi trường, kết quả, phần còn thiếu/giới hạn chưa kiểm tra được).
- Chưa gán version hay hạn hoàn thành.

---

## Giai đoạn 1 — Cải thiện trải nghiệm sử dụng (6)

- [ ] **Phím tắt duyệt sửa nhanh** — Dùng bàn phím di chuyển khung hiện hành, chọn/sửa câu phụ đề và gọi lệnh thường dùng mà không cần chạm chuột; kiểm tra bằng cách thao tác một ca sửa hoàn chỉnh chỉ bằng phím tắt.
- [ ] **Khóa câu phụ đề chống ghi đè** — Câu đã khóa không bị thay đổi khi cập nhật lại, thao tác hàng loạt hoặc chỉnh sửa câu lân cận; kiểm tra bằng cách khóa một câu rồi thực hiện các thao tác ghi đè và xác nhận nội dung câu giữ nguyên.
- [ ] **Nâng cấp chuẩn hóa phát âm tiếng Việt hiện có** — Quy tắc chuẩn hóa phát âm (viết tắt, số, từ mượn…) xử lý đúng hơn các trường hợp hiện sai; kiểm tra bằng bộ mẫu câu đối chiếu đầu vào/đầu ra trước và sau khi nâng cấp.
- [ ] **Sao chép thuộc tính layer** — Sao chép định dạng/nội dung của một layer rồi dán vào layer khác; kiểm tra bằng cách dán các thuộc tính sang layer đích và xác nhận đúng từng thuộc tính đã chọn.
- [ ] **Áp dụng cấu hình hàng loạt** — Chọn nhiều item rồi áp dụng một cấu hình (font, kích thước, màu, hiệu ứng…) một lượt; kiểm tra bằng cách áp dụng cấu hình cho nhiều item và xác nhận toàn bộ item phản ánh đúng cấu hình.
- [ ] **Xuất kịch bản song ngữ kèm tên nhân vật** — File kịch bản xuất ra gồm hai ngôn ngữ và gán đúng tên nhân vật cho từng dòng; kiểm tra bằng cách xuất một dự án mẫu và rà soát từng dòng về nội dung, ngôn ngữ và tên nhân vật.

### Nhật ký — Giai đoạn 1

| Ngày | Mục | Kết quả kiểm thử | Còn thiếu / giới hạn |
|------|-----|------------------|----------------------|
|      |     |                  |                      |

---

## Giai đoạn 2 — Tự động hóa quy trình (5)

- [ ] **Workflow Profile dùng chung Quality và Performance** — Một profile lưu cấu hình chất lượng (Quality) và hiệu năng (Performance) có thể chọn để chạy; kiểm tra bằng cách tạo profile, chạy ở cả hai chế độ và xác nhận cấu hình được áp dụng đúng mỗi chế độ.
- [ ] **Nhập URL bằng yt-dlp tận dụng CC hợp lệ** — Khi nhập từ URL, các phụ đề CC hợp lệ được dùng thẳng, bỏ qua bước STT/OCR; kiểm tra bằng cách nhập một URL có CC và xác nhận không kích hoạt STT/OCR, danh sách phụ đề khớp CC.
- [ ] **Watch Folder gắn profile** — Thư mục được theo dõi chạy tự động theo profile đã gắn khi có file mới; kiểm tra bằng cách thả file vào thư mục, chờ xử lý và xác nhận đầu ra dùng đúng profile.
- [ ] **Hậu tác vụ hàng đợi** — Nhiều tác vụ xếp hàng và chạy nối tiếp tự động (nhập, STT/OCR, xuất…) không cần thao tác thủ công từng bước; kiểm tra bằng cách xếp một hàng đợi nhiều tác vụ và xác nhận chạy đúng thứ tự, đầy đủ.
- [ ] **Chạy lại trong vùng timeline đã chọn** — Chọn một vùng trên timeline và chạy lại quy trình chỉ trong vùng đó, ảnh hưởng đúng phần được chọn; kiểm tra bằng cách đánh dấu vùng, chạy lại và xác nhận ngoài vùng không đổi.

### Nhật ký — Giai đoạn 2

| Ngày | Mục | Kết quả kiểm thử | Còn thiếu / giới hạn |
|------|-----|------------------|----------------------|
|      |     |                  |                      |

---

## Giai đoạn 3 — Nâng cao chất lượng đầu ra (6)

- [ ] **Cân bằng âm lượng TTS** — Các đoạn TTS trong dự án có âm lượng đồng đều, không lệch giọng/câu; kiểm tra bằng cách phát hoặc đo mức âm lượng các đoạn TTS và xác nhận chênh lệch trong ngưỡng chấp nhận.
- [ ] **Chuẩn hóa LUFS đầu ra** — File xuất ra đạt mức âm lượng chuẩn (LUFS) đã định sẵn; kiểm tra bằng công cụ đo LUFS trên file xuất và xác nhận trong khoảng mục tiêu.
- [ ] **Audio Ducking** — Nhạc nền tự hạ xuống khi có lời thoại và trở lại bình thường khi hết thoại; kiểm tra bằng ca có nhạc nền + thoại và nghe/đo sự thay đổi mức âm đúng thời điểm.
- [ ] **Auto-Split Export tránh cắt lời và tăng Part** — Xuất tự động chia đoạn (Part) không cắt giữa lời thoại và có cơ chế tăng Part khi cần; kiểm tra bằng cách xuất dự án dài và rà soát ranh giới các Part không làm mất chữ/ngắt giữa từ.
- [ ] **Quét từ nhạy cảm** — Tự động phát hiện và đánh dấu từ ngữ nhạy cảm trong phụ đề/kịch bản; kiểm tra bằng bộ từ mẫu và xác nhận các từ đó được liệt kê/đánh dấu đầy đủ.
- [ ] **Smart Subtitle Layout** — Vị trí phụ đề tự tránh che mặt/điểm quan trọng của hình; kiểm tra bằng vài đoạn video có nhân vật di chuyển và xác nhận phụ đề luôn đọc rõ, không che vùng cần thấy.

### Nhật ký — Giai đoạn 3

| Ngày | Mục | Kết quả kiểm thử | Còn thiếu / giới hạn |
|------|-----|------------------|----------------------|
|      |     |                  |                      |

---

## Giai đoạn 4 — Quản lý và mở rộng (6)

- [ ] **System Doctor** — Kiểm tra và báo trạng thái môi trường (debug, plugin, môi trường chạy) và gợi ý khắc phục sự cố; kiểm tra bằng cách chạy kiểm tra trên môi trường có vấn đề giả lập và xác nhận chẩn đoán đúng + hướng dẫn xử lý.
- [ ] **Dọn cache theo dung lượng** — Dọn cache dựa trên dung lượng/thời gian khi vượt ngưỡng, giữ cache đang dùng; kiểm tra bằng cách tạo cache vượt ngưỡng và xác nhận dung lượng giảm, file đang dùng không bị xóa.
- [ ] **Project Snapshot** — Lưu trạng thái dự án (timeline, cấu hình, tài sản) để quay lại khi cần; kiểm tra bằng cách tạo snapshot, thay đổi dự án rồi khôi phục và xác nhận trạng thái khớp thời điểm lưu.
- [ ] **Audio-only** — Làm việc với nguồn chỉ có âm thanh (không cần video) cho toàn bộ quy trình; kiểm tra bằng cách nạp file âm thanh và chạy nhập, STT và xuất kết quả đầy đủ.
- [ ] **Một nguồn nhiều ngôn ngữ tái dùng kết quả nguồn** — Từ một nguồn đã xử lý, tạo nhiều ngôn ngữ tái dùng kết quả nguồn (timeline, TTS…) không xử lý lại; kiểm tra bằng cách tạo hai ngôn ngữ từ cùng nguồn và xác nhận kết quả chung dùng chung, chỉ phần ngôn ngữ khác biệt được tạo mới.
- [ ] **Ước lượng chi phí API** — Hiển thị ước lượng chi phí dịch vụ AI trước khi chạy; kiểm tra bằng cách ước tính một dự án mẫu và so sánh với chi phí thực tế sau khi chạy trong sai số chấp nhận.

### Nhật ký — Giai đoạn 4

| Ngày | Mục | Kết quả kiểm thử | Còn thiếu / giới hạn |
|------|-----|------------------|----------------------|
|      |     |                  |                      |

---

## Ưu tiên đề xuất cho bản tới

Các nhóm ưu tiên đề xuất triển khai cho bản phát hành tiếp theo (không phải checkbox):

1. **Workflow Profile** (Giai đoạn 2) — Nền tảng cho tự động hóa, tác động rộng trong toàn quy trình.
2. **Auto-Split Export** (Giai đoạn 3) — Ảnh hưởng trực tiếp chất lượng đầu ra cho video dài.
3. **Cân bằng âm lượng TTS + Audio Ducking** (Giai đoạn 3) — Nâng chất lượng âm thanh tổng thể, thường đi kèm nhau.
4. **Khóa câu phụ đề + Phím tắt duyệt sửa nhanh** (Giai đoạn 1) — Cải thiện trải nghiệm chỉnh sửa hằng ngày, giảm rủi ro ghi đè.
5. **System Doctor + Dọn cache theo dung lượng** (Giai đoạn 4) — Ổn định và chủ động phòng sự cố môi trường.
# Lộ trình nâng cấp trình biên tập video CapCap

Ưu tiên hiện tại là chỉnh sửa đơn giản một video với tùy chọn bản địa hóa. Dùng tiếp PySide6, libmpv và FFmpeg. Bước tiếp theo là **Giai đoạn 2**.

## Bảng trạng thái

| Giai đoạn | Nội dung chính | Phụ thuộc | Trạng thái |
| --- | --- | --- | --- |
| 1a | Kế hoạch render V1/A1 dùng chung và hạ tầng tốc độ | Nền hiện có | Hoàn tất (`[x]`) |
| 1b | Cache đoạn tái sử dụng có giới hạn theo dự án | 1a | Hoàn tất (`[x]`) |
| 1c | Chỉnh sửa một video không cần phụ đề hoặc dịch thuật | 1a, 1b | Hoàn tất (`[x]`) |
| 2 | Đa nguồn, định danh clip và đồng hồ chung | 1a, 1b | Chưa làm (`[ ]`) |
| 3 | Trim hai đầu, sao chép, nhân bản, ripple delete, khóa, undo | 1a, 2 | Chưa làm (`[ ]`) |
| 4 | Biến đổi riêng từng clip, tốc độ, đóng băng, thư viện | 2, 3 | Chưa làm (`[ ]`) |
| 5 | PiP tách riêng, chuyển cảnh, keyframe và ghép lớp GPU | 4 | Chưa làm (`[ ]`) |
| 6 | Đồng nhất preview/export, tăng tốc và dự phòng | 1b–5 | Chưa làm (`[ ]`) |

## Hiện trạng mã nguồn

Đã có và cần giữ ổn định
- V1 hỗ trợ cắt khung, xoay, lật, zoom và pan toàn video (`app/video_transform.py`, `docs/video-layout.md`)
- Logo hỗ trợ một phần motion và keyframe (`app/layers/logo_motion.py`)
- Fit Voice toàn cục (`video_time_warps`) và ghép mở đầu, kết thúc, trailer, recap kèm chuyển cảnh (`docs/video-sequence-plan.md`)
- `mpv EDL` phát trực tiếp khi backend `mpv`, native audio hoạt động và V1/A1 cùng tốc độ 1, tự chuyển proxy FFmpeg khi A1 hoặc V1 có tốc độ khác 1
- FFmpeg proxy và export hiện dựa trên 1 nguồn gốc, native audio có dự phòng khi lỗi
- Tách, nối liền mạch, xóa chừa trống có xác nhận, liên kết V1/A1, ripple move kéo sang phải, khóa track/layer, hoàn tác/làm lại và xuất draft CapCut

Cần làm mới
- Biên tập riêng theo từng clip (biến đổi, tốc độ, freeze, giao diện chỉnh tốc độ), đa nguồn, trim hai đầu, sao chép, nhân bản, ripple delete, thư viện chèn/thay thế, PiP tách riêng, chuyển cảnh và keyframe giữa clip

## Các giai đoạn

### 1a. Kế hoạch render V1/A1 dùng chung
Chỉ bổ sung hạ tầng tốc độ, chưa thêm điều khiển tốc độ trên giao diện.
- [x] Dùng `app/services/render_plan.py` thống nhất ánh xạ V1/A1 cho preview, proxy, export, thumbnail/waveform theo viewport và CapCut draft
- [x] Dự án cũ thiếu trường tốc độ tự hiểu là 1, dự phòng sang proxy FFmpeg khi phát trực tiếp không khả dụng hoặc tốc độ clip A1/V1 khác 1

### 1b. Cache đoạn tái sử dụng có giới hạn
- [x] `app/services/source_segment_cache.py` lưu cục bộ tối đa 256 đoạn hoặc 512 MiB mỗi dự án sau khi dọn, chỉ áp dụng cho đoạn tạo mới, không bao gồm toàn bộ dự án hoặc tệp xuất cuối
- [x] Kiểm thử tái sử dụng đoạn không đổi, dọn tệp vượt ngưỡng và hủy rồi chạy lại không hỏng tệp

### 1c. Chỉnh sửa một video không cần STT, dịch, TTS hay SRT
Trong trình chỉnh sửa desktop thông thường, quy tắc hàng đợi xử lý hiện có được giữ nguyên.
- [x] Quy trình sử dụng ngắn gọn từ chọn video nguồn hợp lệ, tùy chỉnh tỷ lệ khung, lớp phủ, nhạc nền hoặc cắt ghép rồi xem nhanh 5 giây hoặc xuất MP4 mà không cần STT, dịch, TTS hay SRT
- [x] Âm thanh gốc theo mức âm lượng và tắt tiếng của A1, tôn trọng nguồn im lặng và giữ nguyên cài đặt song ngữ đã lưu khi ghi đè xuất không phụ đề
- Ví dụ nghiệm thu với các kịch bản mặc định mới đổi tỷ lệ 9:16 giữ âm 440 Hz, trộn nhạc 1200 Hz giữ cả hai âm, nguồn im lặng vẫn xuất im lặng và tách V1 rồi xuất không cần SRT rỗng

### 2. Đa nguồn, định danh clip và đồng hồ chung *(bước tiếp theo, chưa bắt đầu)*
- [ ] Gắn định danh nguồn media cho từng clip thay vì mặc định 1 tệp gốc, xử lý mất hoặc đổi nguồn
- [ ] Quy đổi chính xác giữa đồng hồ từng tệp nguồn và đồng hồ dự án
- Ví dụ nghiệm thu với dự án gồm 2 video khác FPS và độ phân giải ghép nối tiếp, tua xem trước, lưu mở lại và xuất MP4 giữ đúng hình, tiếng và mốc từng clip

### 3. Biên tập timeline nâng cao
- [ ] Trim hai đầu clip nguồn không phá tệp gốc, đồng bộ liên kết V1/A1
- [ ] Sao chép, nhân bản và dán clip tại đầu phát tránh ghi đè ngoài ý muốn
- [ ] Ripple delete dồn clip phía sau và đồng bộ phụ đề, TTS, blur theo khoảng đã đổi
- [ ] Bảo vệ track/layer đang khóa khi thao tác lẻ hoặc liên kết và hoàn tác/làm lại trọn vẹn
- Ví dụ nghiệm thu với chuỗi trim, nhân bản, ripple delete rồi hoàn tác/làm lại, có kèm một track đang khóa và kiểm tra phụ đề, TTS, blur vẫn khớp mốc

### 4. Biến đổi theo clip, tốc độ, đóng băng và thư viện
- [ ] Chỉnh vị trí, tỷ lệ, xoay, lật và âm lượng riêng từng clip không ảnh hưởng toàn V1
- [ ] Giao diện chỉnh tốc độ và freeze frame từng clip dựa trên hạ tầng 1a và cache 1b
- [ ] Thư viện media hỗ trợ chèn mới hoặc thay thế clip giữ mốc thời gian và thuộc tính phù hợp
- Ví dụ nghiệm thu với clip đã xoay, đổi tốc độ, freeze và thay tệp từ thư viện, xuất thử đúng khung hình đầu cuối và âm thanh

### 5. PiP, chuyển cảnh, keyframe và ghép lớp GPU
- [ ] Tách lớp PiP riêng có thứ tự lớp, vị trí và cắt xén rõ ràng
- [ ] Chuyển cảnh giữa clip và keyframe không phụ thuộc bắt buộc vào GPU
- [ ] Chỉ bổ sung ghép lớp GPU khi số đo thực tế chứng minh đường hiện tại chưa đáp ứng
- Ví dụ nghiệm thu với 1 lớp PiP đặt góc kèm chuyển cảnh hoặc keyframe đơn giản, đối chiếu khung hình xuất và số đo trên máy thử trước khi bật GPU

### 6. Đồng nhất preview/export, tăng tốc và dự phòng
- [ ] Đồng nhất hình, tiếng, khoảng trống và chuyển động giữa live preview, quick preview và export
- [ ] Ưu tiên `mpv EDL` hoặc NVENC khi tương thích, tự chuyển về proxy FFmpeg hoặc `libx264` khi thiếu hỗ trợ hay lỗi
- Ví dụ nghiệm thu đối chiếu khung hình và âm thanh giữa preview và bản xuất, kể cả khi tắt tăng tốc hoặc thiếu native audio để kiểm tra fallback

## Dự án cũ và draft CapCut
- Dự án cũ 1 nguồn thiếu `speed` hoặc định danh nguồn tự hiểu mặc định khi mở, không ghi đè tệp gốc
- Draft CapCut ánh xạ đúng khoảng trống, đoạn cắt, tốc độ đã hỗ trợ và ghi rõ thuộc tính chưa ánh xạ được

## Kiểm thử và xác minh
Đã xác minh bằng fixture tổng hợp FFmpeg thật và Qt offscreen
- [x] Chạy lại đạt cả 12 bộ kiểm thử hồi quy hiện có (`test_source_edits.py`, `test_source_render.py`, `test_source_track_ui.py`, `test_time_warp_plan.py`, `test_timewarp_export_preview.py`, `test_export_progress.py`, `test_video_sequence_timing.py`, `test_video_sequence_render.py`, `test_sequence_acceptance.py`, `test_capcut_draft_export.py`, `test_timeline_history.py`, `test_audio_mix_settings.py`)
- [x] `tests/test_render_plan.py` (13 đạt), `tests/test_source_preview_speed.py` (9 đạt), `tests/test_source_segment_cache.py` (13 đạt, 1 bỏ qua symlink thật do quyền Windows, bài mô phỏng đạt)
- [x] `tests/test_edit_only_e2e.py` (4 đạt gồm mặc định đổi tỷ lệ 9:16 giữ 440 Hz, trộn nhạc 1200 Hz giữ cả hai âm, nguồn im lặng vẫn im lặng và tách V1 rồi xuất không cần SRT rỗng)
- [x] `tests/test_edit_only_render.py` (10 đạt gồm xem nhanh 5 giây và ghi đè cài đặt song ngữ đã lưu sang không phụ đề mà không làm biến đổi dự án)
- [x] Chạy gộp 4 bộ 1c trong một tiến trình đạt 40 bài (`test_edit_only_render.py` 10, `test_edit_only_e2e.py` 4, `test_edit_only_ui.py` 7, `test_edit_only_controller.py` 19)

Chưa xác minh
- [ ] Kiểm thử tay giao diện thật gồm phát, tua và hiển thị lớp phủ trực tiếp
- [ ] Mã hóa tăng tốc phần cứng với khung hình đạt kích thước tối thiểu NVENC
- [ ] Phát native, thao tác chuột và fallback Qt Multimedia trên desktop thật
- [ ] Mở dự án cũ và draft CapCut bằng giao diện thật
- [ ] Đo hiệu năng video dài nhiều nguồn và kiểm tra thực tế khóa TTS trực tiếp, tách/xóa khi đang phát không nhầm phụ đề

## Nhật ký
- Sau mốc gốc `d51b129` (chưa commit) — Hoàn tất hạ tầng Giai đoạn 1a và 1b, chưa có số đo hiệu năng thực tế. Cập nhật `test_sequence_acceptance.py` vốn cũ trên `d51b129` để đo riêng vùng lõi và viền feather theo ngưỡng gốc, cả 3 tổ hợp intro/outro đạt cả preview lẫn export.
- Bổ sung Giai đoạn 1c (chưa commit) — Cho phép chỉnh sửa và xuất một video trong trình chỉnh sửa desktop không cần STT, dịch, TTS hay SRT, giữ nguyên hàng đợi xử lý. Đã xác minh trên Qt offscreen và MP4 FFmpeg thật khi chạy gộp 4 bộ trong một tiến trình đạt 40 bài (`test_edit_only_render.py` 10, `test_edit_only_e2e.py` 4 sau khi thêm tách V1 rồi xuất không có SRT rỗng, `test_edit_only_ui.py` 7, `test_edit_only_controller.py` 19), chờ kiểm thử tay giao diện thật và mã hóa phần cứng.

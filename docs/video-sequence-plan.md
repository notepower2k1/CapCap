# Kế hoạch mở đầu, kết thúc và chuyển cảnh

## Tiến độ

- [x] 1. Ghép đoạn và chuyển cảnh dùng chung
- [x] 2. Intro và outro trong trình chỉnh sửa
- [x] 3. Ảnh bìa và xuất thumbnail
- [x] 4. Trailer chọn cảnh thủ công
- [x] 5. AI gợi ý cảnh cho trailer
- [x] 6. Dùng lại chuyển cảnh trong Recap

Triển khai theo thứ tự trên. Sau giai đoạn 2 đã có thể thử trọn luồng từ thêm intro và outro đến xuất video. Giai đoạn 3 và 4 có thể làm song song khi đã thống nhất cách lưu dự án và giao diện. Giai đoạn 5 phụ thuộc vào 4. Recap có thể phát triển độc lập sau khi phần ghép đoạn và giao diện chuyển cảnh ổn định.

## Quy ước giao diện

- Thêm tab **Mở đầu & Kết thúc** sau **Bố cục video** để bật từng phần, chọn nguồn và quản lý preset. Mặc định tắt hết, kể cả khi mở dự án cũ.
- Khi có phần được bật, hiện thanh sắp xếp bên dưới preview. Thứ tự ban đầu là **Ảnh bìa ◇ Trailer ◇ Intro ◇ Video chính ◇ Outro**. Bỏ qua phần đang tắt. Cho phép kéo đổi thứ tự các phần mở đầu.
- Chọn đoạn để chỉnh trong Layer Inspector hiện có. Chọn ◇ để chỉnh chuyển cảnh giữa hai đoạn liền kề. Dùng chung vùng preview, phân biệt rõ xem riêng đoạn và xem toàn bản ghép.
- Giữ timeline chính theo thời gian video gốc. Không tạo thêm track hoặc popup chỉnh sửa riêng. Chỉ quy đổi thời gian khi xem bản ghép và xuất video.

## Phạm vi và nghiệm thu

### 1. Ghép đoạn và chuyển cảnh dùng chung

Lưu thứ tự, nguồn, mốc cắt và chuyển cảnh theo dự án. Chuẩn hóa kích thước, FPS và âm thanh, thêm khoảng lặng cho nguồn thiếu audio. Ghép sau khi video chính đã xử lý xong các layer. Dùng cùng cách tính mốc cho preview và export.

Mặc định cắt thẳng. Làm trước Fade, chuyển qua đen hoặc trắng và Dissolve. Hỗ trợ thời lượng, hướng nếu có, hòa âm giữa hai đoạn và áp dụng cho tất cả. Xem thử 2–3 giây quanh điểm nối, không render lại toàn video khi đổi thông số. Slide, Wipe, Zoom, Circle, Pixelize và Blur là phần mở rộng sau khi nhóm cơ bản ổn định.

**Nghiệm thu** — Thử nguồn khác FPS, khác tỷ lệ, clip rất ngắn và clip không tiếng. Tổng thời lượng bằng tổng các đoạn trừ phần thực sự chồng lên nhau. Hai chuyển cảnh không chiếm quá độ dài đoạn ở giữa. Khi tắt hết, dự án cũ vẫn đi theo luồng xuất hiện tại.

### 2. Intro và outro

Làm tab, thanh sắp xếp và Inspector. Cho chọn video hoặc ảnh, cắt đầu cuối video, đặt thời lượng ảnh, chỉnh âm lượng, Fit/Fill, lưu và dùng lại preset. Báo rõ nguồn bị thiếu và cho chọn lại.

**Nghiệm thu** — Thử chỉ intro, chỉ outro và cả hai. Lưu rồi mở lại dự án. Đối chiếu preview với file xuất tại hai điểm nối. Phụ đề, TTS, nhạc nền, blur và logo giữ đúng mốc trong video chính. Hủy xuất không làm hỏng dự án.

### 3. Ảnh bìa

Nhập ảnh hoặc lấy khung hình tại playhead. Cho xuất JPG/PNG riêng hoặc chèn ảnh vào đầu video với thời lượng tùy chỉnh.

**Nghiệm thu** — Xuất ảnh riêng không đổi thời lượng video. Khi chèn ảnh, kiểm tra đúng tỷ lệ, thời lượng và điểm bắt đầu âm thanh trên cả video ngang và dọc.

### 4. Trailer thủ công

Đánh dấu các khoảng trên timeline chính, cho xem thử, cắt, xóa, đổi thứ tự và đặt chuyển cảnh giữa các cảnh. Cho chọn tiếng gốc hoặc bản lồng tiếng nếu có và bật/tắt phụ đề trailer.

**Nghiệm thu** — Ghép ít nhất ba cảnh không liên tiếp, đổi thứ tự và kiểm tra hình, tiếng, phụ đề ở từng mốc cắt. Sửa hoặc xóa trailer không thay đổi video chính. Mở lại dự án vẫn giữ các cảnh đã chọn.

### 5. AI gợi ý trailer

Chỉ chạy khi người dùng yêu cầu. Dùng lời thoại có mốc thời gian và tóm tắt nếu có để đề xuất cảnh theo thời lượng mong muốn, ưu tiên tránh tiết lộ kết thúc. Người dùng duyệt và chỉnh bằng công cụ ở giai đoạn 4 trước khi áp dụng.

**Nghiệm thu** — Kiểm tra trường hợp thiếu lời thoại, AI trả mốc sai, cảnh trùng, lỗi dịch vụ và hủy giữa chừng. Không ghi đè trailer hiện có khi chưa xác nhận.

### 6. Chuyển cảnh trong Recap

Dùng lại bộ ghép, Inspector và preview điểm nối cho các cảnh Recap. Giữ nguyên hành vi cũ khi không chọn hiệu ứng. Cập nhật cache preview khi đổi cảnh hoặc hiệu ứng.

**Nghiệm thu** — So sánh thời lượng và đồng bộ lời dẫn giữa preview, bản xuất và dự án mở từ Recap. Thử đổi hiệu ứng rồi hoàn tác, kiểm tra không phát lại cache cũ.

## Nhật ký thực hiện

Chỉ đánh dấu hoàn tất ở danh sách đầu file sau khi đạt nghiệm thu. Mỗi lần dừng hoặc hoàn tất một giai đoạn, thêm dòng ghi ngày, kết quả kiểm tra, phần chưa đạt và bước tiếp theo.

| Ngày | Giai đoạn | Kết quả | Bước tiếp theo |
| --- | --- | --- | --- |
| 19/12/2026 | Lập kế hoạch | Đã xác định phạm vi và tiêu chí. Chưa triển khai mã nguồn. | Rà soát luồng preview, export và lưu dự án cho giai đoạn 1. |
| 19/12/2026 | 1 · Hoàn tất | 24 kiểm thử và 42 trường hợp con đạt. Đã kiểm tra lưu dự án, xuất cũ, ghép FFmpeg khác FPS và kích thước, clip ngắn và không tiếng, xem thử điểm nối, mất nguồn và mô phỏng gián đoạn. Thử riêng 29,97 FPS cho đúng số frame. | Giai đoạn 2 nối giao diện Intro/Outro và kiểm tra trực tiếp trong editor. |
| 19/12/2026 | 2 · Hoàn tất | `test_video_sequence_editor.py` (8 đạt) và bộ `test_video_sequence_timing/render`, `test_sequence_thumbnail/trailer`, `test_recap_transitions` (34 đạt, 19 sub) cùng `test_export_progress/metadata`, `test_timewarp_export_preview`, `test_h264_encoding` (38 đạt, 61 sub): intro/outro, fade/cắt thẳng, validation, hủy xuất, lưu/mở lại, xuất toàn bộ không SRT thật bằng FFmpeg. | Chưa kiểm tra thao tác desktop tương tác trực tiếp; chỉ chạy Qt offscreen. |
| 19/12/2026 | 3 · Hoàn tất | `test_sequence_thumbnail.py` và `test_video_sequence_render.py`: chụp ảnh bìa, lưu JPG/PNG, hủy giữ tệp cũ, chèn ảnh có thời lượng/tỷ lệ và âm thanh bắt đầu đúng mốc; `test_video_layout_startup/help/i18n/layout_presets` (41 đạt, 27 sub). | Chưa kiểm tra chọn ảnh thủ công trên desktop tương tác. |
| 19/12/2026 | 4 · Hoàn tất | `test_sequence_trailer.py`, `test_video_sequence_render.py`, `test_video_sequence_editor.py`: ít nhất 3 cảnh, đổi thứ tự, tiếng gốc/lồng tiếng, phụ đề, tách dự án, lưu preset giữ cảnh trailer, xuất thật bằng FFmpeg. | Chưa kiểm tra desktop tương tác trực tiếp. |
| 19/12/2026 | 5 · Hoàn tất | `test_sequence_trailer.py` (mock AI): thiếu lời thoại, mốc sai, cảnh trùng, lỗi dịch vụ, hủy, duyệt/từ chối nháp, đồng bộ mốc nguồn sau Fit Voice và kiểu dữ liệu summary. | Không gửi yêu cầu AI trả phí thật; chỉ kiểm thử bằng mock. |
| 19/12/2026 | 6 · Hoàn tất | `test_recap_transitions.py` và `test_video_summary.py` (20 đạt, 2 sub): cache theo hiệu ứng, undo, thời lượng/âm thanh lời dẫn khớp preview–export–dự án mở lại, preview điểm nối giới hạn. | Chưa kiểm tra desktop tương tác trực tiếp; giữ tab Inspector hiện có. |
| 20/12/2026 | Đóng chốt · Hoàn tất | Bằng chứng cuối: session OpenCode riêng chạy `tests/test_sequence_acceptance.py` đạt 1 kiểm thử, 3 subtest (chỉ intro, chỉ outro, cả hai) với FFmpeg thật qua `ExportWorkflow` full preview/export: WAV tổng hợp, frame và tone đúng tại cắt thẳng, phụ đề, thời điểm blur/logo, trạng thái dự án và dọn dẹp tạm đều đạt. `tests/test_video_summary.py` đạt 20 kiểm thử, 2 subtest; `git diff --check` sạch (chỉ cảnh báo LF/CRLF). | Giới hạn: chưa kiểm thử desktop tương tác, AI thật, TTS thật và trộn nhạc riêng trong E2E này. |
| 20/12/2026 | Xem trước phần ghép · Hoàn tất | Thay nút full preview bằng **Preview added clips / Xem trước phần ghép**: chỉ render các phần phụ đang bật theo thứ tự, không xử lý video chính (chỉ probe metadata và vùng trailer được chọn); bỏ chuyển cảnh giả giữa nhóm mở đầu và outro, cắt thẳng; giữ nguyên preview điểm nối ◇ và xuất thật; bỏ nhánh UI full preview trong `preview_controller.py`, giữ `preview_only` backend. Kiểm thử offscreen: `test_video_sequence_editor.py` (9 đạt), `test_video_sequence_timing/render`, `test_sequence_thumbnail/trailer`, `test_recap_transitions` (35 đạt, 19 sub), `test_export_progress/metadata`, `test_timewarp_export_preview`, `test_h264_encoding` (38 đạt, 61 sub), `test_i18n/help/video_layout_startup` (28 đạt, 27 sub), `test_sequence_acceptance.py` (1 đạt, 3 sub). | Giới hạn: chưa kiểm tra desktop tương tác thật; `ui/help/catalog.py` do session riêng phụ trách. |
| 20/12/2026 | Nút ↑/↓ hàng mở đầu · Hoàn tất | Thêm nút ↑/↓ nhỏ ngay trong từng hàng ảnh bìa/trailer/intro ở tab trái (kể cả khi tắt), ẩn với outro cố định; khóa đúng hai đầu; đổi thứ tự qua `move_opening()` dùng chung `order`/`_save()`, đồng bộ sau kéo thanh thứ tự, preset và mở lại dự án; không đổi trạng thái bật/chọn và không mở hộp thoại. Tooltip qua `ui/i18n.py`. Kiểm thử offscreen: `test_video_sequence_editor.py` (10 đạt, gồm test nút ↑/↓ và đồng bộ), `test_i18n.py` + `test_video_sequence_render.py` + `test_sequence_acceptance.py` (30 đạt, 36 sub). | Giới hạn: chưa kiểm tra thao tác chuột trên desktop tương tác thật. |
| 20/12/2026 | Trailer video ngoài · Hoàn tất | Thêm dropdown **Nguồn trailer / Trailer source** với **Video chính / Main video** (mặc định cho dự án cũ) và **Video bên ngoài / External video**; dùng lại `SourceEditor` cho video ngoài (chọn/thay tệp video, cắt, âm lượng, Fit/Fill, preview riêng), giữ nguyên cảnh AI/thủ công và cài đặt khi đổi nguồn, lưu theo dự án. `active_parts()` chuẩn hóa trailer ngoài thành phần video thường (không scenes/dub/subtitles), nên preview phần ghép, preview điểm nối ◇, thứ tự, validation tệp thiếu và xuất thật hoạt động không cần lời thoại/dub/cảnh và không đốt phụ đề; preset giữ ngữ nghĩa cũ. Kiểm thử offscreen + FFmpeg thật + roundtrip dự án: `test_video_sequence_timing`, `test_sequence_trailer`, `test_video_sequence_render`, `test_video_sequence_editor`, `test_sequence_acceptance`, `test_export_progress` đạt 57 kiểm thử, 49 subtest; `test_i18n`, `test_export_metadata`, `test_help_system` đạt 30 kiểm thử, 27 subtest. | Giới hạn: chưa kiểm tra desktop tương tác thật; không gửi AI/TTS trả phí thật; `ui/help/catalog.py` do session riêng phụ trách. |
| 20/12/2026 | Trailer video ngoài · Sửa rà soát | Khóa dropdown nguồn khi AI đang chạy hoặc còn bản nháp chưa duyệt (mở lại khi lỗi/hủy/từ chối/thay); cảnh trailer lấy từ video chính luôn dùng âm lượng 1 và Fit, không kế thừa volume/Fit-Fill của video ngoài nhưng vẫn giữ cấu hình ngoài để đổi lại sau. Kiểm thử offscreen: `test_sequence_trailer`, `test_video_sequence_render`, `test_video_sequence_editor`, `test_video_sequence_timing` đạt 43 kiểm thử, 14 subtest. | Giới hạn: chưa kiểm tra desktop tương tác thật; `ui/help/catalog.py` do session riêng phụ trách. |
| 20/12/2026 | Thời lượng phần ghép · Hoàn tất | Thêm nhãn thời lượng gọn cho từng hàng ảnh bìa/trailer/intro/outro (hiển thị cả khi tắt) và **Tổng thời lượng phần ghép / Total added duration** sát nút Preview added clips; tổng chỉ tính phần đang bật. `timing_for_parts()` dùng chung `_compile_parts`/`plan_timing` (không render) cho ảnh, cắt video kể cả tự động hết clip, trailer ngoài, cảnh trailer có chuyển cảnh trong, Fit Voice và overlap theo frame; bỏ nối vào main. Probe ffprobe chạy nền theo file signature có cache, bỏ kết quả cũ theo thế hệ, thiếu/lỗi hiển thị "-"; cập nhật sau sửa/toggle/sắp xếp/preset/đổi dự án. Bố cục hàng gọn vừa sidebar 320px, giữ nút ↑/↓ 40px. Kiểm thử offscreen + FFmpeg: `test_video_sequence_editor`, `test_video_sequence_timing`, `test_video_sequence_render`, `test_i18n`, `test_sequence_acceptance` đạt 54 kiểm thử, 44 subtest; `git diff --check` sạch. | Giới hạn: chưa kiểm tra desktop tương tác thật; `ui/help/catalog.py` do session riêng phụ trách. |
| 20/12/2026 | Cỡ nút hàng mở đầu · Sửa giao diện | Bỏ font 9px/padding nhỏ; mỗi hàng thành 2 dòng tự nhiên (checkbox + thời lượng dòng trên; ↑/↓ 40x32 và Edit tối thiểu 84x32 dòng dưới), giữ khoảng cách thoáng; bỏ chiều cao cố định của container, trang tự giãn và cuộn theo sidebar, không nới rộng cửa sổ. Kiểm tra Qt offscreen sidebar 320px cả tiếng Anh và tiếng Việt không chồng/cắt; `test_video_sequence_editor.py` đạt 14 kiểm thử, 2 subtest. | Giới hạn: chưa kiểm tra desktop tương tác thật; `ui/help/catalog.py` do session riêng phụ trách. |

### Ghi chú tích hợp giai đoạn 2

- Dùng `state.settings["video_sequence"]` với `order` là thứ tự phần mở đầu. Mỗi phần dùng `enabled`, `path`, `kind` (image/video), `start` và `end` tính bằng giây, `duration` cho ảnh, `volume` theo hệ số và `scale` (fit/fill). Video chính luôn có mặt.
- `app.video_sequence.active_parts` trả danh sách đang bật. Mỗi phần chứa `transition` đi sang phần kế tiếp, gồm `effect`, `duration` và `crossfade`. Dùng `apply_to_all` để áp dụng cho mọi điểm nối đang bật.
- Gọi `render_sequence` trong worker với `boundary` tính từ 0 để xem thử một điểm nối. Khi xuất có ghép đoạn, hiện cần thêm một lượt mã hóa video chính và dung lượng tạm. Khi tắt hết, bỏ qua bước này.
- **Preview added clips / Xem trước phần ghép** dùng `added_parts()` + `_render()` + `render_sequence(preview=True)` trên danh sách phần phụ đang bật, không có phần `main`; bỏ `transition` của phần mở đầu cuối trước `main` để cắt thẳng sang outro nếu có. Xem thử điểm nối ◇ vẫn gồm `main`, còn xuất thật vẫn đi qua `ExportWorkflow`.
- Hàng mở đầu trong tab trái **Mở đầu & Kết thúc** có nút ↑/↓ nhỏ để đổi thứ tự ảnh bìa/trailer/intro (kể cả khi tắt), khóa ở hai đầu và giữ outro cố định; dùng chung `order`/`_save()` với kéo thanh thứ tự, preset và mở lại dự án.
- Trailer có nguồn `source="external"` lưu thêm `path`, `kind="video"`, `start`, `end`, `volume`, `scale`; `app.video_sequence.normalize_part()`/`active_parts()` trả phần này như video thường để `render_sequence` dùng `_clip` và bỏ qua scenes/dub/subtitles cũ (vẫn giữ trong cấu hình dự án). Preview điểm nối và xuất thật dùng chung `active_parts()` nên không cần sửa luồng xuất.
- Session OpenCode cho kiểm thử thời gian là `ses_d718863fdffeBX3InvySGPdLBW` và cho FFmpeg là `ses_d71874850ffeQRJR7EdHSsvGi0`.

# Lộ trình nâng cấp trình biên tập video CapCap

Ưu tiên hiện tại là chỉnh sửa đơn giản một video với tùy chọn bản địa hóa. Dùng tiếp PySide6, libmpv và FFmpeg. Toàn bộ các giai đoạn 1a–6 đã hoàn tất tự động trên nhánh `test/capcap-assistant` (chờ kiểm thử tay desktop thật).

## Bảng trạng thái

| Giai đoạn | Nội dung chính | Phụ thuộc | Trạng thái |
| --- | --- | --- | --- |
| 1a | Kế hoạch render V1/A1 dùng chung và hạ tầng tốc độ | Nền hiện có | Hoàn tất (`[x]`) |
| 1b | Cache đoạn tái sử dụng có giới hạn theo dự án | 1a | Hoàn tất (`[x]`) |
| 1c | Chỉnh sửa một video không cần phụ đề hoặc dịch thuật | 1a, 1b | Hoàn tất (`[x]`) |
| 2 | Đa nguồn, định danh clip và đồng hồ chung | 1a, 1b | Hoàn tất (`[x]`) |
| 3 | Trim hai đầu, sao chép, nhân bản, ripple delete, khóa, undo | 1a, 2 | Hoàn tất (`[x]`) |
| 4 | Biến đổi riêng từng clip, tốc độ, đóng băng, thư viện | 2, 3 | Hoàn tất (`[x]`) |
| 5 | PiP tách riêng, chuyển cảnh, keyframe và ghép lớp GPU | 4 | Hoàn tất (`[x]`) |
| 6 | Đồng nhất preview/export, tăng tốc và dự phòng | 1b–5 | Hoàn tất (`[x]`) |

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

### 2. Đa nguồn, định danh clip và đồng hồ chung
- [x] Gắn định danh nguồn media cho từng clip thay vì mặc định 1 tệp gốc, xử lý mất hoặc đổi nguồn (`app/services/media_sources.py`, `source_id`/`media_sources` trên `VideoLayer`/`AudioLayer`/`Timeline`, menu `Thêm đoạn video…` / `Liên kết lại nguồn…`, cảnh báo `[Missing]`)
- [x] Quy đổi chính xác giữa đồng hồ từng tệp nguồn và đồng hồ dự án (`timeline_to_source_point`, `source_to_timeline_points`, `warped_source_segments`, cô lập gộp đoạn khác nguồn, tự chuyển proxy FFmpeg cho đa nguồn và đồng bộ `CapCutDraftExporter`)
- Ví dụ nghiệm thu với dự án gồm 2 video khác FPS và độ phân giải ghép nối tiếp, tua xem trước, lưu mở lại và xuất MP4 giữ đúng hình, tiếng và mốc từng clip (`tests/test_multi_source_e2e.py`)

### 3. Biên tập timeline nâng cao
- [x] Trim hai đầu clip nguồn không phá tệp gốc, đồng bộ liên kết V1/A1 (`trim_sources`, `sourceTrimRequested`, kéo cạnh clip trên timeline)
- [x] Sao chép, nhân bản và dán clip tại đầu phát tránh ghi đè ngoài ý muốn (`copy_source_clips`, `paste_source_clips` tách và đẩy đoạn phía sau, `duplicate_source_clips`)
- [x] Ripple delete dồn clip phía sau và đồng bộ phụ đề, TTS, blur theo khoảng đã đổi (`ripple_delete_sources`, `apply_ripple_delete_to_auxiliary_tracks`, `apply_ripple_delete_to_segments`)
- [x] Bảo vệ track/layer đang khóa khi thao tác lẻ hoặc liên kết và hoàn tác/làm lại trọn vẹn (`SourceEdits.apply` khôi phục nguyên tử `aux_before/after`, `segs_before/after`, `trans_before/after`)
- Ví dụ nghiệm thu với chuỗi trim, nhân bản, ripple delete rồi hoàn tác/làm lại, có kèm một track đang khóa và kiểm tra phụ đề, TTS, blur vẫn khớp mốc (`tests/test_phase3_timeline_editing.py`)

### 4. Biến đổi theo clip, tốc độ, đóng băng và thư viện
- [x] Chỉnh vị trí, tỷ lệ, xoay, lật và âm lượng riêng từng clip không ảnh hưởng toàn V1 (`flip_h`/`flip_v`/`freeze_frame` trên `VideoLayer`, `layer_clip_transform`/`layer_volume`/`layer_muted`/`layer_freeze` trên `SourcePart`, `_clip_transform_filters`, cảnh báo CapCut draft khi có transform riêng)
- [x] Giao diện chỉnh tốc độ và freeze frame từng clip dựa trên hạ tầng 1a và cache 1b (`set_clip_speed`, `set_clip_volume`, `set_clip_transform`, `insert_freeze_frame`, hộp thoại từ menu chuột phải V1/A1, tự tắt `mpv EDL` khi có freeze/transform)
- [x] Thư viện media hỗ trợ chèn mới hoặc thay thế clip giữ mốc thời gian và thuộc tính phù hợp (`insert_clip_at_playhead`, `replace_clip_source`)
- Ví dụ nghiệm thu với clip đã xoay, đổi tốc độ (`atempo=2.0` giảm một nửa thời lượng, giữ nguyên cao độ `440Hz`), freeze (khung tĩnh, audio im lặng) và thay tệp từ thư viện, xuất thử đúng khung hình đầu cuối và âm thanh (`tests/test_phase4_clip_props_e2e.py`)

### 5. PiP, chuyển cảnh, keyframe và ghép lớp GPU
- [x] Tách lớp PiP riêng có thứ tự lớp, vị trí và cắt xén rõ ràng (`app/services/pip_and_transitions.py`, track `P1 PiP`, `add_pip_clip`, tích hợp `ExportWorkflow` và `QuickPreviewWorker` với rebase cửa sổ)
- [x] Chuyển cảnh giữa clip và keyframe không phụ thuộc bắt buộc vào GPU (`SUPPORTED_TRANSITIONS`, `xfade`/`acrossfade` trong `source_render.py`, `compile_keyframe_expr` thuần CPU, tự tắt `mpv EDL` khi có chuyển cảnh)
- [x] Chỉ bổ sung ghép lớp GPU khi số đo thực tế chứng minh đường hiện tại chưa đáp ứng — số đo FFmpeg thật 720p24 (`transition=0.255s / 340.8 fps`, `pip=0.271s / 321.6 fps`, `total=0.564s / 154.3 fps`) vượt xa ngưỡng 5 fps nên giữ mặc định ghép lớp CPU thuần
- Ví dụ nghiệm thu với 1 lớp PiP đặt góc kèm chuyển cảnh hoặc keyframe đơn giản, đối chiếu khung hình xuất và số đo trên máy thử (`tests/test_phase5_pip_transitions_e2e.py`)

### 6. Đồng nhất preview/export, tăng tốc và dự phòng
- [x] Đồng nhất hình, tiếng, khoảng trống và chuyển động giữa live preview, quick preview và export (`QuickPreviewWorker` và `ExportWorkflow` cùng đi qua `prepared_source` + `apply_pip_layers`; đối chiếu RGB, khung đen gap, góc PiP, tần số âm thanh và blend chuyển cảnh)
- [x] Ưu tiên `mpv EDL` hoặc NVENC khi tương thích, tự chuyển về proxy FFmpeg hoặc `libx264` khi thiếu hỗ trợ hay lỗi; tiến trình render nền `source_render` dùng `BELOW_NORMAL_PRIORITY_CLASS` trên Windows
- Ví dụ nghiệm thu đối chiếu khung hình và âm thanh giữa preview và bản xuất, kể cả khi tắt tăng tốc hoặc thiếu native audio để kiểm tra fallback (`tests/test_phase6_parity_fallback_e2e.py`)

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
- [x] Giai đoạn 2: `tests/test_media_sources.py` (15 đạt) và `tests/test_multi_source_e2e.py` (5 đạt trên FFmpeg thật gồm 320x240@24fps đỏ 440Hz + 240x320@30fps xanh dương 880Hz, lưu/mở lại, mất/relink sang xanh lá 1200Hz, clip phụ không tiếng và CapCut draft 2 material); chạy gộp 14 bộ kiểm thử hồi quy đạt 180 đạt, 1 bỏ qua (symlink Windows), 41 subtests đạt
- [x] Giai đoạn 3–6 (chạy gộp toàn bộ 26 bộ kiểm thử hồi quy + E2E trong một tiến trình): **299 passed, 1 skipped (symlink Windows), 123 subtests passed** (135.48s), gồm:
  - `tests/test_phase3_timeline_editing.py` (20 đạt; đã cập nhật `tests/test_source_track_ui.py` theo hợp đồng trim cạnh mới)
  - `tests/test_phase4_clip_props_e2e.py` (15 đạt trên FFmpeg thật; `atempo=2.0` giữ nguyên cao độ `440Hz` khi rút nửa thời lượng)
  - `tests/test_phase5_pip_transitions_e2e.py` (13 đạt, 9 subtests đạt; benchmark CPU 720p24: `transition=0.255s / 340.8 fps`, `pip=0.271s / 321.6 fps`, `total=0.564s / 154.3 fps`)
  - `tests/test_phase6_parity_fallback_e2e.py` (9 đạt, 8 subtests đạt: parity preview/export đa nguồn + gap + PiP + transition, fallback NVENC→`libx264`, ma trận fallback `mpv EDL`↔FFmpeg proxy 8 trường hợp, cờ `BELOW_NORMAL_PRIORITY_CLASS` trên Windows)

Chưa xác minh
- [ ] Kiểm thử tay giao diện thật gồm phát, tua và hiển thị lớp phủ trực tiếp
- [ ] Mã hóa tăng tốc phần cứng với khung hình đạt kích thước tối thiểu NVENC
- [ ] Phát native, thao tác chuột và fallback Qt Multimedia trên desktop thật
- [ ] Mở dự án cũ và draft CapCut bằng giao diện thật
- [ ] Đo hiệu năng video dài nhiều nguồn và kiểm tra thực tế khóa TTS trực tiếp, tách/xóa khi đang phát không nhầm phụ đề

## Nhật ký
- Sau mốc gốc `d51b129` (chưa commit) — Hoàn tất hạ tầng Giai đoạn 1a và 1b, chưa có số đo hiệu năng thực tế. Cập nhật `test_sequence_acceptance.py` vốn cũ trên `d51b129` để đo riêng vùng lõi và viền feather theo ngưỡng gốc, cả 3 tổ hợp intro/outro đạt cả preview lẫn export.
- Bổ sung Giai đoạn 1c (chưa commit) — Cho phép chỉnh sửa và xuất một video trong trình chỉnh sửa desktop không cần STT, dịch, TTS hay SRT, giữ nguyên hàng đợi xử lý. Đã xác minh trên Qt offscreen và MP4 FFmpeg thật khi chạy gộp 4 bộ trong một tiến trình đạt 40 bài (`test_edit_only_render.py` 10, `test_edit_only_e2e.py` 4 sau khi thêm tách V1 rồi xuất không có SRT rỗng, `test_edit_only_ui.py` 7, `test_edit_only_controller.py` 19), chờ kiểm thử tay giao diện thật và mã hóa phần cứng.
- Sau mốc `dae5245` (chưa commit) — Hoàn tất Giai đoạn 2 (đa nguồn media, `source_id`/`media_sources`, đồng hồ chung, chuẩn hóa đa độ phân giải/FPS/sample rate khi xuất & proxy, relink/cảnh báo thiếu nguồn trên timeline và CapCut draft đa nguồn). Đã xác minh 14 bộ pytest (`180 passed, 1 skipped, 41 subtests passed`, gồm `test_media_sources.py` 15 và `test_multi_source_e2e.py` 5 trên FFmpeg thật). Còn chờ kiểm thử tay trên desktop thật (menu chuột phải, relink dialog, phát/tua trực tiếp nhiều nguồn và mở draft CapCut).
- Sau mốc `7acacee` (chưa commit) — Hoàn tất Giai đoạn 3, 4, 5 và 6: biên tập timeline nâng cao (trim hai đầu, copy/paste/duplicate, ripple delete đồng bộ track phụ/subtitle/TTS/blur, khóa, undo/redo nguyên tử); biến đổi/lật/âm lượng/mute/tốc độ/freeze theo từng clip và chèn/thay clip từ thư viện; track `P1 PiP` tách riêng với crop/keyframe thuần CPU và chuyển cảnh `xfade`/`acrossfade` (giữ mặc định CPU sau khi đo 720p24 đạt `154.3 fps`); parity giữa `QuickPreviewWorker` và `ExportWorkflow`, fallback NVENC→`libx264` và `mpv EDL`↔FFmpeg proxy, cùng ưu tiên `BELOW_NORMAL_PRIORITY_CLASS` trên Windows (dùng `ContextVar` + `_call_run` để tương thích mock 1 tham số). Đã xác minh toàn bộ 26 bộ kiểm thử trong một tiến trình: **299 passed, 1 skipped (symlink Windows), 123 subtests passed** (135.48s). Còn chờ kiểm thử tay trên desktop thật (hộp thoại chỉnh thuộc tính/chuyển cảnh, phát/tua trực tiếp PiP/đa nguồn, mã hóa phần cứng NVENC thật và mở draft CapCut).

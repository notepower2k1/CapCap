# Kế hoạch chỉnh sửa timeline

Mốc trước triển khai `f1f37dd`. Chỉ đánh dấu hoàn thành sau khi kiểm thử. Không thay đổi file nguồn. Các mục chưa đạt được ghi riêng ở cuối.

## 1. Lệnh chỉnh sửa
- [ ] Đồng bộ điều kiện Tách/Xóa, khóa và chế độ phát. Không chuyển nhầm thao tác sang phụ đề.
- [x] Tách, xóa, hoàn tác và làm lại cho nền và nhạc, giữ đúng vị trí phát nhạc.
- [x] Chọn nhiều lớp và xóa cùng lúc.

## 2. Clip nguồn
- [x] Tách tại đầu phát hoặc hai biên vùng chọn. Lưu mốc nguồn từng clip.
- [x] Xóa có xác nhận, giữ khoảng trống và các lớp khác. Hỗ trợ hoàn tác và làm lại.

## 3. Liên kết
- [x] Liên kết mặc định V1 và A1, bật tắt ở nhãn track và lưu theo dự án.
- [ ] Đồng bộ tách, xóa và di chuyển theo khoảng thời gian, bảo vệ track khóa. Giữ TTS chung với phụ đề chính.

## 4. Đồng bộ
- [ ] Xem trước, tua, ảnh thu nhỏ, dạng sóng, xem nhanh 5 giây.
- [x] Trộn âm thanh, khớp giọng, đóng băng khung hình, lớp phủ và nền.
- [ ] Xuất MP4, dự án CapCut, lưu lại và mở dự án cũ.

## 5. Kiểm tra
- [x] Kiểm thử nhiều lần chỉnh sửa, đổi trạng thái liên kết và khôi phục.
- [x] Đối chiếu hình và tiếng giữa xem trước và xuất, đo tải CPU và RAM với dự án lớn.

## Phạm vi
Giữ khoảng trống khi xóa. Chưa bao gồm tự dồn đoạn, ghép nhiều nguồn, liên kết tùy ý hoặc thay đổi tốc độ riêng từng clip.

## Nhật ký
- Tạo mốc khôi phục, kiểm tra cơ chế tạo lại track nguồn và lịch sử timeline.
- 21/12/2026 — Rà soát bao phủ `tests/test_source*.py` và các bộ liên quan:
  - `test_source_edits.py` (4) và `test_source_track_ui.py` (8): tách/xóa/di chuyển liên kết V1–A1, hủy và xác nhận xóa, giữ khoảng trống, hoàn tác/làm lại, chọn nhiều lớp để xóa một lần, khóa track/layer chặn xóa và kéo, chế độ phát chặn kéo và vô hiệu điều khiển liên kết, lưu trạng thái liên kết/track rỗng khi mở lại dự án, kéo clip nguồn theo giây nguồn (kể cả có time warp/freeze), chọn nhiều bằng Ctrl, ảnh thu nhỏ/dạng sóng/prefetch theo khoảng nguồn đã dời.
  - `test_source_render.py` (8, gồm FFmpeg thật): chỉ tách không tạo cache; giữ V1/A1 theo đồng hồ độc lập; xóa hết một track vẫn giữ thời lượng; draft CapCut giữ đoạn native, khoảng lặng âm thanh gốc, âm thanh khác và nền theo mốc; nướng nền theo thời gian tại đích của clip đã dời; xem nhanh và xuất MP4 áp dụng source plan + nền; luồng xuất nhận source edits khi không có phụ đề/lồng tiếng.
  - Bộ hàng đợi 69 kiểm thử đạt; 34 kiểm thử nền/bố cục đạt; 58 kiểm thử âm thanh đạt (gồm trộn/ducking, khớp audio có warp/freeze, vòng lặp đoạn tách có source offset). 2 kiểm thử xem trước mở rộng đã đạt khi chạy lại cùng 8 kiểm thử `source_render` + 4 kiểm thử `source_edits` = 14 đạt, sau khi kiểm tra hợp lệ đường dẫn proxy và mock đầu dò âm thanh cho clip được mock.
  - Đo Qt offscreen với 1201 clip chính + 1201 clip phụ + 239 blur: 100 lần tách/redraw liên kết 0,7601 s thời gian thực, 0,71875 s CPU, +0,184 MiB RAM; 300 lần cập nhật playhead 0,1101 s, +0,02 MiB. Số đo không gồm giải mã/xuất video.
  - Giới hạn: phát native chưa kiểm tra; chưa mở thử draft bằng CapCut Desktop thật; proxy video đã chỉnh sửa có thể chậm.

## Chưa xác minh
- Mục 1.1: mới xác minh khóa chặn xóa/kéo, nút xóa bị vô hiệu khi track liên kết bị khóa và điều khiển liên kết bị tắt khi phát; chưa có kiểm thử trực tiếp cho Tách/Xóa khi đang phát hoặc việc không chuyển nhầm thao tác sang phụ đề.
- Mục 3.2: đã xác minh đồng bộ tách/xóa/di chuyển theo khoảng thời gian và bảo vệ track khóa; phần giữ TTS chung với phụ đề chính chưa được kiểm chứng trực tiếp trong các bộ kiểm thử nêu trên.
- Mục 4.1: đã xác minh ảnh thu nhỏ, dạng sóng, prefetch theo mốc nguồn và QuickPreviewWorker áp dụng source edits; phát native/tua thực tế chưa kiểm tra, 2 kiểm thử xem trước mở rộng đã đạt khi chạy lại (xem nhật ký), proxy video đã chỉnh sửa có thể chậm.
- Mục 4.3: đã xác minh xuất MP4, xuất draft CapCut (JSON/media), lưu và mở lại dự án trong ứng dụng; chưa xác minh mở dự án cũ kiểu legacy và chưa mở thử draft bằng CapCut Desktop thật.

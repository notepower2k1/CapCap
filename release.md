# RELEASE NOTES — V10.1.0

Ngày cập nhật 02/01/2027

Bản cập nhật lớn tổng hợp toàn bộ tính năng, tối ưu hiệu năng và sửa lỗi trên nhánh sau V10.0.0 — tập trung vào AI dịch nội bộ (Local AI), dựng video đa nguồn & PiP kiểu CapCut, xuất video 1 pass cho video dài (1–2 tiếng), đồng bộ âm lượng Preview ↔ Export và ổn định trải nghiệm trên máy cấu hình yếu.

## 1. Tính năng mới

- **Dịch AI chạy hoàn toàn offline (Local AI — Index-Translate-2B):** Thêm tab **Quản lý tài nguyên** tải model GGUF (`Q4_K_M / Q6_K / Q8_0`) và runtime CUDA/Vulkan/CPU, tự giải phóng VRAM sau khi dịch xong, ánh xạ nhân vật từ ngữ cảnh đã chốt và tự chia nhỏ batch phục hồi khi lỗi.
- **Trợ lý CapCap (CapCap Assistant) & Dịch AI Supporter:** Hỏi đáp hướng dẫn ngay trong ứng dụng kèm tìm kiếm theo từ đồng nghĩa và tùy chọn dịch qua Supporter AI.
- **Mở rộng nhà cung cấp API AI & tách riêng AI phân tích:** Cho phép chọn riêng provider cho **Phân tích nhân vật / Ngữ cảnh / QA** độc lập với provider dịch; bổ sung nhiều API tương thích OpenAI (**OpenAI/ChatGPT, DeepSeek, Grok, Gemini API, Custom**); thêm **Chính sách xử lý lỗi batch AI** (`Google Translate`, `Bing`, `Giữ nguyên gốc`, `Dừng lại`).
- **Trình dựng video đa nguồn & chế độ Edit-only:** Dựng video trực tiếp không cần dịch/phụ đề; chèn nhiều video nguồn lên track V1, **Relink** file bị di chuyển, hiện thumbnail riêng theo từng nguồn + tên clip, phát thử tức thì không cần encode (`mpv edl://`); đầy đủ thao tác **trim, sao chép/dán/nhân bản, xóa dồn (Ripple Delete), khóa clip/track, undo/redo, chỉnh tốc độ/đóng băng/transform/âm lượng riêng từng clip** và **chuyển cảnh giữa các clip (`xfade`/`acrossfade`)**.
- **Lớp Video phủ (PiP / Video Overlay):** Nút thêm nhanh ngay trên thanh công cụ video preview, xem trước trực tiếp (15fps + thumbnail thật trên track `P1 PiP`), **xóa phông xanh (Chroma Key)**, trộn âm thanh PiP, preset **Toàn màn hình**, kéo thả/resize trực tiếp trên preview và bảng Layer Inspector riêng.
- **Nghe thử giọng đọc ngay trong lúc đang tạo (Progressive TTS):** Thanh nghe thử gọn (`Nghe tiếp / Câu chọn / Dừng`) cho phép nghe từng câu hoặc nghe nối tiếp ngay khi các câu đầu vừa tạo xong mà không cần chờ xong toàn bộ video.
- **Xem trước khung hình trực tiếp khi xuất (Live Export Preview) & kiểm tra dung lượng đĩa:** Hiển thị khung hình đang encode ngay trong popup tiến trình (có nút Ẩn/Hiện, tự căn giữa popup), cảnh báo trước khi xuất nếu dung lượng ổ đĩa gần đầy.
- **Kiểm tra lời thoại bằng AI trước khi dịch (AI Transcript Check):** Kiểm tra chất lượng transcript gốc trước bước dịch, tự sửa phản hồi JSON bị lỗi định dạng và trả lý do theo đúng **ngôn ngữ giao diện**.
- **Nhập phụ đề đa định dạng & phụ đề nhúng:** Hỗ trợ nhiều định dạng/bảng mã (SRT, ASS, VTT, UTF-8/UTF-16/CP1258...), trích xuất **phụ đề mềm nhúng sẵn trong file video** (MP4/MKV) và kết hợp OCR giọng sạch.
- **Thẻ gợi ý bước tiếp theo nổi trên UI:** Hiển thị gợi ý ngắn gọn ở góc trên-trái (mặc định bật, bật/tắt linh hoạt) giúp người mới biết ngay cần làm gì tiếp theo mà không làm vỡ bố cục.

## 2. Cải tiến giao diện & hiệu năng

- **Xuất video 1 pass siêu nhanh cho video dài (1–2 tiếng):** Tăng tốc mã hóa phần cứng H.264 (`NVENC / QSV / AMF`), tăng tốc tạo giọng Piper TTS đa luồng thích ứng; ghép **PiP + phụ đề + logo/chữ/blur + audio ngoài + chuẩn hóa LUFS (`loudnorm`)** trong **1 pass duy nhất** (loại bỏ file tạm `final_mux_*.mp4`, `pip_composited_*.mp4`, `.lufs_tmp.mp4` nặng hàng GB).
- **Bỏ mặc định `-movflags +faststart` & cắt triệt để Disk 100% / Not Responding:** Đóng file MP4 trong `< 1 giây` ở 100% (vẫn bật lại được qua `CAPCAP_EXPORT_FASTSTART=1`), cache `ffprobe` (`dimensions`, `fps`, `has_audio`, `channels`), ghi JSON dự án/segment dạng compact chỉ khi nội dung thay đổi và gộp còn 1 lần lưu `project.json` duy nhất trước khi xuất.
- **Tối ưu RAM & tốc độ cho video dài / máy cấu hình yếu:** Trộn audio streaming giới hạn RAM (hỗ trợ time-warp, voice assembly, VAD, đo âm lượng, tách giọng song song), dựng hình theo vùng nhìn thấy trên timeline (viewport-only), cảnh báo nhẹ cho video dài và bỏ timeout đọc worker local.
- **Đồng bộ âm lượng Preview ↔ Export:** Sửa lỗi tụt `-3.01 dB` khi nâng audio mono → stereo lúc Export streaming, áp đủ `_gain_db` cho `A1 Audio` và `TS1 / A2 Dub`, thống nhất soft-limiter (`0.85 / 0.14`) và bổ sung **Auto-ducking thời gian thực** ngay trong Native Audio Preview.
- **Giao diện gọn kiểu CapCut & màn hình nhỏ:** Thu gọn mật độ timeline/sidebar/inspector, đồng bộ kích thước các hộp thoại phụ, thêm thanh cuộn ngang chống mất nút trên màn hình nhỏ, thêm hiệu ứng hover menu chuột phải timeline, tìm kiếm phím tắt, thẻ tiến trình nổi gọn ở góc dưới-phải và cập nhật **CapCap Guide** + từ khóa trợ lý AI.

## 3. Sửa lỗi

- Sửa lỗi live export preview bị đơ cứng tại 1 frame trên Windows khi GPU encode nhanh (chuyển sang chuỗi file đánh số không khóa + tự dọn frame cũ) và lỗi tiến trình kẹt ở 7% / nhảy ngược về 0%.
- Sửa lỗi **mất âm thanh PiP** khi xuất video, rò rỉ file tạm `pip_composited_<pid>.mp4`, lỗi **video PiP Long-GOP** đứng hình/thiếu khung khi preview và lỗi mất nút bên phải trên PiP Inspector.
- Sửa lỗi tách nhiều người nói chế độ **Many** bị đứng và tạo ra ~200 nhân vật bất thường, đồng thời tự dọn hồ sơ nhân vật cũ.
- Sửa lỗi thiếu câu khi tạo voiceover từ file SRT nhập vào, lỗi đơ giao diện trên máy yếu và lỗi mất âm thanh khi video nguồn có gói tin AAC hỏng (tự khôi phục audio).
- Sửa lỗi lớp **Mask** lệch vị trí trên video tỉ lệ `4:3` hoặc pixel không vuông (SAR/DAR).
- Sửa lỗi **lớp Text mới thêm** không hiển thị ngay trên preview cho tới khi đổi màu chữ.
- Sửa lỗi popup tiến trình bị cắt mép dưới / mất nút Đóng, lỗi chế độ **Chạy nền** tự hiện lại popup và lỗi **lag + tự gắn nhầm "Cần tạo TTS"** sau khi áp dụng đề xuất AI Subtitle QA.

Sau khi cập nhật lên **V10.1.0**, hãy mở `chrome://extensions` hoặc `edge://extensions` và bấm **Reload** cho extension CapCap nếu sử dụng dịch AI qua trình duyệt.

---

# RELEASE NOTES — V10.0.0

Ngày cập nhật 24/12/2026

Bản cập nhật lớn tập trung vào trải nghiệm dựng video mượt hơn, âm thanh đồng đều hơn và thao tác nhanh gọn hơn sau V9.4.2.

## 1. Tính năng mới

- **Cắt, xóa và gộp video/âm thanh ngay trên timeline:** Có thể cắt đoạn video và âm thanh gốc tại vị trí con trỏ hoặc theo vùng chọn, xóa giữ khoảng trống, gộp lại các đoạn lỡ cắt liền nhau, chọn nhiều lớp để xóa cùng lúc và mở **Lịch sử chỉnh sửa** để hoàn tác nhanh.
- **Đẩy đoạn thông minh (Ripple Move):** Nút bật/tắt đẩy dồn theo từng track — khi kéo clip đụng clip phía sau, các clip sẽ tự xếp sát hoặc đẩy ra sau thay vì báo lỗi vướng vị trí.
- **Cắt khung (Crop), Zoom & Xoay video:** Kéo khung cắt trực tiếp trên màn hình xem trước, phóng to/thu nhỏ và dịch chuyển khung hình, xoay nhanh 90°, lật dọc và xoay nghiêng tự do `-45° → +45°` (có tùy chọn **tự zoom lấp kín 4 góc đen**). Phụ đề, chữ và logo vẫn giữ nguyên kích thước chuẩn theo khung hình xuất.
- **3 kiểu làm mờ (Blur):** Chọn linh hoạt giữa **Mờ mượt (viền mềm)**, **Ô vuông (Mosaic)** và **Hòa nền (Delogo)** cho vùng cần che; chỉnh được độ mạnh, độ mờ và xuất video nhanh hơn rõ rệt.
- **Đồng bộ tốc độ giữa các giọng đọc:** Khi một video có nhiều nhân vật dùng các giọng clone nhanh chậm khác nhau, bạn có thể bấm **Đồng bộ tốc độ giọng** trong **Nhân vật & ngữ cảnh** để tự tăng nhẹ giọng chậm cho đều nhau, hoặc tự chỉnh **Tốc độ nền** riêng cho từng nhân vật.
- **Âm thanh đều và dễ nghe hơn:** Thêm **cân bằng âm lượng TTS** để các câu không bị câu to câu nhỏ, tùy chọn **chuẩn hóa âm lượng đầu ra** (`-14 / -16 / -18 LUFS`), và **tự hạ nhạc nền** khi có lời thoại.
- **Mở đầu, Trailer, Ảnh bìa & Chuyển cảnh:** Hỗ trợ ghép video mở đầu, trailer (kể cả file trailer ngoài kèm hiển thị thời lượng), ảnh bìa và hiệu ứng chuyển cảnh cho cả bản xuất lẫn video recap.
- **Đánh giá phụ đề bằng AI & phân biệt người nói tốt hơn:** Bổ sung kiểm tra chất lượng phụ đề bằng AI, 3 chế độ tách người nói kèm màu nhân vật đồng nhất và tự nhận diện giới tính nam/nữ để hỗ trợ xưng hô chuẩn hơn. Có thể quét tài khoản/model **Gemini Web** và xử lý song song nhanh hơn.
- **Chuyển động watermark cho Logo & Chữ:** Thêm các kiểu di chuyển liên tục (lướt qua mép tự nhiên, không bị méo hình) và nảy kiểu DVD, lưu sẵn theo mẫu bố cục và giữ được hiệu ứng khi xuất sang **CapCut**.
- **Chỉnh sửa nhanh và an toàn hơn:**
  - Bộ phím tắt duyệt sửa nhanh (`F2` sửa câu, `Alt+Trái/Phải` chuyển câu, `Ctrl+B`, `Alt+M`, `Alt+R`, `Alt+H`, `Delete`, `F1`, `Shift+F1`) và bảng phím tắt rộng rãi dễ đọc hơn.
  - **Khóa câu phụ đề** để tránh bị ghi đè khi dịch lại, sửa hàng loạt hoặc chạy AI.
  - **Sao chép/dán kiểu dáng & áp dụng hàng loạt** cho nhiều lớp cùng loại.
  - **Xuất kịch bản song ngữ** (`.txt`, `.csv`, `.md`) kèm tên nhân vật.
  - Đọc tiếng Việt tự nhiên hơn với số liệu, đơn vị, tiền tệ (`$`, VND, USD, đ), giờ và chữ viết tắt phổ biến.
- **Tab Trợ giúp & kiểm tra hệ thống:** Tích hợp nút xem nhanh phím tắt, từ điển phát âm, **Kiểm tra hệ thống (System Doctor)** để phát hiện thiếu FFmpeg/GPU/RapidOCR/extension, và bảng **phân tích & dọn bộ nhớ tạm** xem thư mục nào đang chiếm nhiều dung lượng. Bổ sung 6 kịch bản hướng dẫn tương tác từng bước cho các tính năng mới của V10 (cắt/xoay video, đồng bộ tốc độ giọng, chỉnh sửa timeline, 3 kiểu làm mờ, kiểm tra phụ đề bằng AI, kiểm tra hệ thống & dọn bộ nhớ tạm).
- **Mở nhanh gán giọng theo nhân vật:** Thêm nút đi thẳng sang bảng gán giọng từng speaker ngay từ tab Giọng đọc.
- **Trải nghiệm mở app lần đầu:** Màn hình chào có hiệu ứng, hướng dẫn từng bước trên video mẫu kèm bản dịch sẵn và hiển thị rõ tài nguyên nào đã cài hoặc chưa tải.

## 2. Cải tiến giao diện & hiệu năng

- **Bảng điều khiển chia tab gọn gàng:** Các mục nhiều tùy chọn như **Phụ đề**, **Video**, **Blur** và **Text** đều được chia tab rõ ràng (vd Video chia *Bố cục / Cắt & xoay / Màu sắc*), đỡ phải cuộn dài.
- **Giao diện tối dễ nhìn hơn:** Bổ sung icon cho các tab quy trình, làm nổi bật khung các bước xử lý, đồng bộ màu sắc các hộp thoại phụ và nút khóa câu có trạng thái bật/tắt rõ ràng.
- **Xem trước mượt hơn:** Giảm giật/nháy khi kéo vùng làm mờ, logo, chữ hoặc chuyển đổi giữa phát và tạm dừng.

## 3. Sửa lỗi

- Sửa lỗi âm thanh bị rè hoặc vỡ tiếng ngay khi nghe thử sau khi tạo voice (thêm giới hạn đỉnh mượt khi trộn nhiều track, sửa lệch vị trí đọc audio giọng đọc và nâng chất lượng trộn xem trước video).
- Cải thiện độ ổn định khi xuất video có cắt/xoay kèm lớp phủ, cân bằng âm lượng giọng đọc và kiểm tra môi trường FFmpeg.
- Sửa lỗi không chuyển lại được kiểu làm mờ khác sau khi đổi sang **Hòa nền (Delogo)** rồi kéo/chỉnh kích thước vùng mờ.
- Sửa lỗi 2 nút **Hủy xuất** và **Chạy nền** trên popup tiến trình xuất video bị tách ra hai góc khác nhau.
- Sửa lỗi logo chuyển động bị bóp méo khi chạm mép khung hình.
- Sửa lỗi câu dịch cuối thỉnh thoảng bị dính đoạn chữ hướng dẫn (vd `(zh-Hans) -> Vietnamese`) và ổn định hơn khi dịch qua trình duyệt Gemini.
- Sửa lỗi đọc phản hồi AI khi câu thoại có dấu ngoặc kép, sửa phân loại cảnh báo kiểm tra phụ đề và bỏ cảnh báo sai khi máy đã có GPU/RapidOCR.
- Sửa lỗi kiểu làm mờ ô vuông, độ mạnh và độ mờ vùng blur chưa được áp đúng khi xuất video, cũng như vị trí logo sau khi cắt/xoay video.

Sau khi cập nhật lên **V10.0.0**, hãy mở `chrome://extensions` hoặc `edge://extensions` và bấm **Reload** cho extension CapCap nếu sử dụng dịch AI qua trình duyệt.

---

# RELEASE NOTES — V9.4.2

Ngày cập nhật 16/12/2026

## 1. Cải tiến

- Đồng nhất extension dịch AI trình duyệt sang cửa sổ riêng, tự đưa lên trước, tự xếp gọn khi chạy song song và tinh gọn popup cầu nối.
- Tối ưu hiệu năng timeline, overlay (text/logo/mask), vòng lặp phát 60Hz và giảm độ trễ khởi động/Pause-Play giúp playhead không bị đơ hoặc giật.
- Cập nhật hướng dẫn tương tác song ngữ Anh/Việt đầy đủ cho các tính năng 9.4.0–9.4.2.

## 2. Sửa lỗi

- Sửa lỗi xuất video dài (> 3 phút) trên máy GPU VRAM 6GB (giải phóng VRAM trước khi xuất, fallback CPU sạch và chia đoạn TimeWarp).
- Sửa lỗi kẹt batch 1: 0% trên Extension Browser AI do proxy nội bộ, kiểm tra trạng thái bridge và cấu hình hàng đợi.
- Sửa đồng bộ nhóm và lưu/tải cho nhiều vùng Blur theo phụ đề.

Sau khi cập nhật lên 9.4.2, hãy mở `chrome://extensions` hoặc `edge://extensions` và bấm **Reload** cho extension CapCap nếu sử dụng dịch AI qua trình duyệt.

---

# RELEASE NOTES — V9.4.1

Ngày cập nhật 14/12/2026

## 1. Tính năng mới

- Blur theo thời gian phụ đề, có thể khôi phục vùng blur ban đầu.
- Windows OCR chạy đa luồng, cho phép chọn tự động hoặc chỉnh số luồng.
- Mở GitHub Issues và trang cộng đồng từ phần phản hồi.

## 2. Cải tiến

- Timeline mượt và gọn hơn khi kéo thả, đặc biệt với project lớn.
- Tối ưu OCR và thời gian mở project.

## 3. Sửa lỗi

- Sửa giật khi phát video có nhiều đoạn blur.
- Đồng bộ layer với timeline khi khớp giọng và cải thiện âm thanh preview khi chuyển project.
- Sửa một số lỗi cập nhật timeline, lưu thay đổi và hiển thị layer.

---

# RELEASE NOTES — V9.4.0

Ngày cập nhật 13/12/2026

Các thay đổi sau bản 9.3.0.

## 1. Tính năng mới

- **Kết hợp OCR và chép lời** — Đối chiếu phụ đề trên hình với lời nói, xem và nghe lại những đoạn khác nhau rồi chọn nội dung cần giữ. Có thể đưa chữ giới thiệu hoặc chú thích trên màn hình thành lớp chữ riêng theo thời gian.
- **Tự tìm vùng phụ đề gốc** — Đề xuất vùng OCR trên preview để kéo chỉnh, cho chọn khi phát hiện nhiều vùng chữ. Có thể dùng kết quả để đặt vùng làm mờ ôm sát phụ đề.
- **Kiểm tra tên và tìm/thay thế toàn series** — Phát hiện tên nhân vật, thuật ngữ chưa thống nhất giữa các tập; xem trước, chọn câu cần sửa và khôi phục khi cần. Những câu thay đổi được đánh dấu cần tạo lại giọng.
- **Từ điển phát âm dùng chung** — Lưu cách đọc tên riêng, từ nước ngoài và chữ viết tắt trong bộ nhớ series; từng project vẫn có thể đặt cách đọc riêng.
- **Đánh giá phần xử lý còn thiếu** — Bổ sung cảnh báo câu thiếu bản dịch, bản dịch rỗng, câu có thể chưa dịch và vùng nghi có lời nói nhưng chưa được chép lại. Kết quả để người dùng tham khảo, không chặn xuất video.
- **Xóa metadata nguồn khi xuất** — Có thể bỏ thông tin mô tả kế thừa như tiêu đề, tác giả, bình luận và chương. Mặc định tắt, lưu lựa chọn theo project.
- **Hướng dẫn tương tác Anh/Việt** — Xem hướng dẫn ngay trong app, tìm vị trí chức năng và làm nổi bật thành phần cần thao tác.

## 2. Cải tiến

- **RapidOCR nhanh hơn** — Tối ưu xử lý và thêm ba mức Nhanh, Cân bằng, Tiêu chuẩn. Tiêu chuẩn là mặc định; mức nhanh phù hợp khi muốn giảm thời gian chờ và chấp nhận kiểm tra lại chữ nhỏ hoặc mờ.
- **Timeline mượt hơn với project lớn** — Giảm giật khi kéo layer, chọn câu, zoom, cuộn và phát video. Thumbnail và waveform được nạp theo vùng đang xem, có nạp trước phía trước để hạn chế xuất hiện dần lúc phát.
- **Loading đúng thời điểm** — Giữ màn hình tải đến khi hình thu nhỏ và sóng âm của vùng đầu timeline sẵn sàng; các phần còn lại tiếp tục nạp nền.
- **Piper đọc tiếng Việt rõ nghĩa hơn** — Cải thiện cách đọc khoảng tuổi, đơn vị đo, nhiệt độ, giờ và ngày tháng. Giữ nội dung phụ đề hiển thị và ưu tiên từ điển phát âm đã đặt.
- **Dễ kiểm tra kết quả hơn** — Bổ sung xem trước video, nghe đoạn được chọn và lọc những chỗ khác nhau trong giao diện đối chiếu OCR với chép lời.

## 3. Sửa lỗi

- Sửa một số lỗi tạo tác vụ chép lời CapCut và bổ sung kiểm tra, thử lại phù hợp khi dịch vụ trả lỗi.
- Sửa trường hợp mở project mới nhưng vẫn nghe audio của video trước.
- Sửa vùng OCR bị lẫn viền đen, nhận thêm ký tự rác hoặc bỏ sót chữ gần mép vùng chọn.
- Sửa việc dùng lại audio hoặc kết quả OCR cũ sau khi đổi cấu hình, cách đọc hoặc nội dung liên quan.
- Sửa một số trường hợp ứng dụng thoát khi đóng hoặc chuyển editor trong lúc tác vụ timeline còn chạy.
- Hạn chế việc cuộn trang vô tình làm đổi lựa chọn trong các ô cài đặt.
- Sửa Loading đóng sớm, chờ không cần thiết hoặc bị ảnh hưởng bởi kết quả tải của project cũ.

Sau khi cập nhật, hãy cập nhật hoặc reload extension CapCap nếu sử dụng GPT/Gemini Web. Các vùng OCR tự tìm và cảnh báo đánh giá vẫn cần người dùng kiểm tra.

---

# RELEASE NOTES — V9.3.0
Ngày cập nhật: 05/12/2026
Các thay đổi sau bản 9.2.1.

## Tính năng mới

- **Bộ nhớ series:** Lưu và dùng lại tên nhân vật, hồ sơ, xưng hô, thuật ngữ và quy tắc dịch giữa các tập. Có thể thêm nhân vật mới và cập nhật bộ nhớ thủ công.
- **Gợi ý nhân vật theo giọng:** Đối chiếu mẫu giọng đã lưu để giảm chọn tay ở tập tiếp theo. Người dùng kiểm tra và xác nhận trước khi áp dụng; model so giọng khoảng 40 MB đã kèm sẵn trong bộ cài, không cần tải thêm.
- **Hỗ trợ thêm bộ mã hóa phần cứng:** Tự chọn NVIDIA NVENC, Intel Quick Sync hoặc AMD AMF khi máy hỗ trợ; dùng CPU nếu không có bộ mã hóa phù hợp.

## Cải tiến

- **Tiếp tục dịch sau gián đoạn:** Chạy lại cùng project và cấu hình để dùng lại các batch AI hợp lệ đã lưu, gồm cả dịch phụ đề phụ.
- **Khôi phục tạo giọng:** Giữ các câu TTS thành công, ưu tiên tạo lại phần còn thiếu hoặc lỗi; cải thiện tải và thử lại âm thanh CapCut.
- **Ngữ cảnh:** Hai checkbox nhận diện người nói và phân tích xưng hô chỉ chạy khi nhấn **Phân tích**. Quy trình chính và Performance dùng lại kết quả phù hợp đã lưu, không tự phân tích mới theo trạng thái checkbox.
- Cải thiện popup bộ nhớ series: hướng dẫn điều kiện sử dụng, hiển thị trạng thái liên kết và bố trí nút rõ hơn.

## Sửa lỗi

- Sửa lỗi ký tự Unicode trong tên video/đường dẫn khiến bước chuẩn bị hoặc trích âm thanh dừng trên Windows.
- Giữ cập nhật ngữ cảnh từ các batch dịch thành công khi batch khác lỗi; bảo vệ nội dung đã sửa thủ công và tách ngữ cảnh phụ đề phụ khỏi hồ sơ chính.
- Sửa việc xóa ngữ cảnh nhưng vẫn gửi hướng dẫn cũ, và lỗi mất dấu **&** trên một số nút/nhãn.

**Lưu ý:** Cập nhật hoặc reload extension sau khi cài bản mới. Gợi ý nhân vật theo giọng vẫn cần được kiểm tra. Thay đổi hồ sơ trong project chỉ được dùng cho tập sau khi nhấn **Cập nhật bộ nhớ series**.

# RELEASE NOTES – V9.2.1
Ngày cập nhật: 02/12/2026

## Tính năng mới
- **Đánh giá kết quả trước khi xuất:** Đánh giá sơ bộ các thông tin video trước khi xuất.
- **Rút gọn phụ đề bằng AI:** Chọn các câu cần xử lý trong đánh giá kết quả, xem và duyệt đề xuất trước khi áp dụng. Hỗ trợ hoàn tác; tự đánh giá lại sau khi thay đổi.
- Thêm chức năng xóa project ở laucher.

## Cải tiến
- Tối ưu logic xử lý các layer
- Cải thiện màu của phụ đề song ngữ.

## Sửa lỗi
- Sửa lỗi dịch qua gpt/gemini web.
- Sửa lỗi chức năng color

# RELEASE NOTES — V9.1.2
Ngày cập nhật: 01/12/2026

## Tính năng mới

- **Đánh giá kết quả:** Kiểm tra phụ đề, giọng đọc, layer và tài nguyên; xem chi tiết và đến vị trí cần xem lại. Kết quả mang tính tham khảo và không chặn xuất video.
- Thêm độ mờ cho chữ và hiển thị màu speaker trên timeline phụ đề phụ.
- Thêm nút xóa project trên launcher.

## Cải tiến và sửa lỗi

- Giảm giật khi thêm và kéo thả layer, cập nhật timeline.
- Sửa đường dẫn font khi xuất phụ đề ASS và giữ speaker cho phụ đề phụ.
- Làm mới danh sách video sau khi xóa dữ liệu.

# RELEASE NOTES — V9.1.1
Ngày cập nhật: 29/11/2026
Thay đổi sau bản 9.1.0 ngày 24/11/2026.

## Tính năng mới

- **Ngữ cảnh & nhân vật:** Nâng nhận diện người nói lên Nemotron-3. Có popup sửa hồ sơ, xưng hô, chọn giọng, chuyển lời thoại giữa nhân vật và dịch lại các câu đã chọn. Lưu theo project.
- **Cập nhật xưng hô khi dịch:** Bổ sung thông tin mới có bằng chứng; các thay đổi mâu thuẫn hoặc đụng tới hồ sơ đã sửa thủ công được đưa vào danh sách cần duyệt.
- **Ưu tiên nhịp đọc:** Thêm chế độ đồng bộ giọng tự nhiên, tùy chọn tự kéo dài video cho khớp lời đọc.
- **MCP:** Cho AI agent gọi chép lời, OCR, dịch, tạo giọng và lấy tài nguyên mà không cần mở editor.

## Cải tiến

- **GPT/Gemini Web:** Giữ hội thoại trong từng cửa sổ, giảm gửi lặp prompt; chỉ bổ sung ngữ cảnh khi có thay đổi.
- **OmniVoice:** Nâng audio.cpp lên v0.9.6, giữ model Q8 và CUDA 12. Benchmark trên RTX 2060 giảm thời gian khoảng 26% với CUDA, 16% với Vulkan.
- **ElevenLabs:** Lọc giọng theo ngôn ngữ và ghi nhớ danh sách model.
- Tối ưu Fit Voice, giảm vẽ lại timeline, gọn giao diện cài đặt và bỏ tự động tô từ khóa.

## Sửa lỗi

- Sửa crash khi chuyển/gộp lời thoại; giữ lựa chọn nhận diện người nói và hiển thị đủ số câu trong popup Ngữ cảnh.
- Cải thiện mốc thời gian chép lời, sửa dùng nhầm audio khi chuyển video và dùng nhầm cache khi đổi engine/chế độ giọng đọc.
- Giữ bản dịch hợp lệ khi riêng phần cập nhật ngữ cảnh bị lỗi.

**Sau cập nhật:** Reload extension; tải lại runtime OmniVoice đang dùng trong Quản lý tài nguyên.

# RELEASE NOTES — V9.1.0

## Tính năng mới

- **Tóm tắt video** từ lời thoại đã trích xuất. Nhấn **Tạo tóm tắt** để xem nội dung chính và các nhân vật được nhận diện.
- **Trình dựng recap** cho phép AI đề xuất cảnh và lời dẫn. Có thể chỉnh điểm cắt của từng cảnh, bật chống trùng cảnh, chọn giọng đọc, tạo audio và xem trước toàn bộ recap. Khi chọn sử dụng, CapCap mở video recap trong project mới và cho phép tạo phụ đề từ lời dẫn.
- **Chọn bước xử lý** trước khi chạy toàn bộ quy trình. Có thể chỉ tạo phụ đề rồi chỉnh kiểu chữ và xuất video.
- **Âm thanh xuất** có ba mức. Tiết kiệm dùng 16 kHz mono ở 64 kbps. Tiêu chuẩn (mặc định) và Cao dùng 48 kHz stereo, lần lượt ở 128 và 256 kbps. Lựa chọn được lưu theo project và áp dụng cho cả Xem nhanh 5 giây và video xuất.
- **Layer hình ảnh** hỗ trợ thêm ảnh phủ và kéo đổi thứ tự các track phủ trên timeline. Blur tiếp tục bám vào video để che phụ đề gốc.

## Cải tiến

- Tab Bố cục video hiển thị các layer của từng mẫu ngay trong phần xem trước. Có thể lưu bố cục riêng và dùng lại trên video khác.
- CapCap lưu bản xem trước recap để có thể mở lại. Phụ đề từ lời dẫn mặc định tắt.
- Giữ chất lượng nguồn khi ghép giọng đọc và trộn âm thanh. Mức Tiêu chuẩn và Cao giữ âm thanh stereo nếu có trong video gốc.
- Khi chọn dịch vụ giọng nói CapCut, ứng dụng nhắc một lần mỗi phiên rằng cả kết nối Web và PC đều phụ thuộc dịch vụ trực tuyến và có thể hết thời gian chờ. Danh mục giọng ElevenLabs có thể làm mới thủ công.

## Sửa lỗi

- Đồng bộ thứ tự hiển thị mask và logo khi phát video, giảm việc vẽ lại các layer trong preview.
- Cải thiện việc đọc phản hồi JSON từ trình duyệt khi tạo tóm tắt và kịch bản recap.
- Xử lý đỉnh âm lượng khi trộn để giảm méo tiếng trong bản xuất. Sửa lỗi lấy kích thước video khi tạo phụ đề cho Xem nhanh 5 giây.

# RELEASE NOTES — V9.0.1

## Tính năng mới

- **Bố cục cá nhân:** Lưu, đặt tên và xóa bố cục hiện tại để dùng lại giữa các project. Giữ canvas, khung video, các layer hình ảnh/chữ và hai kiểu phụ đề; dùng logo/nền ảnh mẫu đi kèm app, không phụ thuộc ảnh của project cũ. Hỗ trợ bản nháp trước khi áp dụng, co thời gian layer theo video mới và Undo/Redo. Inspector Logo có nút **Đổi ảnh**, giữ nguyên các chỉnh sửa của layer.

- **Layer nền độc lập:** Thêm bằng nút Nền dưới preview, nút BG trên thanh dọc hoặc menu + Layer mà không cần áp dụng bố cục. Có inspector chọn màu/ảnh/nền mờ, ẩn/hiện, xóa và Undo/Redo; lưu theo project và hỗ trợ export.

- **Bố cục video:** Tab riêng với mẫu Hook + Phụ đề, Tiêu đề + Part và Khung điện ảnh. Tùy chỉnh nền màu/ảnh/nền mờ, vùng video, bo góc và đổ bóng; áp dụng bản nháp, gỡ mẫu và Undo/Redo. Giữ các layer tự thêm; lưu theo project/hàng đợi, hỗ trợ Fast Preview, export và gói tài nguyên. Xuất CapCut dựng sẵn nền/khung vào video nền, giữ chữ, phụ đề, logo và âm thanh riêng.

- **Preset cá nhân:** Lưu nhiều custom prompt và Audio Mix có tên, chọn lại hoặc xóa khi cần. Thư viện prompt dùng chung cho dịch chính/phụ; Audio Mix lưu cả âm lượng gốc, TTS và nhạc nền. Tự bổ sung ngôn ngữ và hợp đồng định dạng vào prompt gửi AI.

- **Phụ đề trên video:** Chọn không hiển thị, một phụ đề hoặc song ngữ. Phụ đề phụ có thể lấy từ phụ đề gốc, nhập SRT hoặc dịch sang ngôn ngữ khác; có track, inspector, kiểu chữ và prompt riêng. Hỗ trợ preview, Fit Voice, xuất video và dự án CapCut.
- **Khôi phục thời gian phụ đề:** Trả lại thời điểm bắt đầu và kết thúc của từng câu theo lần chạy luồng thành công gần nhất; hỗ trợ Undo/Redo và lưu theo project.
- **CapCut Web / PC:** Chọn kết nối dùng chung cho STT và TTS; chế độ PC sử dụng thư viện CapCut đã cài, chạy nền và vẫn cần kết nối cloud.
- **Audio Mix:** Ghi nhớ preset và âm lượng mặc định cho âm thanh gốc, giọng đọc và nhạc nền.

## Cải tiến

- **Bố cục layer:** Thêm Tự chỉnh layer; chữ, logo và phụ đề dùng toàn canvas và có thể đặt trên viền đen. Bố cục và lựa chọn tự chỉnh lưu cùng cấu hình project.

- **Tỉ lệ video:** Giữ đúng tỉ lệ Source khi thay độ phân giải; dùng chung cách tính cho preview/export. Cho nhập tỉ lệ hoặc kích thước canvas tùy ý và khôi phục theo cấu hình project/hàng đợi.

- **Dịch GPT/Gemini Web:** Cho phép tối đa bốn batch song song, tái sử dụng cửa sổ dịch và chờ tín hiệu hoàn tất của từng lượt. Khi fallback, giữ các batch đã dịch thành công. Nếu extension đã cài, hãy reload extension sau khi cập nhật.
- **Phụ đề phụ:** Dùng lại màn chọn dịch vụ, kiểm tra prompt và popup tiến trình; hỗ trợ hủy và báo lý do fallback. Tối ưu inspector, timeline cho project lớn và phân biệt track phụ, layer bị khóa.
- **OCR:** Tối ưu xử lý video để cải thiện tốc độ nhận dạng.
- **CapCut:** Cải thiện lựa chọn ngôn ngữ STT, giữ timestamp từ, kiểm tra kết quả TTS và bổ sung log theo job/chunk.

## Sửa lỗi

- Không tạo track Text rỗng khi áp dụng Khung điện ảnh hoặc mẫu chưa có nội dung chữ; dọn track rỗng cũ khi áp dụng lại, giữ nguyên layer chữ của người dùng.

- Giữ Blur/Mask khi Pause để không dựng lại nền và toàn bộ bộ lọc lúc Play; chỉ tạm ngừng layer được chọn để chỉnh, vẫn giữ đúng thời gian và trạng thái ẩn/hiện.

- Tối ưu preview Khung điện ảnh: tính sẵn mặt nạ bo góc/đổ bóng thay vì dựng lại mỗi khung; nền ảnh bám nhịp video nguồn, tránh giật ở video 30/60 fps.

- Sửa treo/crash khi đổi nhiều ảnh nền ở Khung điện ảnh: chỉ giải mã một khung ảnh, lặp khung đã thu nhỏ và giới hạn luồng giải mã; bổ sung log lỗi bộ lọc preview.

- Sửa lỗi mở editor khi khôi phục Bố cục video trước khi trình phát khởi tạo; chỉ cập nhật preview sau khi media đã sẵn sàng.

- Không khôi phục nhầm bố cục layer bám vùng hình từ bản cũ khi chuyển sang cách bố trí theo toàn canvas.

- Sửa Fast Video Preview lỗi worker `None`; đồng bộ kích thước phụ đề và vị trí text với canvas export, giữ cả text overlay trong chế độ chỉ xuất giọng đọc.

- Retry có giới hạn khi GPT/Gemini trả định dạng sai; bổ sung log điều tra, xử lý focus và nhắc giữ cửa sổ dịch hiển thị.
- Retry lỗi tạm thời khi upload hoặc chờ CapCut STT; chia nhỏ đoạn timeout khi cần và giữ kết quả đã hoàn tất.
- Sửa blur export bị xanh, xác minh chế độ tạm thời Gemini, tiến độ OmniVoice và hiển thị tốc độ giọng đọc.
- Sửa điều khiển nhận dạng xưng hô, giữ overlay khi mở menu và đồng bộ inspector theo câu đang phát.
- Sửa lỗi export từ chối phụ đề phụ đã dịch khi phụ đề gốc thay đổi hoặc được tạo lại; export sử dụng bản phụ đề phụ đã lưu.

Chi tiết: [Phụ đề song ngữ](docs/subtitle-presentation.md) · [CapCut Web / PC](docs/capcut-web-pc.md) · [Dịch qua trình duyệt](browser_extension/README.md).

---

# RELEASE NOTES — V9.0.0

**Ngày cập nhật: 09/11/2026**

## 🌟 1. Tính năng mới nổi bật

- **Dịch trực tiếp bằng Gemini / ChatGPT Web**: Thêm extension Chrome/Edge để dịch bằng tài khoản đã đăng nhập, không cần API key. Hỗ trợ phân tích nhân vật, góp ý xưng hô và dịch trong cùng một cửa sổ; có thể chọn dùng tab hiện tại.
- **Lồng tiếng OmniVoice ngoại tuyến**: Tích hợp OmniVoice qua audio.cpp, hỗ trợ CUDA, CPU và Vulkan. Có bốn mức chất lượng tạo giọng và dùng lại được mẫu clone VieNeu có audio cùng lời thoại.
- **Chế độ Performance và hàng đợi video**: Thêm lựa chọn Quality / Performance trên launcher. Performance dùng khung hình tĩnh, bảng phụ đề gọn, cấu hình riêng cho từng video và xử lý hàng đợi tuần tự.
- **Công cụ xử lý media độc lập**: Bổ sung cửa sổ FFmpeg Media Tools với bốn tab: Cắt video, Ghép video, Tách âm thanh/video và Ghép âm thanh vào video.
- **Xuất / nhập project CapCap**: Xuất project thành gói di động để sao lưu hoặc chuyển máy qua **Thêm → Xuất tài nguyên → Xuất tài nguyên…**. Chọn kèm video gốc để nhập lại từ **Launcher → Nhập dự án → Nhập gói CapCap…**; giữ phụ đề, giọng đọc, timeline, layer và cấu hình chỉnh sửa đã chọn. Nhận diện project đã có để tránh nhập trùng.
- **Xuất project CapCut Desktop (thử nghiệm)**: Thêm **Thêm → Xuất tài nguyên → Xuất sang CapCut…**, tạo draft mới để dựng tiếp trong CapCut. Giữ video, phụ đề sửa được, TTS, nhạc nền, các lớp chữ/logo, mask/blur, keyframe và thời lượng Fit Voice; một số hiệu ứng được chuyển gần tương đương.
- **Xuất tài nguyên theo nhóm**: Chọn riêng transcript gốc, phụ đề đã dịch, file giọng từng câu, track âm thanh, video và dữ liệu chỉnh sửa. Hiển thị số file/dung lượng dự kiến, xuất tài nguyên đã có mà không chạy lại dịch, TTS hoặc render.
- **Tùy chỉnh làm sạch bản chép lời Whisper**: Thêm hai lựa chọn giảm câu lặp và giảm phụ đề tự sinh trong khoảng im lặng, bật/tắt độc lập; có ngưỡng tương đồng văn bản và thời gian im lặng trong phần nâng cao.
- **Lật ngang video**: Thêm tùy chọn lật ngang trong Video Inspector, áp dụng cho xem trước và xuất video.

## ⚡ 2. Cải tiến & Tối ưu hiệu năng

- **Tối ưu xuất video FFmpeg**: Tận dụng tăng tốc phần cứng, đa luồng và sao chép luồng media tạm khi phù hợp để giảm xử lý mã hóa lại.
- **Cải thiện độ mượt của trình xem trước và timeline**: Tối ưu lớp phủ cho cập nhật tần số cao, dùng cache timeline và cải thiện đồng bộ khi thay đổi tốc độ video.
- **Đồng bộ Fit Voice giữa xem trước và xuất project**: Thống nhất cách quy đổi thời gian khi làm chậm hoặc giữ khung hình, giữ vị trí phụ đề, âm thanh và các layer khi xuất sang CapCut.
- **Giảm khoảng lặng thừa ở đầu/cuối giọng TTS**: Cắt khoảng lặng đủ dài bằng bộ lọc bảo thủ trước khi tính tốc độ và Fit Voice, giữ khoảng nghỉ bên trong câu và file giọng gốc trong cache.
- **Tách xử lý khỏi xuất video**: Có thể xử lý rồi lưu project trước, xuất video sau bằng phụ đề và giọng đọc đã tạo. Hàng đợi hỗ trợ dừng sau video hiện tại, dừng ngay và tùy chọn tự xuất sau xử lý.
- **Mở rộng hỗ trợ ngôn ngữ**: Bổ sung lựa chọn Hàn, Nhật, Thái, Nga, Pháp và Đức; lọc engine nhận dạng/giọng đọc theo ngôn ngữ, đồng bộ ngôn ngữ nghe thử và quy tắc dịch.
- **Điều chỉnh xử lý CapCut**: Mặc định TTS xử lý theo batch 30 câu và STT chia đoạn 10 phút, đồng thời chọn engine phù hợp với ngôn ngữ đầu vào/đầu ra.
- **Tiến độ tạo giọng rõ ràng hơn**: Popup hiển thị số câu đã hoàn thành/tổng số câu và phần trăm, tính cả câu lấy từ cache; giữ bộ đếm khi OmniVoice đang tạo câu tiếp theo.
- **Thuận tiện hơn khi cài extension**: Đóng gói extension cùng ứng dụng, thêm nút cài nhanh và đồng bộ logo CapCap. Cửa sổ riêng là mặc định; phân tích lại và dịch tiếp tục dùng chung phiên.
- **Chẩn đoán GPU và nhận diện người nói**: Bổ sung hướng dẫn khắc phục lỗi NVIDIA/CUDA và hiển thị mã người nói gốc cạnh tên trên giao diện.

## 🛠️ 3. Sửa lỗi quan trọng

- **ChatGPT trả lời nhưng ứng dụng không nhận được**: Cập nhật cách đọc giao diện ChatGPT mới, lấy đủ các khối phản hồi và báo lỗi khi không đọc được nội dung.
- **Prompt ChatGPT chỉ được điền mà chưa gửi**: Chờ nút gửi sẵn sàng và xác nhận tin nhắn đã được trang tiếp nhận trước khi chờ kết quả.
- **Mở thêm cửa sổ sau khi phân tích nhân vật**: Bước dịch tiếp quản cửa sổ phân tích, tránh tạo thêm cửa sổ cho mỗi bước hoặc mỗi lần phân tích lại.
- **Chat tạm thời Gemini chưa được bật đúng**: Bật và xác nhận Temporary Chat trước khi gửi. Nếu không xác nhận được, tác vụ báo lỗi thay vì gửi vào cuộc trò chuyện thường.
- **Phân tích xưng hô không chạy với đoạn ngắn**: Bỏ việc bỏ qua đoạn dưới ba câu và hiển thị nguyên nhân khi phân tích thủ công thất bại.
- **Vùng OCR trong Performance bị lệch hoặc làm đen khung hình**: Sửa kéo/đổi kích thước, lưu vùng chọn riêng theo video và cách hiển thị lớp OCR.
- **Dữ liệu video và hàng đợi không đồng bộ sau khi xóa**: Đối chiếu lại file còn trên đĩa, lịch sử và hàng đợi khi gặp file đang được sử dụng; ngăn thêm trùng video giữa Quality và Performance.
- **Phát xem trước không dừng đúng cuối video**: Đồng bộ lại vị trí phát và trạng thái timeline khi video kết thúc.
- **Tạo nhầm project khi nhập lại gói đã xuất**: Giữ mã nhận diện project qua các lần xuất/nhập, liên kết lại đường dẫn media và cho mở project đã có thay vì sao chép trùng dữ liệu.
- **Thông tin GPU lỗi làm mất lựa chọn tăng tốc**: Sửa đọc dung lượng VRAM và giữ khả năng chọn GPU khi chỉ phần thông tin hiển thị bị lỗi; bổ sung thông báo hướng dẫn khắc phục.
- **Nhãn phiên bản launcher còn hiển thị V8**: Cập nhật tiêu đề, hộp thông tin và dòng phiên bản sang CapCap V9 / Version 9.0.0.

Hướng dẫn: [Xuất / nhập project CapCap](docs/resource-packages.md) · [Xuất project CapCut](docs/capcut-draft-export.md) · [Dịch qua trình duyệt](browser_extension/README.md) · [OmniVoice](docs/omnivoice-audio-cpp.md) · [Quality / Performance](docs/performance-mode.md).

---

# RELEASE NOTES — V8.0.6.1

**Ngày phát hành: 20/10/2026**

## 🌟 1. Tích hợp ElevenLabs TTS
- **Hỗ trợ các model mới nhất**: Tích hợp các model tiên tiến (`eleven_turbo_v2_5`, `eleven_flash_v2_5`, `eleven_v4`, `eleven_v3`), tự động tối ưu hóa khi lồng tiếng tiếng Việt.
- **Quản lý tài khoản & Quota**: Hiển thị số ký tự đã sử dụng và tự động phân loại giọng khả dụng theo gói tài khoản (Free / Paid).
- **Trải nghiệm mượt mà**: Hỗ trợ nghe thử giọng trực tiếp và đồng bộ danh sách giọng chạy ngầm không gây giật lag giao diện.

## ⚙️ 2. Cải tiến giao diện Cài đặt (Settings)
- **Bố cục dạng Tab gọn gàng**: Chia thành 4 tab riêng biệt dễ quản lý: *Nhận dạng*, *Dịch thuật AI*, *ElevenLabs*, *CapCut TTS*.
- **Hướng dẫn tạo API Key trực quan**: Tích hợp sẵn hướng dẫn chi tiết các quyền cần cấp khi tạo API Key ElevenLabs (`Text to Speech`, `Voices`, `Voice collection`, `User`).

---

# RELEASE NOTES — V8.3

**Ngày phát hành: 11/10/2026**

## 🌟 1. Tính năng mới nổi bật
- **Giao diện tối ưu cho Video dọc (9:16)**: Tự động nhận diện video dạng dọc (TikTok, Shorts, Reels) để chuyển đổi không gian làm việc tối ưu; dàn ngang hàng nút Subtitle Inspector và thu gọn thanh công cụ Layer, nhường tối đa diện tích cho màn hình xem trước và Timeline.
- **Xuất file âm thanh độc lập (Export Audio)**: Bổ sung tùy chọn xuất riêng file giọng lồng tiếng (Voice), nhạc nền (BGM) hoặc bản phối tổng hợp trong menu Mở rộng.
- **Tạo lại giọng đọc từng câu tức thì**: Đánh dấu các câu phụ đề vừa sửa và cho phép tạo lại giọng đọc ngay tại câu đó mà không cần render lại toàn bộ dự án.
- **Mở khóa công cụ Layer độc lập**: Cho phép chèn và xuất video kèm các lớp Chữ, Logo, Làm mờ (Blur), Mặt nạ (Mask) ngay cả khi không có phụ đề.
- **Kéo thả phụ đề đa tầng trên Timeline**: Hỗ trợ di chuyển tự do các khối phụ đề giữa các dòng trên Timeline với cơ chế chống đè thông minh.
- **Nhập phụ đề SRT linh hoạt**: Hỗ trợ đọc các định dạng SRT phong phú và hiển thị thông báo trực quan nếu file phụ đề bị lỗi cú pháp thời gian.

## ⚡ 2. Cải tiến & Tối ưu hiệu năng
- **Tăng tốc tách giọng / tách nhạc bằng GPU**: Hỗ trợ tận dụng card đồ họa NVIDIA (CUDA) để tách giọng nói nhanh hơn, tối ưu bộ nhớ VRAM cho các dòng card phổ thông (6GB).
- **Mở ứng dụng và tải dự án mượt mà**: Khởi tạo trình phát ngầm thông minh, loại bỏ hoàn toàn hiện tượng đơ trắng màn hình hoặc thông báo "Not Responding" lúc mở dự án.
- **Tối ưu hiển thị Timeline & Sóng âm**: Tăng tốc độ vẽ sóng âm thanh, giúp thao tác cuộn chuột và phóng to/thu nhỏ dòng thời gian mượt mà, không giật lag.
- **Tinh gọn giao diện người dùng**: Gom nhóm các tính năng xuất phụ đề vào menu Mở rộng; thêm nút gập/mở thanh công cụ ở mép màn hình giúp mở rộng tối đa vùng làm việc khi cần.

## 🛠️ 3. Sửa lỗi quan trọng
- **Sửa triệt để lỗi mất âm thanh xem trước**: Khắc phục tình trạng video xem trước bị im lặng sau khi hoàn tất quy trình dịch thuật, hoặc âm thanh chạy tràn khi video kết thúc.
- **Khắc phục lỗi dịch thuật bị treo ở 99%**: Cập nhật tiến độ dịch thuật theo thời gian thực và sửa lỗi ngắt luồng đột ngột khi xử lý văn bản dài.
- **Đồng bộ chuẩn xác tốc độ giọng đọc**: Khắc phục lỗi lệch tốc độ giọng lồng tiếng giữa bảng chỉnh sửa câu và thanh Timeline.
- **Sửa lỗi xuất video có hiệu ứng**: Khắc phục lỗi xuất video khi áp dụng hiệu ứng làm mờ nền (Blur) hoặc các đoạn video có thay đổi tốc độ (Timewarp).
- **Chặn đè khối phụ đề trên Timeline**: Ngăn chặn việc kéo phụ đề vào khoảng trống nhỏ hơn độ dài câu gây đè nát câu bên cạnh.
- **Tắt hoàn toàn tác vụ ngầm khi đóng app**: Đảm bảo dọn dẹp sạch sẽ toàn bộ các tiến trình xử lý nền khi tắt phần mềm, tránh chiếm dụng tài nguyên máy tính.

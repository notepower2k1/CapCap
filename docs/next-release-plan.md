# Kế hoạch phát triển sau CapCap 9.3.0

Ngày cập nhật 13/12/2026

Các chức năng đã hoàn thành dưới đây được tổng hợp cho bản 9.4.0 ngày 13/12/2026. Xem [ghi chú phát hành](releases/9.4.0.md). Các mục chưa đánh dấu hoàn thành tiếp tục được theo dõi cho các đợt sau.

## Tiến độ và việc tiếp theo

| Chức năng | Trạng thái | Việc tiếp theo |
| --- | --- | --- |
| Tự tìm vùng phụ đề cho OCR và Blur (gồm đa vùng & Blur ôm khít) | Đã triển khai và kiểm thử trên `main` | Kiểm tra thêm video có nhiều vùng chữ khi có mẫu mới |
| Tối ưu RapidOCR và chọn chất lượng | Đã commit `158f68c` | Đo trên GPU khác trước khi mở rộng cách chia việc giữa GPU và CPU |
| Cảnh báo câu thiếu, rỗng hoặc có thể chưa dịch | Đã triển khai và kiểm thử trên `main` | Kiểm tra trạng thái báo cáo sau khi sửa và dịch lại |
| Xóa metadata nguồn khi xuất | Đã triển khai và kiểm thử trên `main` | Kiểm tra xuất thực tế qua hàng đợi Performance |
| Kiểm tra tên nhân vật và thay thế toàn series | Đã triển khai và kiểm thử trên `main` | Theo dõi phản hồi người dùng trên các series nhiều tập |
| Nhận diện ngôn ngữ trước khi chép lời | Đã thử Whisper Tiny INT8, tạm hoãn tích hợp | Bổ sung mẫu lời nói tự nhiên và video có nhạc nền |
| Phát hiện thoại bị bỏ sót | Đã triển khai và kiểm thử trên `main` | Tinh chỉnh ngưỡng VAD trên video nhiều nhạc nền khi có mẫu mới |
| Kết hợp OCR với STT (Hybrid OCR + STT & tùy chọn TextLayer cho chữ màn hình) | Đã triển khai và kiểm thử trên `main` | Kiểm chứng thêm trên video thực tế nhiều chữ tiêu đề |
| Từ điển phát âm theo series (mọi engine TTS) | Đã triển khai và kiểm thử trên `main` | Bổ sung từ điển mẫu nếu cần khi mở rộng engine mới |
| TTS theo cảm xúc (Emotion-aware TTS) | Đang lên kế hoạch | Thiết kế chỉ dẫn cảm xúc và kiểm tra chi phí/cache ở đợt tiếp theo |

Các thay đổi khác đã commit sau 9.3.0 gồm đóng gói model so giọng (`1c335d1`), hướng dẫn tương tác song ngữ (`a6ac1f5`), kích hoạt Supporter, chuông thông báo, hỗ trợ ưu tiên và tin nhắn riêng theo thiết bị (`bed7984`, `0c671ca`, `d233e5d`, `2247f9e`).

## Mục tiêu

- Giảm thao tác chọn ngôn ngữ và vùng OCR thủ công.
- Giữ tên nhân vật, thuật ngữ nhất quán giữa các tập trong series.
- Giúp phát hiện và sửa phần xử lý sai/thiếu mà không phải chạy lại cả video.
- Tận dụng UI hiện có, hạn chế thêm tab và tăng độ phức tạp của luồng chính.

## Đợt 1 — Phạm vi và tiến độ từng chức năng

### 1. Nhận diện ngôn ngữ trước transcript

Đã thử nghiệm độc lập. Tạm hoãn tích hợp để ưu tiên các công việc trong bảng tiến độ.

- [ ] Trích audio, lấy mẫu ở nhiều vị trí có giọng nói rồi nhận diện ngôn ngữ **trước khi chạy chép lời**.
- [ ] Tránh chỉ lấy phần mở đầu có nhạc hoặc im lặng; có thể tận dụng VAD để chọn mẫu.
- [ ] Khi kết quả đủ chắc chắn, truyền mã ngôn ngữ cụ thể cho engine STT.
- [ ] Hiển thị kết quả và cho phép chọn thủ công để ghi đè.
- [ ] Lưu kết quả theo project; vô hiệu cache khi nguồn audio hoặc cấu hình nhận diện liên quan thay đổi.
- [ ] Nếu kết quả chưa rõ hoặc video có nhiều ngôn ngữ, giữ Auto hoặc yêu cầu người dùng chọn thay vì ép một ngôn ngữ không chắc chắn.
- [ ] Kiểm tra khả năng hỗ trợ của engine trước khi truyền ngôn ngữ; không tự đổi ngôn ngữ đích.

**Điểm đã thống nhất:** mục đích là nhận diện trước để cung cấp ngôn ngữ cho STT, không chỉ hiển thị ngôn ngữ sau khi chép lời xong. Không mặc định coi bước nhận diện trước luôn chính xác hơn Auto của từng engine; cần thử nghiệm để tránh ép sai ngôn ngữ.

**UI đề xuất:** sử dụng vùng chọn ngôn ngữ nguồn hiện có, hiển thị kết quả nhận diện và cho sửa lựa chọn. Chưa chốt nút chạy riêng hay tự chạy khi bắt đầu quy trình.

#### Thử nghiệm Whisper Tiny INT8 — 05/12/2026

Đã chạy benchmark độc lập, chưa tích hợp vào workflow hay thay đổi bộ cài. Máy thử Intel Core i5-12400F, Sherpa ONNX 1.13.6, dùng CPU. Hai file ONNX tổng 102.793.173 byte, khoảng 103 MB (98 MiB), đã kiểm tra SHA-256 theo repository `csukuangfj/sherpa-onnx-whisper-tiny`, revision `65176e2deb88badc814a94058666cadccc29b61c`.

| Luồng CPU | Nạp model | Nhận diện ba mẫu, lượt đầu | Ba mẫu khi model đã nạp |
| --- | --- | --- | --- |
| 1 | 0,46 giây | 0,62 giây | 0,64 giây |
| 2 | 0,48 giây | 0,46 giây | 0,44 giây |
| 4 | 0,47 giây | 0,38 giây | 0,37 giây |

- Ba mẫu lấy từ audio có sẵn của project `savetik_io_7650431609044323635_61fbc53e`, tại khoảng 10%, 50%, 90% thời lượng. Mỗi cửa sổ dài 8 giây; sau VAD còn lần lượt 4,62 / 4,66 / 5,36 giây lời nói. Cả ba đều trả về `zh`, phù hợp ngôn ngữ khai báo của project.
- Đọc, chọn mẫu và VAD cho ba cửa sổ mất khoảng 0,53 giây trong lượt đo. Các số trên không bao gồm trích audio từ video hay thời gian tải model; chưa phải benchmark toàn workflow. Nạp model trong process mới, không xóa cache đĩa của Windows.
- Nhận đúng nhãn của 30/30 mẫu công khai Sherpa, mỗi ngôn ngữ một file; lặp ba lần ở mỗi cấu hình luồng CPU đều cho kết quả đúng. Bộ mẫu này chưa có tiếng Việt hoặc tiếng Thái; không dùng kết quả để tuyên bố độ chính xác tổng quát trên video người dùng.
- Đỉnh RAM toàn process benchmark khoảng 349–350 MiB, bao gồm Python, thư viện, dữ liệu mẫu và bộ nhớ suy luận; không phải toàn bộ là RAM tăng thêm khi tích hợp vào app.
- Kiểm tra âm thanh im lặng: gọi model trực tiếp vẫn trả về `nn`; VAD trả đúng không có vùng giọng nói. Bắt buộc kiểm tra có lời nói và xử lý kết quả không chắc chắn, không chỉ tin nhãn model.
- API đang thử trả về mã ngôn ngữ, chưa cung cấp xác suất trong kết quả gọi này. Không hiển thị phần trăm chắc chắn tự suy ra. Đối chiếu nhiều mẫu giúp phát hiện mâu thuẫn nhưng không đảm bảo loại bỏ mọi nhận diện sai.
- Hướng cần thử tiếp: mẫu thực tế tiếng Việt/Thái, ít lời, nhạc nền, nhiều ngôn ngữ và ngôn ngữ dễ nhầm. Chưa chốt model hoặc chính sách tự ép ngôn ngữ chỉ từ benchmark này.

Kết quả JSON và script thử nghiệm lưu cục bộ tại `temp/language_id_benchmark/`; model nằm tại `models/language_id/whisper-tiny-int8/`. Hai thư mục này không đưa vào Git. Nguồn mẫu/API: [Sherpa Language ID](https://k2-fsa.github.io/sherpa/onnx/spoken-language-identification/pretrained_models.html).

#### Thử nghiệm video đa ngôn ngữ tạo qua MCP — 05/12/2026

Theo yêu cầu người dùng, đã gọi MCP CapCap để tạo năm đoạn TTS bằng CapCut, xuất video và trích lại audio từ video đã xuất. Nội dung lần lượt tiếng Việt, Anh, Trung, Nhật và Thái. Video 1280×720, khoảng 63 giây, có nhãn từng ngôn ngữ và phụ đề để kiểm tra. Không dùng project gốc của người dùng để dựng video thử.

| Phạm vi lấy mẫu | Kết quả Tiny INT8, CPU 2 luồng |
| --- | --- |
| Toàn đoạn từng ngôn ngữ | 5/5 đúng |
| Mẫu 1 giây, ba vị trí mỗi ngôn ngữ | 13/15 đúng |
| Mẫu 3 giây, ba vị trí mỗi ngôn ngữ | 15/15 đúng |
| Mẫu 6 giây, ba vị trí mỗi ngôn ngữ | 15/15 đúng |

- Hai lỗi ở mẫu 1 giây: một mẫu tiếng Việt bị nhận thành tiếng Anh; một mẫu tiếng Thái bị nhận thành tiếng Nhật.
- Lấy ba cửa sổ 8 giây tại khoảng 10%, 50%, 90% video, lọc VAD rồi nhận diện: kết quả `en`, `ja`, `th`. Ba mẫu đủ phát hiện mâu thuẫn để đề nghị trạng thái đa ngôn ngữ trong trường hợp này, nhưng không liệt kê đủ năm ngôn ngữ.
- Quét các cửa sổ 6 giây liên tiếp tìm được đủ `vi`, `en`, `zh`, `ja`, `th`; 11/11 cửa sổ khớp ngôn ngữ có thời lượng lời nói lớn nhất trong cửa sổ. Đây là phân loại theo cửa sổ, không phải xác định chính xác mốc chuyển ngôn ngữ.
- Hướng đề xuất sau thử nghiệm: ưu tiên cửa sổ 6–8 giây có lời nói thay cho mẫu 1 giây; khi mẫu mâu thuẫn thì không tự ép một ngôn ngữ. Có thể nghiên cứu lấy thêm mẫu khi cần. Chưa chốt ngưỡng hoặc tích hợp vào workflow.
- Giới hạn: một giọng và một đoạn nội dung cho mỗi ngôn ngữ, các mẫu ngắn có thể chồng nhau; đây là TTS sạch. Chưa đại diện cho giọng nói tự nhiên, phương ngữ, thoại chồng, nhạc nền hoặc ngôn ngữ chuyển rất ngắn.

Artifact cục bộ: `output/language_id_mcp_demo/multilingual_capcut_tts.mp4`, `results.json`, `cases.json`, `segments.json`, `voice_jobs.json` và các script tái lập trong cùng thư mục. Thư mục `output` không đưa vào Git.

### 2. Tự tìm vùng phụ đề gốc

- [x] Chạy nền khi chọn OCR. Lấy 8 frame phân bố đều và 2 frame gần đầu, cuối video. Nếu chưa đủ tin cậy, lấy thêm mẫu, tối đa 20 frame khác nhau.
- [x] Chọn vùng chữ lặp lại theo vị trí, kích thước và tần suất. Ưu tiên chữ gần giữa theo chiều ngang và ở nửa dưới ảnh. Loại bớt tiêu đề, logo cố định.
- [x] Hiển thị vùng trên preview để kéo chỉnh. Nhấn chuột phải vào nút OCR để tìm lại. Khi chưa xác định được vùng phù hợp, giữ vùng hiện tại và báo người dùng chọn thủ công.
- [x] Lưu theo project, ưu tiên vùng chỉnh tay và bỏ qua kết quả cũ khi người dùng đổi video hoặc chỉnh vùng trong lúc quét.
- [x] Cho phép dùng **Tìm vùng phụ đề** trong Blur Inspector cả khi dùng STT. Chỉ di chuyển lớp Blur đang chọn và chưa khóa, không tự tạo lớp.
- [x] Kiểm tra trên ba video SaveTik và sáu video tạo bằng FFmpeg, gồm video dọc, hai dòng, watermark, chỉ có logo, khung trống và dòng phụ ở đầu/cuối video. Có thể chạy lại bằng `scripts/benchmark_subtitle_region.py`.

**Giới hạn hiện tại** — Một vùng cố định rộng 80–100% khung hình, dùng chung cho OCR và Blur. Có thể gộp hai dòng gần nhau. Hai vùng cách xa có điểm gần bằng nhau sẽ cần chọn thủ công. Chữ xuất hiện ngắn ngoài các frame mẫu có thể bị bỏ sót.

#### Chất lượng và tốc độ RapidOCR

- [x] Thêm **Chất lượng nhận dạng** dưới phần FPS khi chọn RapidOCR. Mặc định **Tiêu chuẩn**. Mức thấp hơn có thể bỏ sót chữ nhỏ hoặc mờ.
- [x] Lưu lựa chọn cho hàng đợi, dùng lại đúng mức của từng project và kiểm tra lại cache khi đổi mức. Giữ cache Tiêu chuẩn cũ.
- [x] Chỉ áp dụng kích thước đã chọn khi quét phụ đề. Không ảnh hưởng Windows Media OCR, tìm vùng tự động hoặc dịch chữ trên một frame.
- [x] Tối ưu chuẩn hóa ảnh bằng bảng tra cứu. Với PP-OCRv6 trên máy có một RTX 2060 6 GB, dùng GPU tìm chữ và CPU đọc chữ. Các GPU khác giữ cách xử lý trước đó.

Đo trên video `SaveTik.io_7650431609044323635.mp4` dài 5 phút 26 giây, RTX 2060 6 GB, PP-OCRv6 Small, lấy mẫu 2 FPS. Trong 652 frame, 281 frame cần chạy OCR. Thời gian bên dưới tính cho bước quét khi model đã nạp.

| Mức | Cạnh ngắn mục tiêu | Thời gian quét | Số câu trả về | Khớp chữ và cả hai mốc thời gian với bản gốc |
| --- | ---: | ---: | ---: | ---: |
| Nhanh | 224 px | 12,63 giây | 236 | 216/236 |
| Cân bằng | 416 px | 17,63 giây | 242 | 223/236 |
| Tiêu chuẩn | 736 px | 27,31 giây | 236 | 236/236 |

Bản gốc là kết quả RapidOCR trước tối ưu, mất khoảng 220 giây. Số câu trùng dùng để kiểm tra thay đổi đầu ra. Chưa có bản chép lời do người kiểm duyệt để tính độ chính xác. Chưa đổi sang PP-OCRv4 Mobile vì thử nghiệm chỉ nhanh hơn khoảng 6% so với PP-OCRv6 ở bước chia tải GPU và CPU, trước khi tối ưu chuẩn hóa ảnh.

### 3. Kiểm tra đồng nhất tên nhân vật + Find & Replace toàn series

Hai chức năng nên phát triển chung vì dùng cùng bộ tên chuẩn, quy tắc tìm và giao diện duyệt.

#### Kiểm tra đồng nhất tên

- [x] Mở rộng Bộ nhớ series với tên chuẩn và các tên gọi/biến thể được chấp nhận.
- [x] Đối chiếu bản dịch với tên và thuật ngữ đã lưu.
- [x] Liệt kê cách dịch đáng nghi cùng project, câu thoại và vị trí để kiểm tra.
- [x] Cho người dùng duyệt; không tự coi mọi tên khác nhau hoặc cách gọi khác nhau là lỗi.

#### Find & Replace toàn series

- [x] Chỉ tìm trong các project đã liên kết với series được chọn.
- [x] Cho xem trước kết quả theo từng tập, chọn câu/project rồi mới áp dụng.
- [x] Xác định rõ phạm vi thay thế, trước hết là nội dung phụ đề đã dịch; không thay trực tiếp video gốc.
- [x] Có bản sao để khôi phục khi sửa sai.
- [x] Đánh dấu các câu bị thay đổi cần tạo lại TTS và cập nhật trạng thái đánh giá liên quan.
- [x] Xử lý project đang mở hoặc đang chạy để tránh ghi đè dữ liệu mới hơn trên UI/worker.
- [x] Tách rõ cập nhật quy tắc trong bộ nhớ chung và áp dụng thay thế vào các bản dịch đã tồn tại.

**UI đề xuất:** đặt trong popup Bộ nhớ series, không thêm tab riêng. Chốt thêm cách tìm khớp từ/cụm từ, phân biệt hoa thường và biến thể trước khi triển khai.

### 4. Phát hiện phần chưa dịch

- [x] Đối chiếu transcript với phụ đề chính theo thời gian để tìm bản dịch thiếu toàn bộ, thiếu từng câu hoặc có nội dung rỗng. Bỏ qua khi dùng phụ đề gốc.
- [x] Tách cảnh báo thiếu rõ ràng khỏi gợi ý kiểm tra câu gần giống bản gốc hoặc còn chữ thuộc hệ chữ nguồn.
- [x] Hạn chế báo nhầm tên riêng, số, thuật ngữ và câu ngắn. Người dùng quyết định có cần sửa hay không.
- [x] Hiển thị trong **Đánh giá kết quả** và hỗ trợ **Đến vị trí** trên timeline.
- [x] Đánh dấu báo cáo cũ khi dữ liệu đầu vào thay đổi.
- [ ] Kiểm tra trên giao diện sau khi chỉnh thủ công và sau khi dịch lại, bao gồm câu đã gộp hoặc tách.

**Phạm vi:** kiểm tra độ đầy đủ của bản dịch dựa trên transcript đã có. Phát hiện lời nói bị thiếu ngay từ transcript là mục riêng ở đợt 2. Kết quả đánh giá tiếp tục mang tính tham khảo, không chặn export.

### 5. Xóa metadata nguồn khi export

- [x] Thêm **Xóa metadata nguồn** trong hộp thoại xác nhận xuất video, mặc định **tắt**.
- [x] Lưu theo project và truyền lựa chọn vào cấu hình hàng đợi Performance.
- [x] Bỏ tiêu đề, tác giả, bình luận, thời gian tạo và chương kế thừa từ nguồn.
- [x] Kiểm tra file xuất bằng FFmpeg và ffprobe ở ba chế độ phụ đề, lồng tiếng và cả hai, có kiểm tra hướng hiển thị và màu BT.709.
- [ ] Xuất hai project trong cùng hàng đợi với lựa chọn bật/tắt khác nhau rồi đối chiếu metadata từng file.

**Điểm đã thống nhất:** người dùng muốn thay đổi thông tin metadata nguồn. Đổi metadata hoặc hash file không đảm bảo tránh bị nhận diện cùng nội dung qua hình ảnh/âm thanh. Không phát triển một chức năng riêng mang tên “đổi vân tay” với cam kết đó.

Việc nhập metadata mới và sửa metadata của dự án CapCut nằm ngoài phạm vi hiện tại.

## Đợt 2 — Nghiên cứu và thử nghiệm trước khi đưa vào luồng chính

### 6. Phát hiện đoạn thoại bị bỏ sót

- [x] Đối chiếu vùng có giọng nói với khoảng thời gian transcript đã bao phủ.
- [x] Đánh dấu vùng nghi thiếu để người dùng nghe và xác nhận.
- [x] Thử nghiệm với nhạc có lời, tiếng nền, thoại ngắn và thoại chồng nhau để đánh giá báo nhầm.
- [x] Đưa cảnh báo vào Đánh giá kết quả; không tự thêm lời thoại chỉ từ tín hiệu VAD.

### 7. Hybrid OCR + STT

- [x] Bắt đầu bằng đối chiếu kết quả hai nguồn, hiển thị điểm khác biệt và cho duyệt phần cần bổ sung.
- [x] Thiết kế cách căn thời gian và giữ nguồn gốc của từng câu trước khi tự hợp nhất.
- [x] Xử lý phụ đề trên hình khác lời nói, chữ tiêu đề, nhiều ngôn ngữ và câu trùng lặp.
- [x] Hỗ trợ chuyển chữ trên màn hình đã bỏ qua thành `TextLayer` theo thời gian trên track `T1 Text` (tùy chọn, không tạo TTS).
- [ ] Đo chất lượng, thời gian xử lý và tài nguyên trước khi quyết định bật tự động.

**Phạm vi ban đầu:** trợ giúp đối chiếu và duyệt; chưa mặc định OCR hoặc STT luôn là nguồn đúng.

### 8. Emotion-aware TTS

- [ ] Lưu chỉ dẫn cảm xúc/cách đọc riêng với nội dung chữ hiển thị trên subtitle.
- [ ] Chỉ gửi chỉ dẫn cho engine/model có hỗ trợ; có cách xử lý khi engine không hỗ trợ.
- [ ] Cho nghe thử và tạo lại từng câu.
- [ ] Giữ và thể hiện các cảm thán/phản ứng có trong nội dung nguồn; không tự thêm câu cảm thán chỉ để làm giọng sinh động hơn.
- [ ] Kiểm tra tác động tới thời lượng, đồng bộ giọng, chi phí và khóa cache TTS.

## Đề xuất bổ sung — Chưa chốt đưa vào release

### Nhiều vùng chữ và kích thước Blur

- [x] Cho chọn một trong nhiều vùng OCR đề xuất khi phát hiện đa vùng phụ đề.
- [x] Dùng khung bao chữ thực tế cộng khoảng đệm cho Blur để che ít hình hơn, trong khi OCR vẫn giữ chiều rộng dự phòng.
- [x] Với chữ giới thiệu, tiêu đề hoặc chú thích ngoài lời thoại trong Hybrid OCR + STT, cho phép tạo `TextLayer` theo thời gian trên `T1 Text` mà không tạo TTS.

### Nhận dạng lại đoạn được chọn

- [ ] Chọn một khoảng thời gian và chạy lại STT bằng engine hiện tại hoặc engine khác.
- [ ] Xem kết quả trước khi thay thế; giữ phần còn lại của transcript.
- [ ] Cập nhật các dữ liệu phụ thuộc: nhãn speaker, bản dịch, TTS, ngữ cảnh và trạng thái đánh giá khi cần.
- [ ] Hỗ trợ sửa những vùng nghi thiếu được phát hiện ở đợt 2.

### Từ điển phát âm theo series

- [x] Mở rộng từ từ điển riêng của project sang quy tắc phát âm dùng chung giữa các tập trong Bộ nhớ series (ghi đè theo mục ở cấp project).
- [x] Giữ chữ hiển thị phụ đề độc lập với văn bản chuẩn hóa đưa vào TTS.
- [x] Áp dụng cho tất cả các engine TTS (Piper, Edge, CapCut, ElevenLabs, OmniVoice, VieNeu) và cập nhật chữ ký cache TTS khi từ điển đổi.

## Nguyên tắc triển khai và kiểm chứng

- Giữ ưu tiên cho lựa chọn/sửa đổi thủ công; đề xuất tự động phải cho kiểm tra và ghi đè.
- Lưu cấu hình và cache theo project, xử lý rõ khi thay nguồn hoặc đổi cấu hình.
- Bổ sung log đủ để điều tra: nguồn dữ liệu, phạm vi xử lý, kết quả áp dụng và nguyên nhân không thể xử lý; tránh đưa khóa API vào log.
- Các thao tác thay hàng loạt cần có xem trước, khôi phục và bảo vệ project đang xử lý.
- Kiểm tra luồng chạy riêng, toàn quy trình và Performance đối với chức năng có liên quan; xác định phạm vi MCP khi thiết kế từng mục.
- Với metadata: kiểm tra tag đầu ra, thời lượng, stream audio/video, xoay hình và hiển thị màu.
- Với các chức năng suy luận: thử video có nhạc mở đầu, ít lời, nhiều ngôn ngữ, không có phụ đề, nhiều vùng chữ và hội thoại nhiều người; ghi nhận sai số thay vì cam kết chính xác tuyệt đối.

## Tài liệu liên quan

- [Bộ nhớ series](series-memory.md)
- [Lưu tiến độ dịch](translation-recovery.md)
- [Khôi phục tạo giọng](tts-recovery.md)
- [Đánh giá kết quả](result-review.md)

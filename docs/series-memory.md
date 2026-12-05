# Bộ nhớ series

Dùng chung tên nhân vật, hồ sơ, quan hệ xưng hô, thuật ngữ và quy tắc dịch giữa nhiều video cùng series. Không cần gọi AI để lưu hoặc áp dụng bộ nhớ.

## Cách dùng

1. Mở video, tạo/nhập phụ đề. Phân tích hoặc chỉnh hồ sơ nhân vật trong **Ngữ cảnh → Duyệt & chỉnh sửa** nếu cần.
2. Ở tập đầu: chọn **Ngữ cảnh → Bộ nhớ series → Tạo series mới → Tạo series mới từ tập này**, nhập tên. Hồ sơ/xưng hô được lưu và dùng luôn cho tập hiện tại. Tóm tắt riêng của tập không được chép vào bộ nhớ chung.
3. Ở các tập tiếp theo: chọn series đã có, kiểm tra phần **Nhân vật này là ai trong series?**, rồi nhấn **Dùng cho tập này**. Tên, hồ sơ và quan hệ của nhân vật đã chọn được chép vào project; thuật ngữ và quy tắc chung được đưa vào hướng dẫn dịch.
4. Có thể gợi ý nhân vật khi tên trùng duy nhất. Gợi ý cần được xác nhận trước khi dùng; không suy đoán dựa vào số `SPEAKER_00`, `SPEAKER_01`. Nhân vật đã xác nhận trong project được nhớ lại khi mở popup.
5. **Thuật ngữ và quy tắc chung (tùy chọn)** mặc định thu gọn. Mở khi cần thêm tên riêng, thuật ngữ hoặc hướng dẫn dùng chung.
6. **Cập nhật bộ nhớ series** chỉ cập nhật thư viện dùng chung. Sau đó nhấn **Dùng cho tập này** nếu muốn áp dụng bản cập nhật vào tập hiện tại. Nếu tập có nhân vật mới, chọn tạo nhân vật mới trong series rồi nhấn Cập nhật trước.

Nút **Tạo series mới** luôn hỏi dùng series đã có hay tạo riêng; khi đã có series phù hợp, lựa chọn mặc định là dùng series đã có. Nếu vẫn chọn tạo mới, bộ nhớ mới độc lập và không ghi đè bộ nhớ cũ. Chưa có hồ sơ nhân vật thì có thể tạo series trống và bổ sung quy tắc/nhân vật trước khi dùng.

## Điều kiện trước khi dùng

- Phải có phụ đề/lời thoại trước. Nếu chưa có, nút Bộ nhớ series sẽ bị khóa và nhắc tạo hoặc nhập phụ đề.
- Muốn dùng xưng hô theo nhân vật: từng tập cần nhãn người nói trên các câu và chọn đúng nhân vật trong series. Nhãn gán thủ công hoặc nhập sẵn đều được chấp nhận; không bắt buộc chạy lại nhận diện nếu đã có nhãn.
- Hai checkbox trong tab Ngữ cảnh chỉ chọn công việc cho nút **Phân tích**. Chép lời/toàn quy trình và hàng đợi Performance chỉ dùng lại phân tích đã lưu phù hợp; không tự chạy nhận diện hoặc gọi AI lấy ngữ cảnh mới theo trạng thái checkbox. Khi chưa có phân tích, người dùng có thể chép lời trước, rồi nhấn Phân tích trước khi dịch.
- Thiếu toàn bộ hoặc một phần nhãn: popup hiện số câu còn thiếu và cho chọn **Nhận diện người nói cho tập này**, **Gán nhãn người nói thủ công**, hoặc **Chỉ dùng thuật ngữ và quy tắc chung**. Chạy nhận diện từ đây chỉ nhận diện người nói, không phân tích lại ngữ cảnh.
- Nếu đã có kết quả nhận diện, nút được đổi thành **Nhận diện lại người nói**, có tooltip nói rõ sẽ chạy lại cả tập và không bắt buộc. Khi tất cả câu có nhãn thì nút này được ẩn.
- Với OCR: hướng dẫn gán nhãn thủ công; không đề xuất chạy nhận diện âm thanh trong luồng OCR.
- Nếu một số người nói chưa chọn nhân vật series, phải quay lại chọn hoặc xác nhận chỉ dùng những nhân vật đã chọn. Các câu không có nhãn vẫn cần được người dùng kiểm tra xưng hô.
- Chế độ chỉ dùng quy tắc chung không chép hồ sơ/xưng hô từ series và không gửi hồ sơ theo speaker trong hướng dẫn dịch. Hồ sơ cục bộ được giữ để chỉnh sau. Lựa chọn này bị khóa nếu series chưa có thuật ngữ hoặc ghi chú chung.
- Ngôn ngữ đích phải khớp series. Đổi transcript, nhãn speaker hoặc ngôn ngữ sau khi mở popup sẽ yêu cầu mở lại. Các liên kết cũ không được tự coi là đã xác nhận.
- Không áp dụng khi luồng xử lý đang chạy. Các điều kiện thiếu nhãn hoặc chưa chọn nhân vật chỉ được kiểm tra lúc áp dụng; việc xem hoặc sửa thư viện vẫn được phép.

Muốn cập nhật hồ sơ/xưng hô dùng chung: chỉnh trong popup **Duyệt & chỉnh sửa**, mở lại **Bộ nhớ series**, kiểm tra nhân vật rồi **Cập nhật bộ nhớ series**. Các trường trống của tập mới không xóa thông tin đã có. Các hồ sơ hoặc xưng hô mâu thuẫn khi cùng liên kết tới một nhân vật sẽ bị từ chối để người dùng kiểm tra lại.

Ngữ cảnh mới được chấp nhận khi dịch được lưu vào project, kể cả các batch thành công trước khi một batch khác lỗi hoặc bị hủy. Sửa thủ công được giữ ưu tiên; AI chỉ đưa ra đề xuất nếu muốn thay nội dung đã duyệt. Xóa hết ngữ cảnh thủ công cũng xóa bản hướng dẫn cũ dùng khi gửi dịch. Thay đổi trong project chưa tự ghi vào thư viện series: vẫn cần nhấn **Cập nhật bộ nhớ series** để dùng ở tập sau. Phụ đề phụ không ghi đè hồ sơ/ngữ cảnh của phụ đề chính.

## Điều được giữ riêng

- Ngữ cảnh/tóm tắt riêng của từng tập không tự chép thành ghi chú series.
- Không tự đồng bộ các project khác khi lưu lại bộ nhớ chung. Project dùng bản sao của phiên bản đã áp dụng.
- Không đổi nhãn speaker, thời gian câu hoặc giọng TTS khi áp dụng. Giọng đọc vẫn theo thiết lập của project.
- Dữ liệu đã duyệt được dùng khi dịch toàn luồng, kể cả khi tắt phân tích ngữ cảnh tự động, nếu transcript, nhãn speaker và ngôn ngữ vẫn khớp lần áp dụng.
- Đổi transcript/nhãn speaker làm liên kết cũ mất hiệu lực; phải kiểm tra lại. Không tái áp dụng series khi chưa được xác nhận.
- Khi thay đổi nội dung hướng dẫn dịch, các chữ ký dịch/TTS được đánh dấu cần cập nhật theo cơ chế duyệt nhân vật hiện có. Không tự dịch hoặc tạo giọng lại.

**Bỏ liên kết series** gỡ phần quy tắc dùng chung khỏi project, giữ lại các hồ sơ đã chép để tiếp tục chỉnh sửa. **Xóa series** xóa bộ nhớ chung; những project đã áp dụng vẫn giữ bản sao của mình.

## Gợi ý nhân vật theo giọng

- Popup tự chuẩn bị mẫu từ âm thanh gốc và nhãn speaker hiện tại ở nền. Chọn tối đa bốn đoạn rõ của mỗi speaker, loại phần chồng với speaker khác, bỏ đoạn im lặng/quá ngắn và gom các câu ngắn trước khi trích đặc trưng giọng.
- Khi **Tạo series mới từ tập này** hoặc **Cập nhật bộ nhớ series**, mẫu giọng sẵn sàng của các nhân vật đã xác nhận được lưu cùng hồ sơ. Không tự ghi vào thư viện khi chỉ mở popup, nhận gợi ý hoặc nhấn Dùng cho tập này.
- Ở tập sau, giọng được đối chiếu với mẫu đã lưu và điền sẵn nhân vật có khả năng tương ứng. Cột Gợi ý theo giọng hiển thị **Khớp tốt**, **Cần kiểm tra**, **Nhân vật mới?**, hoặc **Chưa xác định**. Độ tương đồng trong tooltip không phải xác suất nhận diện đúng.
- Nhân vật có thể mới được chọn sẵn ở chế độ thêm mới khi đủ dữ liệu và không giống các nhân vật đã lưu mẫu. Nếu thư viện còn nhân vật chưa có mẫu giọng, kết quả kém tương đồng được giữ chưa xác định để tránh tạo trùng. Người dùng vẫn cần kiểm tra trước khi nhấn Cập nhật bộ nhớ series.
- Gợi ý theo giọng và theo tên cần được xác nhận chung trước khi dùng/lưu. Nếu hai nguồn khác nhau sẽ có ghi chú. Những lựa chọn người dùng sửa tay hoặc đã xác nhận trong project không bị kết quả so giọng về muộn thay thế.
- Lưu tối đa sáu mẫu từ các lần xác nhận cho mỗi nhân vật, chống thêm trùng mẫu. Không lưu âm thanh raw vào thư viện. Các mẫu vẫn có thể bị nhầm khi nhiều nhân vật do cùng diễn viên lồng tiếng, nhạc nền lớn hoặc đoạn nói quá ngắn.
- Series cũ chưa có mẫu giọng: mở tập đã liên kết và nhấn **Cập nhật bộ nhớ series** sau khi mẫu được chuẩn bị xong. Khi chờ, nút tạo/cập nhật tạm khóa để tránh lưu thiếu mẫu; vẫn có thể dùng bản đã lưu hoặc đóng popup.
- Model so giọng ERes2Net chạy cục bộ qua Sherpa ONNX, độc lập với Nemotron chia người nói. Model khoảng 40 MB đã kèm sẵn trong bộ cài; không cần tải thêm khi cài mới. Kiểm tra SHA-256 trước khi chạy. Có thể quản lý hoặc tải lại nếu thiếu ở Tài nguyên → Series Voice Matching. Không gửi mẫu giọng lên dịch vụ AI.
- Cache mẫu theo project tại `analysis/speaker_voiceprints.json`. Đổi audio, nhãn hoặc vùng lấy mẫu sẽ tính lại. Việc đóng popup yêu cầu hủy worker; không áp dụng kết quả cũ sang project khác.

Tham khảo API trích speaker embedding: [Sherpa ONNX speaker identification](https://github.com/k2-fsa/sherpa-onnx/blob/master/python-api-examples/speaker-identification.py); [3D-Speaker](https://github.com/modelscope/3D-Speaker). Các ngưỡng gợi ý hiện là ngưỡng bảo thủ ban đầu, chưa phải độ chính xác được kiểm định trên nhiều series.

## Lưu trữ

Thư viện nằm tại `<workspace>/series_memory/<UUID>.json`; ID nhân vật trong series là UUID độc lập với speaker của từng video. File được ghi nguyên tử, có phiên bản và khóa ghi để tránh hai cửa sổ ghi đè nhau. Lỗi dữ liệu/lỗi ghi không thay thế bản đang lưu.

Liên kết của project nằm trong `series_memory_binding` của project settings. Bản sao đã áp dụng nằm trong `analysis/characters.json` và hướng dẫn dịch của project. Không cần truy cập thư viện chung khi dịch một project đã áp dụng.

Chưa chia sẻ voice assignment TTS, chưa có tìm/thay thế hàng loạt toàn series hoặc đồng bộ đám mây. Thuật ngữ là hướng dẫn cho AI dịch, không phải thay chuỗi cứng trong subtitle.

## Kiểm thử

`tests/test_series_memory.py` kiểm tra nhãn speaker đảo giữa hai tập, quan hệ hai chiều, snapshot độc lập, liên kết cũ, ngôn ngữ, dữ liệu Unicode, lỗi lưu, xung đột phiên bản, khóa ghi, popup và tích hợp luồng dịch. Không gọi dịch vụ AI.

`tests/test_speaker_identity.py` kiểm tra so khớp vector, nhập mẫu thủ công, chống trùng, giới hạn mẫu, phần lời chồng nhau, cache, worker nền và việc chỉ ghi mẫu sau khi cập nhật. Có thêm smoke test thực tế bằng các đoạn khác nhau trong cùng video mẫu; chưa có benchmark xuyên tập với ground truth.

# Lưu tiến độ dịch theo batch

Không thêm cài đặt hoặc giao diện mới. Khi dịch AI chưa hoàn tất, mở lại cùng project rồi chạy dịch như bình thường để dùng các batch đã lưu.

## Phạm vi

- Dịch phụ đề AI qua GPT/Gemini Web và các API AI dùng chung bộ điều phối, cả tuần tự và song song.
- Luồng xử lý chính, dịch riêng phụ đề chính và dịch phụ đề phụ đều truyền thư mục project xuống tầng dịch.
- Lưu bản dịch sau khi kiểm tra đủ số câu hợp lệ, trước khi gửi tiến trình lên UI. File bị ghi dở, sai checksum hoặc thiếu câu không được tái sử dụng.
- Mỗi batch có file riêng tại `translation/batch_cache/<request signature>/`, ghi nguyên tử để tránh đè hoặc trộn dữ liệu giữa các worker. Xóa project sẽ xóa luôn cache trong project.

Google/Bing fallback vẫn theo cơ chế hiện tại; kết quả fallback không được ghi thành batch AI thành công. Nếu luồng đã hoàn tất bằng fallback và lưu bản dịch cuối, bản dịch cuối vẫn được sử dụng như trước.

`cache_root` cho phép lưu checkpoint riêng mà không ghi vào hồ sơ/ngữ cảnh của phụ đề chính; phụ đề phụ dùng đường dẫn này. Lời gọi không có cả `project_root` lẫn `cache_root` không lưu cache bền vững. Chế độ dịch chồng với ASR có thể lưu từng nhóm nhỏ riêng, nhưng checkpoint của nhóm nhỏ không thay thế checkpoint cho lần dịch toàn transcript.

## Điều kiện dùng lại

Khóa cache gồm transcript, nhãn speaker được gửi, ngôn ngữ nguồn/đích, dịch vụ/model/platform, preset, nội dung template, custom prompt, style và ngữ cảnh ban đầu. Khóa của từng batch còn gồm phạm vi câu, giới hạn output và ngữ cảnh giáp ranh được dựng lại từ các batch trước.

Đổi transcript hoặc cấu hình liên quan sẽ tạo vùng cache khác cho cả yêu cầu; đây là cách vô hiệu cache bảo thủ để tránh trộn bản dịch theo ngữ cảnh cũ. Đổi cách chia batch cũng có thể cần dịch lại các batch không còn khớp. Nếu chỉ chỉnh thời gian phụ đề, text đã lưu được gắn vào timestamp hiện tại.

Luồng chính kiểm tra thêm chữ ký cấu hình/ngữ cảnh trước khi dùng bản dịch cuối, để cache hoàn chỉnh không bỏ qua thay đổi preset, model hay speaker.

Dự án cũ chưa có chữ ký cấu hình mới có thể cần dịch lại một lần khi người dùng chạy lại bước dịch/quy trình. Việc chỉ mở project không tự chạy dịch.

## Ngữ cảnh và xưng hô

- Lưu kết quả phân tích ngữ cảnh tự động đã thành công để tránh phân tích lại cùng yêu cầu sau gián đoạn.
- Dựng lại ngữ cảnh giáp ranh và bộ nhớ tuần tự từ các batch dùng lại.
- Lưu cả đề xuất cập nhật ngữ cảnh đi kèm bản dịch và phiên bản ngữ cảnh được dùng lúc gửi. Khi dùng lại, phát lại qua cơ chế xác thực/commit hiện có và giữ các cảnh báo cần rà soát.
- Khôi phục lịch sử cập nhật đã chấp nhận khi ngữ cảnh gốc vẫn khớp; không khôi phục lịch sử đó để ghi đè hướng dẫn đã duyệt thủ công.
- Nếu yêu cầu toàn bộ không đủ câu và đã chuyển sang batch nhỏ, ghi nhớ phương án này cho lần chạy tiếp theo với cùng cấu hình chia batch.

## Tiến trình và chẩn đoán

Batch dùng lại vẫn phát callback với chỉ số gốc để cập nhật tiến trình và prefetch TTS. Tiến trình đếm số câu duy nhất đã hoàn thành, tránh báo 100% sớm khi batch phía sau xong trước hoặc khi có callback trùng.

Log nhận biết bằng `[Translation Cache] HIT batch=... cues=...`. Lỗi đọc/ghi checkpoint có log riêng và không tự gây fallback khi bản dịch AI vẫn hợp lệ. Lỗi dịch, hủy, retry định dạng và fallback giữ nguyên chính sách hiện tại.

## Kiểm thử

`tests/test_translation_batch_cache.py` kiểm tra dừng/chạy lại, batch song song hoàn thành lệch thứ tự, vô hiệu cache, file hỏng, lỗi ghi, khôi phục ngữ cảnh, tiến trình và luồng xử lý chính. Các test dùng AI mô phỏng, không gọi API thật.

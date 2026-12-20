# Chức năng hiện có của CapCap

CapCap là ứng dụng Windows biên tập và bản địa hóa video: chép lời/OCR, dịch, lồng tiếng, chỉnh phụ đề và layer, dựng recap, ghép mở đầu–kết thúc rồi xuất video. Các nhóm dưới đây chỉ liệt kê chức năng đang có trong giao diện và mã nguồn hiện tại.

## Mục lục

- [1. Dự án và màn hình khởi động](#1-dự-án-và-màn-hình-khởi-động)
- [2. Tài nguyên và model](#2-tài-nguyên-và-model)
- [3. Hàng đợi video (Performance)](#3-hàng-đợi-video-performance)
- [4. Quy trình xử lý: toàn bộ, từng bước, bỏ qua](#4-quy-trình-xử-lý-toàn-bộ-từng-bước-bỏ-qua)
- [5. Chép lời (STT) và OCR](#5-chép-lời-stt-và-ocr)
- [6. Dịch, prompt và cấu hình dịch song song](#6-dịch-prompt-và-cấu-hình-dịch-song-song)
- [7. Người nói và bộ nhớ series](#7-người-nói-và-bộ-nhớ-series)
- [8. Lồng tiếng (TTS) và trộn âm thanh](#8-lồng-tiếng-tts-và-trộn-âm-thanh)
- [9. Phụ đề](#9-phụ-đề)
- [10. Layer, bố cục và timeline](#10-layer-bố-cục-và-timeline)
- [11. Tóm tắt và recap](#11-tóm-tắt-và-recap)
- [12. Mở đầu, kết thúc và chuyển cảnh](#12-mở-đầu-kết-thúc-và-chuyển-cảnh)
- [13. Xem trước video, MPV và Frame Inspector](#13-xem-trước-video-mpv-và-frame-inspector)
- [14. Phím tắt và thao tác nhanh](#14-phím-tắt-và-thao-tác-nhanh)
- [15. Khôi phục và xử lý gián đoạn](#15-khôi-phục-và-xử-lý-gián-đoạn)
- [16. Đánh giá kết quả](#16-đánh-giá-kết-quả)
- [17. Xuất video, tài nguyên và CapCut](#17-xuất-video-tài-nguyên-và-capcut)
- [18. MCP (điều khiển bằng AI agent)](#18-mcp-điều-khiển-bằng-ai-agent)
- [19. Supporter và hỗ trợ](#19-supporter-và-hỗ-trợ)
- [20. Công cụ khác](#20-công-cụ-khác)
- [21. Danh mục nút giao diện CapCap theo màn hình](#21-danh-mục-nút-giao-diện-capcap-theo-màn-hình)
  - [21.1 Launcher - Màn hình dự án](#211-launcher---màn-hình-dự-án)
    - [Hộp thoại Giới thiệu / Trợ giúp](#hộp-thoại-giới-thiệu--trợ-giúp)
  - [21.2 Performance - Hàng đợi xử lý](#212-performance---hàng-đợi-xử-lý)
  - [21.3 Performance - Trình chỉnh sửa](#213-performance---trình-chỉnh-sửa)
  - [21.4 Quản lý tài nguyên](#214-quản-lý-tài-nguyên)
  - [21.5 Cài đặt chung (Settings)](#215-cài-đặt-chung-settings)
  - [21.6 Công cụ Media (Media Tools)](#216-công-cụ-media-media-tools)
  - [21.7 Supporter và liên hệ hỗ trợ](#217-supporter-và-liên-hệ-hỗ-trợ)
    - [Hộp thoại Supporter](#hộp-thoại-supporter)
    - [Hộp thoại Liên hệ / Hỗ trợ (gửi báo cáo)](#hộp-thoại-liên-hệ--hỗ-trợ-gửi-báo-cáo)
  - [21.8 Phản hồi, báo lỗi và thông báo](#218-phản-hồi-báo-lỗi-và-thông-báo)
    - [Hộp thoại Phản hồi & Báo lỗi (Feedback & Bug Report)](#hộp-thoại-phản-hồi--báo-lỗi-feedback--bug-report)
    - [Trung tâm thông báo (Notification Center)](#trung-tâm-thông-báo-notification-center)
  - [21.9 Hướng dẫn nhập môn (Onboarding)](#219-hướng-dẫn-nhập-môn-onboarding)
    - [Hộp thoại Chào mừng (Welcome)](#hộp-thoại-chào-mừng-welcome)
    - [Thẻ Quick Start trên Launcher (3 bước)](#thẻ-quick-start-trên-launcher-3-bước)
    - [Thẻ hướng dẫn trong trình chỉnh sửa (10 bước)](#thẻ-hướng-dẫn-trong-trình-chỉnh-sửa-10-bước)
    - [Lớp phủ hướng dẫn từng bước (Tour Overlay / Coachmark)](#lớp-phủ-hướng-dẫn-từng-bước-tour-overlay--coachmark)
    - [Màn hình khởi động (Splash Screen)](#màn-hình-khởi-động-splash-screen)
  - [21.10 Xuất video và các nút xuất trong trình chỉnh sửa](#2110-xuất-video-và-các-nút-xuất-trong-trình-chỉnh-sửa)
    - [Thanh công cụ và lệnh xuất](#thanh-công-cụ-và-lệnh-xuất)
    - [Hộp thoại Tóm tắt xuất (Export Summary)](#hộp-thoại-tóm-tắt-xuất-export-summary)
    - [Hộp thoại tiến trình xuất video](#hộp-thoại-tiến-trình-xuất-video)
    - [Hộp thoại tiến trình Pipeline AI (CapCap AI Pipeline)](#hộp-thoại-tiến-trình-pipeline-ai-capcap-ai-pipeline)
  - [21.11 Nhập/xuất dự án và tài nguyên](#2111-nhậpxuất-dự-án-và-tài-nguyên)
    - [Menu Nhập dự án trên Launcher](#menu-nhập-dự-án-trên-launcher)
    - [Hộp thoại chọn tài nguyên (ResourceSelectionDialog)](#hộp-thoại-chọn-tài-nguyên-resourceselectiondialog)
    - [Tiến trình xuất/nhập tài nguyên](#tiến-trình-xuấtnhập-tài-nguyên)
    - [Hộp thoại trùng dự án/gói](#hộp-thoại-trùng-dự-ángói)
    - [Hộp thoại Xuất sang CapCut (Experimental)](#hộp-thoại-xuất-sang-capcut-experimental)
- [22. Danh mục nút giao diện theo màn hình trong trình chỉnh sửa Quality](#22-danh-mục-nút-giao-diện-theo-màn-hình-trong-trình-chỉnh-sửa-quality)
- [23. Danh mục nút giao diện theo nhóm chức năng: quy trình chạy, tab ngôn ngữ, OCR/STT, dịch, ngữ cảnh, bộ nhớ series, TTS, từ điển, nhân bản giọng, nâng cao](#23-danh-mục-nút-giao-diện-theo-nhóm-chức-năng-quy-trình-chạy-tab-ngôn-ngữ-ocrstt-dịch-ngữ-cảnh-bộ-nhớ-series-tts-từ-điển-nhân-bản-giọng-nâng-cao)
  - [23.1 Quy trình chạy — Thanh tab quy trình và nút Generate](#231-quy-trình-chạy--thanh-tab-quy-trình-và-nút-generate)
    - [23.1.1 Hộp thoại Chọn bước xử lý](#2311-hộp-thoại-chọn-bước-xử-lý)
    - [23.1.2 Hộp thoại Quy trình AI CapCap (tiến trình)](#2312-hộp-thoại-quy-trình-ai-capcap-tiến-trình)
  - [23.2 Tab Ngôn ngữ](#232-tab-ngôn-ngữ)
    - [23.2.1 Trang Ngôn ngữ — Cặp ngôn ngữ và Phụ đề](#2321-trang-ngôn-ngữ--cặp-ngôn-ngữ-và-phụ-đề)
  - [23.3 OCR/STT](#233-ocrstt)
    - [23.3.1 Thanh công cụ xem trước và phủ OCR](#2331-thanh-công-cụ-xem-trước-và-phủ-ocr)
    - [23.3.2 Hộp thoại Trình dịch OCR](#2332-hộp-thoại-trình-dịch-ocr)
    - [23.3.3 Hộp thoại So sánh kết hợp OCR + STT](#2333-hộp-thoại-so-sánh-kết-hợp-ocr--stt)
    - [23.3.4 Hộp thoại Chép lời đoạn đã chọn](#2334-hộp-thoại-chép-lời-đoạn-đã-chọn)
    - [23.3.5 Cài đặt nhận dạng (tab Nhận dạng & Phụ đề trong Settings)](#2335-cài-đặt-nhận-dạng-tab-nhận-dạng--phụ-đề-trong-settings)
  - [23.4 Dịch](#234-dịch)
    - [23.4.1 Hộp thoại Cài đặt dịch và kiểm tra prompt](#2341-hộp-thoại-cài-đặt-dịch-và-kiểm-tra-prompt)
    - [23.4.2 Hộp thoại Ngữ cảnh hội thoại & xưng hô (chỉ xem)](#2342-hộp-thoại-ngữ-cảnh-hội-thoại--xưng-hô-chỉ-xem)
    - [23.4.3 Hộp thoại Bản dịch hiện có](#2343-hộp-thoại-bản-dịch-hiện-có)
    - [23.4.4 Hộp thoại tiến trình dịch](#2344-hộp-thoại-tiến-trình-dịch)
    - [23.4.5 Hộp thoại Viết lại phụ đề](#2345-hộp-thoại-viết-lại-phụ-đề)
    - [23.4.6 Hộp thoại Cài đặt — tab Dịch bằng AI](#2346-hộp-thoại-cài-đặt--tab-dịch-bằng-ai)
  - [23.5 Ngữ cảnh](#235-ngữ-cảnh)
    - [23.5.1 Trang Ngữ cảnh — điều khiển nhận diện và phân tích](#2351-trang-ngữ-cảnh--điều-khiển-nhận-diện-và-phân-tích)
    - [23.5.2 Hộp thoại Nhân vật & ngữ cảnh](#2352-hộp-thoại-nhân-vật--ngữ-cảnh)
    - [23.5.3 Hộp thoại Xem lại hồ sơ nhân vật & quy tắc xưng hô](#2353-hộp-thoại-xem-lại-hồ-sơ-nhân-vật--quy-tắc-xưng-hô)
  - [23.6 Bộ nhớ series](#236-bộ-nhớ-series)
    - [23.6.1 Hộp thoại Bộ nhớ series](#2361-hộp-thoại-bộ-nhớ-series)
    - [23.6.2 Bảng Đồng nhất tên & Tìm/Thay thế](#2362-bảng-đồng-nhất-tên--tìmthay-thế)
    - [23.6.3 Popup Kiểm tra nhãn người nói và xác nhận](#2363-popup-kiểm-tra-nhãn-người-nói-và-xác-nhận)
  - [23.7 TTS](#237-tts)
    - [23.7.1 Trang Giọng đọc — Thiết lập giọng và thời gian](#2371-trang-giọng-đọc--thiết-lập-giọng-và-thời-gian)
    - [23.7.2 Thư viện xem trước giọng đọc](#2372-thư-viện-xem-trước-giọng-đọc)
    - [23.7.3 Công cụ TTS trong tab Công cụ / thẻ câu](#2373-công-cụ-tts-trong-tab-công-cụ--thẻ-câu)
    - [23.7.4 Hộp thoại Trình chỉnh sửa phụ đề](#2374-hộp-thoại-trình-chỉnh-sửa-phụ-đề)
    - [23.7.5 Hộp thoại Cài đặt — tab ElevenLabs và các nút TTS](#2375-hộp-thoại-cài-đặt--tab-elevenlabs-và-các-nút-tts)
  - [23.8 Từ điển](#238-từ-điển)
    - [23.8.1 Nút mở Từ điển chuẩn hóa](#2381-nút-mở-từ-điển-chuẩn-hóa)
    - [23.8.2 Hộp thoại Từ điển chuẩn hóa](#2382-hộp-thoại-từ-điển-chuẩn-hóa)
  - [23.9 Nhân bản giọng](#239-nhân-bản-giọng)
    - [23.9.1 Hộp thoại Tạo bản sao giọng đọc](#2391-hộp-thoại-tạo-bản-sao-giọng-đọc)
  - [23.10 Nâng cao](#2310-nâng-cao)
    - [23.10.1 Trang Nâng cao — Log runtime](#23101-trang-nâng-cao--log-runtime)
    - [23.10.2 Music Layer (trong tab Âm thanh)](#23102-music-layer-trong-tab-âm-thanh)
    - [23.10.3 Hộp thoại Cài đặt — các nút dùng chung](#23103-hộp-thoại-cài-đặt--các-nút-dùng-chung)
  - [23.11 Ghi chú ẩn, loại bỏ và phần chưa xác minh](#2311-ghi-chú-ẩn-loại-bỏ-và-phần-chưa-xác-minh)
- [24. Tóm tắt, Recap Studio, mở đầu–kết thúc, trailer, ảnh bìa, chuyển cảnh, đánh giá kết quả và đề xuất AI](#24-tóm-tắt-recap-studio-mở-đầukết-thúc-trailer-ảnh-bìa-chuyển-cảnh-đánh-giá-kết-quả-và-đề-xuất-ai)
  - [Tab Tóm tắt (sidebar trái)](#tab-tóm-tắt-sidebar-trái)
  - [Recap Studio — hộp thoại “Dựng video recap”](#recap-studio--hộp-thoại-dựng-video-recap)
  - [Mở đầu và kết thúc — sidebar trái](#mở-đầu-và-kết-thúc--sidebar-trái)
  - [Thanh phần ghép và trình phát xem thử (vùng preview)](#thanh-phần-ghép-và-trình-phát-xem-thử-vùng-preview)
  - [Ảnh bìa — Inspector khi chọn Ảnh bìa](#ảnh-bìa--inspector-khi-chọn-ảnh-bìa)
  - [Trailer — Inspector khi chọn Trailer](#trailer--inspector-khi-chọn-trailer)
  - [Intro / Outro — Inspector khi chọn Intro hoặc Outro](#intro--outro--inspector-khi-chọn-intro-hoặc-outro)
  - [Chuyển cảnh — Inspector điểm nối và dùng chung cho Trailer/Recap](#chuyển-cảnh--inspector-điểm-nối-và-dùng-chung-cho-trailerrecap)
  - [Tab Đánh giá kết quả (sidebar trái)](#tab-đánh-giá-kết-quả-sidebar-trái)
  - [Hộp thoại Đánh giá kết quả](#hộp-thoại-đánh-giá-kết-quả)
  - [Hộp thoại Rút gọn phụ đề bằng AI](#hộp-thoại-rút-gọn-phụ-đề-bằng-ai)
  - [Hộp thoại Kiểm tra nội dung bằng AI](#hộp-thoại-kiểm-tra-nội-dung-bằng-ai)
  - [Hộp thoại xác nhận, nhập liệu và tiến trình dùng chung](#hộp-thoại-xác-nhận-nhập-liệu-và-tiến-trình-dùng-chung)
  - [Phần chưa xác minh](#phần-chưa-xác-minh)

## 1. Dự án và màn hình khởi động
- Launcher quản lý dự án gần đây, tạo/mở dự án, xóa dữ liệu dự án đã tạo (giữ video gốc và model đã tải), mở thư mục dự án; xóa dữ liệu đồng bộ cả Quality và Performance, giữ mục đang bị khóa kèm thông báo.
- Hai chế độ: Quality (trình biên tập đầy đủ có timeline, phát video) và Performance (hàng đợi gọn, preview khung tĩnh); mỗi video thuộc một chế độ, có thể chuyển từ hàng đợi sang Quality.
- Chọn CPU hoặc GPU (CUDA); có màn hình chào, hướng dẫn lần đầu (Người mới/Đã có kinh nghiệm), tour trên dự án mẫu, giao diện Anh/Việt và tự thích ứng video ngang/dọc.

## 2. Tài nguyên và model
- Quản lý tài nguyên hiển thị Đã cài/Chưa tải, lọc theo trạng thái, tải/xóa/tải lại model có tiến độ; SenseVoice, RapidOCR và giọng tiếng Việt mặc định dùng được ngay trên CPU.
- STT/OCR: Faster-Whisper các cỡ Base, Small, Medium, Turbo, Large-v3 (một số cỡ lớn chỉ chọn được ở chế độ GPU); SenseVoice; RapidOCR dùng bộ PP-OCRv6 tích hợp hoặc PP-OCRv4 tải thêm; Windows Media OCR dùng gói ngôn ngữ đã cài trong Windows.
- Người nói/series: Nemotron-3 nhận diện người nói ngoại tuyến (dùng gói GPU nếu có, CPU khi không có CUDA); ERes2Net khoảng 40 MB so giọng nhân vật qua Sherpa ONNX, đi kèm bộ cài và có thể tải lại trong Tài nguyên → Series Voice Matching.
- TTS: Piper giọng Việt/Anh ngoại tuyến; VieNeu-TTS v3 Turbo ONNX kèm MOSS tokenizer (tiếng Việt, nhân bản giọng); OmniVoice gốc GGUF Q8 đa ngôn ngữ cùng runtime audio.cpp CPU/Vulkan/CUDA (4 mức 8–32 bước); ElevenLabs (Turbo v2.5, Flash v2.5, v3, v4, v4 Turbo; tiếng Thái cần v3) và CapCut TTS dùng dịch vụ trực tuyến.
- Gói tăng tốc GPU CUDA 12.8 (khoảng 1,6 GB) dùng cho Whisper/OmniVoice và các tác vụ GPU; có thể tải trực tiếp trong Quản lý tài nguyên.

## 3. Hàng đợi video (Performance)
- Thêm nhiều video hoặc cả thư mục; thiết lập riêng cho từng video (ngôn ngữ, STT, dịch, giọng, kiểu phụ đề, layer, xuất); có thể xóa, đổi thứ tự, thử lại mục trong hàng đợi.
- Chạy tuần tự, mỗi video một tiến trình riêng; lưu project ở trạng thái đã xử lý, có thể tự xuất sau xử lý hoặc chọn nhiều video đã xử lý để xuất riêng mà không chạy lại nhận dạng/dịch/TTS.
- Dừng sau video hiện tại hoặc dừng ngay; xử lý lại mục lỗi/gián đoạn; video lỗi không chặn mục sau; hàng đợi được lưu và khôi phục khi mở lại.
- Trình biên tập Performance có bảng phụ đề ảo, preview khung tĩnh, layer inspector, vùng OCR kéo chỉnh và nút Đổi khung hình theo thời điểm.

## 4. Quy trình xử lý: toàn bộ, từng bước, bỏ qua
- Nút **Tạo (Generate)** chạy **Toàn bộ quy trình** (Chép lời → Dịch → Tạo giọng) hoặc mở **Từng bước**; quy trình chỉ chuẩn bị phụ đề/giọng đọc, chưa xuất MP4 cho đến khi bấm **Xuất**.
- **Chạy đến bước Chép lời**: Tự chép lời hoặc Nhập tệp chép lời (SRT); dừng sau bước này, dùng phụ đề gốc và bỏ qua dịch/TTS.
- **Chạy đến bước Dịch**: Tự dịch, Nhập tệp đã dịch hoặc Dùng phụ đề gốc (bỏ qua dịch và TTS).
- **Tạo giọng đọc / TTS**: chọn TTS hoặc **Bỏ qua** để giữ âm thanh gốc và vẫn xuất phụ đề.
- Khi chạy Toàn bộ quy trình, hộp thoại **Chọn bước xử lý** cho bật/tắt riêng Chép lời, Dịch, Tạo giọng; dòng gợi ý cho biết sẽ dùng lại bản chép lời/bản dịch sẵn có hay giữ âm thanh gốc, và phải chọn ít nhất một bước.

## 5. Chép lời (STT) và OCR
- STT âm thanh: SenseVoice, Faster-Whisper, CapCut STT (Web/PC, cần internet); có hai bộ lọc Whisper giảm câu lặp và phụ đề tự sinh trong khoảng im lặng, kèm ngưỡng tương đồng văn bản và thời gian im lặng trong phần nâng cao.
- OCR hình ảnh: RapidOCR (mức Nhanh/Cân bằng/Tiêu chuẩn) và Windows Media OCR (đa luồng, tự động hoặc chỉnh số luồng); tự tìm vùng phụ đề gốc, hỗ trợ nhiều vùng, kéo chỉnh vùng.
- Kết hợp OCR + STT để so sánh phụ đề trên hình với lời nói, lọc các đoạn khác nhau, xem/nghe lại từng đoạn rồi chọn nội dung giữ lại; có thể chuyển chữ giới thiệu/chú thích trên màn hình thành Text layer theo thời gian.
- Chép lời lại một đoạn bằng engine còn lại (vùng chọn + Alt OCR/Whisper); nhập SRT gốc; OCR Translator chụp vùng chữ trên khung hình để dịch/sao chép mà không sửa phụ đề hay timeline.

## 6. Dịch, prompt và cấu hình dịch song song
- Dịch qua Google/Bing (không cần key), Google AI Studio, OpenAI, DeepSeek, Ollama ngoại tuyến hoặc Trình duyệt AI trực tiếp; khi dịch vụ AI/web lỗi hoặc bị giới hạn sẽ tự dự phòng Google/Bing và giữ các batch đã thành công.
- **Trình duyệt AI trực tiếp**: dùng Gemini hoặc ChatGPT đã đăng nhập qua extension CapCap trên Chrome/Edge (có nút cài nhanh, mở tab web, quét model, chọn tài khoản Gemini); không cần API key. Sau khi cập nhật app cần Reload extension.
- **Tùy chọn phiên**: bật/tắt Temporary Chat (Gemini phải xác nhận được chế độ tạm trước khi gửi); chế độ tuần tự dùng lại cùng cửa sổ/tab cho phân tích, phân tích lại và dịch.
- **Dịch song song**: chọn **Batch đồng thời** 1 (tuần tự) hoặc 2/3/4 (song song, chat riêng). Mỗi batch song song dùng tab/cửa sổ riêng, tạo và xác minh chat mới trước mỗi batch, nhận cùng ngữ cảnh đã phân tích; kết quả giữ đúng thứ tự câu và cửa sổ cần được giữ hiển thị, không che kín.
- Preset theo thể loại, preset prompt cá nhân và prompt tùy chỉnh (hỗ trợ `{{source_lang}}`, `{{target_lang}}`, `{{context_guidance}}`); phụ đề phụ có prompt lưu riêng theo project; prompt chỉ áp dụng cho dịch AI, không đổi Google/Bing.
- Phân tích nhân vật, giới tính, vai vế và quy tắc xưng hô hai chiều; có thể duyệt/sửa trực tiếp, gửi phản hồi để phân tích lại (hoặc nhấn Enter) hay bỏ qua quy tắc; ngữ cảnh được duy trì qua các batch dài. Có thể dịch lại toàn bộ hoặc dịch lại câu/cụm câu đã chọn.

## 7. Người nói và bộ nhớ series
- Nhận diện người nói ngoại tuyến bằng Nemotron-3; gán/sửa nhãn thủ công, tô màu theo người nói, chuyển lời thoại giữa nhân vật, gán giọng riêng và chỉ định lại lời cho từng người nói.
- Bộ nhớ series dùng chung tên nhân vật, hồ sơ, quan hệ xưng hô, thuật ngữ và quy tắc dịch giữa các tập mà không cần gọi AI; tạo series từ tập hiện tại, chọn series và xác nhận nhân vật rồi **Dùng cho tập này**, hoặc **Cập nhật bộ nhớ series** để lưu thay đổi dùng cho tập sau.
- Gợi ý nhân vật theo giọng bằng mẫu giọng đã lưu (ERes2Net), hiển thị mức khớp để người dùng kiểm tra và xác nhận; không tự áp dụng gợi ý.
- Kiểm tra tên riêng/thuật ngữ chưa thống nhất giữa các tập, xem trước và chọn câu cần sửa, tìm & thay thế toàn series, khôi phục bản sao lưu; câu đã đổi được đánh dấu cần tạo lại giọng.
- Từ điển phát âm dùng chung trong bộ nhớ series; từng project có thể đặt cách đọc riêng để ghi đè quy tắc series.

## 8. Lồng tiếng (TTS) và trộn âm thanh
- Engine chính trong tab Giọng đọc: Piper, VieNeu, OmniVoice, CapCut, ElevenLabs; danh mục giọng và giọng đọc recap còn hỗ trợ Edge TTS. Có nghe thử giọng theo ngôn ngữ đích.
- Nhân bản giọng cho VieNeu/OmniVoice từ mẫu audio sạch 3–15 giây (tối đa 30 giây) kèm đúng lời thoại mẫu; lưu thành giọng dùng lại.
- Gán giọng theo người nói/câu, chỉnh tốc độ/cao độ/âm lượng; OmniVoice có 4 mức chất lượng; ElevenLabs có danh mục giọng, hạn mức tài khoản và giới hạn giọng theo gói; CapCut TTS chọn Web hoặc PC chạy nền (đều cần mạng).
- Tạo lại giọng từng câu ngay tại chỗ; khôi phục phần TTS còn thiếu sau lỗi/gián đoạn; tự cắt khoảng lặng thừa ở đầu/cuối giọng TTS trước khi tính tốc độ/khớp giọng.
- Đồng bộ thời gian: Tắt, Thông minh, Ưu tiên Timeline, Ép khớp, Nhịp đọc; Fit Voice kéo dài video hoặc giữ khung hình; Nhịp đọc có tùy chọn tự kéo dài video; có Khớp giọng đọc toàn bộ và Hoàn tác toàn bộ đóng băng.
- Trộn âm thanh 3 track gốc A1, lồng tiếng TS1, nhạc A2; preset trộn nhanh (Chỉ bản gốc → Chỉ lồng tiếng) và preset riêng; âm lượng track, mute, fade, tự giảm nền/nhạc khi có giọng đọc (ducking), thêm Music Layer độc lập; tách giọng/nhạc nền có tăng tốc GPU.
- Chọn chất lượng âm thanh xuất (Tiết kiệm 16 kHz mono / Tiêu chuẩn 48 kHz stereo / Cao 48 kHz stereo) áp dụng cho Xuất video và Xem trước nhanh; xuất riêng WAV giọng lồng tiếng, nhạc nền hoặc bản trộn đầy đủ.

## 9. Phụ đề
- Ba chế độ: Không phụ đề, Có phụ đề, Song ngữ; TS1 chính và TS2 phụ độc lập; TS2 lấy từ phụ đề gốc, nhập SRT hoặc dịch riêng, không tạo TTS thứ hai; chuyển chế độ không xóa dữ liệu đã có.
- Bảng 3 tab: Danh sách (tìm kiếm/lọc Tất cả, Chờ tạo TTS, Kéo dài), Chỉnh sửa (chữ, thời gian, người nói, giọng, tốc độ, tạo lại giọng, khôi phục thời gian), Công cụ (tìm/thay thế tất cả, nhập SRT, khớp giọng toàn bộ, hoàn tác đóng băng, mở Trình chỉnh sửa phụ đề và Từ điển chuẩn hóa).
- Trình chỉnh sửa phụ đề tập trung dạng bảng: sửa/xóa/khôi phục/tìm & thay thế nhiều câu, giữ thời gian, người nói và kiểu chữ; câu không đổi tiếp tục dùng cache giọng TTS cũ.
- Timeline cho kéo thả phụ đề nhiều dòng, tách/gộp/xóa, chống đè, hoàn tác/làm lại, khóa/ẩn track; kéo đổi vị trí phụ đề trực tiếp trên preview khi tạm dừng; phụ đề phụ có inspector riêng.
- Kiểu chữ: mẫu dựng sẵn (TikTok, YouTube, Short, Tùy chỉnh) và preset cá nhân, font, cỡ, màu, viền, bóng, hộp nền bo góc/độ mờ, hoạt ảnh, vị trí nhanh/tùy chỉnh, phụ đề một dòng kiểu Netflix, màu theo người nói; kiểu chính/phụ riêng, có sao chép kiểu và hoán đổi vị trí.
- **Tô sáng từ khóa thủ công**: bôi chọn chữ đã dịch trong ô phụ đề rồi bấm **Thêm tô sáng từ vùng chọn**, chọn màu Vàng/Lam/Lục/Hồng; bấm chip để xóa. Không còn tự động tô sáng từ khóa.

## 10. Layer, bố cục và timeline
- Layer chữ, logo/watermark, Blur, Mask, ảnh phủ, nền (màu/ảnh/nền mờ), nhạc/âm thanh; kéo di chuyển/đổi kích thước trên preview, khóa/ẩn, đổi thứ tự lớp phủ, hoàn tác/làm lại (Ctrl+Z/Ctrl+Y).
- Chuyển động watermark cho Logo/Chữ (tĩnh, 4 hướng, chéo, nảy DVD) kèm tốc độ; hiệu ứng vào/ra, fade âm thanh, opacity, keyframe.
- Blur gắn theo video hoặc bám theo thời gian phụ đề, nhiều vùng, khôi phục vùng blur ban đầu; Mask che màu/blur/pixelate; Blur nằm dưới phụ đề dịch.
- Bố cục video: mẫu Hook + Phụ đề, Tiêu đề + Part, Khung điện ảnh hoặc Tự do; lưu bố cục cá nhân (canvas, Fit/Fill, layer, kiểu phụ đề, chuyển động watermark), áp dụng/gỡ có hoàn tác; nền, lề, bo góc, đổ bóng, canvas/tỉ lệ tùy chỉnh, tự chỉnh layer.
- Video: Fit/Fill và kéo điểm lấy nét khi Fill, lật gương ngang, bộ lọc màu/ánh sáng (áp dụng cho preview và xuất); timeline nhiều track có thumbnail, waveform, chọn khoảng, khóa/ẩn/mute, phóng to/thu nhỏ.

## 11. Tóm tắt và recap
- Tab Tóm tắt tạo bản tóm tắt AI (ý chính, nhân vật), gợi ý hook và kịch bản recap theo thời lượng mục tiêu; sửa/tạo lại lời dẫn.
- Recap Studio do AI đề xuất cảnh và lời dẫn; ghép từng đoạn với cảnh nguồn, chỉnh điểm cắt, tránh trùng cảnh, khôi phục điểm cắt tự động, chọn giọng tiếng Việt, tạo giọng từng đoạn.
- Xem trước recap, xử lý lệch thời lượng hình/lời dẫn (giữ khung cuối hoặc thêm khoảng lặng), dựng MP4, lưu bản xem trước; mở recap thành dự án mới và tạo phụ đề từ lời dẫn.
- Recap dùng chung bộ chuyển cảnh và preview điểm nối với phần ghép video.

## 12. Mở đầu, kết thúc và chuyển cảnh
- Tab Mở đầu và kết thúc bật/tắt Ảnh bìa, Trailer, Intro, Outro; kéo hoặc dùng ↑/↓ đổi thứ tự các phần mở đầu (Outro cố định cuối); lưu/dùng lại preset.
- Ảnh bìa: nhập ảnh hoặc chụp khung tại playhead, xuất JPG/PNG riêng hoặc chèn đầu video với thời lượng tùy chỉnh.
- Trailer: nguồn video chính hoặc video ngoài (cắt, âm lượng, Fit/Fill); với video chính có thể đánh dấu cảnh thủ công hoặc nhờ AI gợi ý (bản nháp cần duyệt), cắt/xóa/đổi thứ tự cảnh, chọn tiếng gốc/lồng tiếng, bật/tắt phụ đề.
- Intro/Outro: video hoặc ảnh, cắt đầu/cuối, đặt thời lượng ảnh, âm lượng, Fit/Fill; báo thiếu tệp nguồn.
- Chuyển cảnh: cắt thẳng, mờ dần, chuyển qua đen/trắng, hòa tan; đặt thời lượng, hòa âm giữa hai đoạn, áp dụng tất cả; xem thử điểm nối.
- Xem riêng từng phần, xem trước các phần ghép, xem tổng thời lượng phần ghép; xuất gồm video chính và các phần đang bật.

## 13. Xem trước video, MPV và Frame Inspector
- Quality phát video thời gian thực bằng libmpv (gpu-next/gpu, dự phòng Qt) kèm âm thanh đồng bộ; kéo playhead/scrub trên timeline cập nhật preview; hỗ trợ phát/tạm dừng, zoom/fit khung và xem trực tiếp phụ đề, logo, blur, mask, chữ, nền.
- Khi tạm dừng, chọn phụ đề hoặc layer để kéo di chuyển/đổi kích thước trực tiếp trên preview; khi Fill có thể kéo khung để dời vùng lấy nét.
- **Xem trước khung hình chính xác (Frame Preview)**: dựng khung tại playhead kèm phụ đề, kiểu chữ, bộ lọc, tỷ lệ/Fit-Fill; tự cập nhật khi sửa dữ liệu và có nút **Mở xem trước khung hình lớn** để soi chi tiết.
- **Xem trước nhanh 5 giây (Fast Preview)**: xuất thử đoạn 5 giây quanh playhead với kiểu chữ, âm thanh trộn và layer đang bật để kiểm tra trước khi xuất.
- Performance không khởi tạo MPV/timeline: dùng preview khung tĩnh, nhập thời điểm và bấm **Đổi khung hình**; Blur/Mask trên frame tĩnh chỉ là bản gần đúng, file xuất dùng renderer đầy đủ.

## 14. Phím tắt và thao tác nhanh
- **Ctrl+Z / Ctrl+Y**: hoàn tác/làm lại thao tác layer và timeline (dùng chung lịch sử, cũng có nút Hoàn tác/Làm lại trên timeline).
- **Ctrl+[ / Ctrl+]**: đặt mốc đầu/cuối vùng chọn tại playhead khi timeline không phát; **Esc** xóa vùng chọn.
- **Ctrl + lăn chuột**: phóng to/thu nhỏ timeline; **Esc** đóng popup/tour hoặc thoát chế độ Soi giao diện.
- **F1**: mở hướng dẫn trong app; **Shift+F1**: bật/tắt chế độ Soi giao diện để bấm vào từng nút xem giải thích.
- Giữ **Ctrl/Shift** để chọn nhiều câu phụ đề hoặc nhiều video trong hàng đợi; nhấn **Enter** trong ô phản hồi phân tích nhân vật để phân tích lại.

## 15. Khôi phục và xử lý gián đoạn
- **Dịch**: khi chưa xong, mở lại cùng project và chạy dịch như bình thường để dùng lại các batch hợp lệ đã lưu (dịch chính, dịch phụ, tuần tự/song song). Cache chỉ dùng lại khi transcript, nhãn người nói, ngôn ngữ, provider/model, preset, prompt và ngữ cảnh còn khớp; đổi cấu hình sẽ dịch lại phần không khớp; kết quả fallback Google/Bing không được ghi thành batch AI thành công.
- **TTS**: chạy lại sẽ giữ âm thanh đã tạo thành công nếu nội dung, giọng và tham số không đổi; tạo lại câu thiếu, file WAV lỗi/cắt dở hoặc im lặng. Tiến độ được lưu nguyên tử khoảng mỗi giây và khi kết thúc/hủy; CapCut TTS tự thử tải lại file lỗi mà không tạo lại giọng; không tự thử lại yêu cầu ElevenLabs có tính phí. Đây là khôi phục khi chạy lại, không tự động chạy tiếp sau khi mất điện.
- **Hàng đợi/dự án**: mục đang chạy bị gián đoạn sẽ được đánh dấu khi mở lại để **Xử lý lại** hoặc xuất lại từ dữ liệu đã xử lý; file JSON ghi qua file tạm rồi thay thế, hàng đợi lỗi được giữ thành bản sao.
- **Phụ đề/dữ liệu**: khôi phục thời gian câu về lần chạy thành công gần nhất; gộp hybrid lưu bản sao lưu để khôi phục bản chép lời trước; thay thế phụ đề toàn series có bản sao lưu để khôi phục.

## 16. Đánh giá kết quả
- Quét phụ đề, thời lượng giọng, layer và tài nguyên; phân mức Cần xem lại / Gợi ý, lọc theo nhóm, nhảy đến vị trí.
- Cảnh báo câu thiếu/rỗng/có thể chưa dịch, lời nói có thể chưa chép, chữ tràn/đọc nhanh, giọng chồng/vượt khung, layer lỗi thời gian/ngoài canvas, thiếu font/tệp/dung lượng.
- Kết quả chỉ để tham khảo, không chặn xuất và không tự sửa dữ liệu; dữ liệu đổi sẽ đánh dấu cần đánh giá lại.
- Rút gọn phụ đề bằng AI: chọn câu, tạo đề xuất theo batch, duyệt trước khi áp dụng, giữ thời gian/người nói, có hoàn tác/làm lại và tự đánh giá lại.

## 17. Xuất video, tài nguyên và CapCut
- Xuất MP4 từ Tóm tắt xuất: độ phân giải, FPS, tỷ lệ/canvas, Fit/Fill, nén Cân bằng/Thấp, chất lượng âm thanh; dùng NVENC/Quick Sync/AMF nếu có, dự phòng CPU; tự giải phóng VRAM trước khi xuất và chia đoạn khi cần.
- Xuất kèm phụ đề (không/có/song ngữ), layer, âm thanh trộn và mở đầu/kết thúc đang bật; có thể xuất chỉ với layer mà không cần phụ đề/giọng; tùy chọn xóa metadata nguồn (tiêu đề, tác giả, bình luận, chương); hủy xuất không làm hỏng dự án.
- Xuất tài nguyên theo nhóm (transcript gốc, phụ đề dịch, TTS từng câu, track âm thanh/video đã xuất, media, dữ liệu chỉnh sửa) hoặc tạo gói CapCap; không đóng gói API key, model hay cache.
- **Nhập gói CapCap** trên launcher: gói phải có video gốc; project trùng `project_uuid` hoặc gói trùng mã sẽ hỏi mở project sẵn có thay vì nhập trùng và không ghi đè project đang có.
- **Xuất project CapCut Draft (thử nghiệm)**: tạo draft mới giữ video, phụ đề sửa được, TTS, nhạc nền, layer chữ/logo/ảnh, Blur/Mask, Fit Voice, căn khung, lật gương, fade và keyframe; không chuyển filter/LUT, chỉnh màu hay animation có sẵn.
- **Nhập gói project vào CapCut…** trên launcher: chép gói đã xuất sang thư mục draft CapCut ở máy/thư mục khác, chép media và liên kết lại đường dẫn media/font trên máy đích. Đây không phải chức năng nhập project CapCut tùy ý về timeline CapCap.

## 18. MCP (điều khiển bằng AI agent)
- CapCap có MCP server cục bộ chạy qua stdio, dùng cùng quy trình xử lý video và có thể chạy khi đóng editor; cài thư viện tùy chọn bằng `requirements-mcp.txt`, cấu hình client chạy `app/mcp_server.py`; dùng model/provider trong môi trường/`.env`, riêng Trình duyệt AI vẫn cần trình duyệt kết nối.
- Công cụ: `capcap_inspect_video`, `capcap_list_resources`, `capcap_extract_audio`, `capcap_extract_subtitles`, `capcap_separate_audio`, `capcap_transcribe`, `capcap_translate`, `capcap_generate_voice`, `capcap_export`, `capcap_process_video`, `capcap_job_status`, `capcap_cancel_job`.
- Truyền đường dẫn tuyệt đối; tác vụ trả `job_id` để theo dõi tiến độ hoặc hủy, chạy tuần tự trong một server; kết quả ghi dưới `%LOCALAPPDATA%\CapCap\mcp` (hoặc `--data-dir`) và giữ trên đĩa kèm `log_path`.
- Có thể tái dùng asset đã trích xuất nếu video/input chưa đổi; chọn provider dịch, OCR (`rapidocr`/`winocr` kèm vùng chữ nhật) và CapCut Web/PC theo từng job; `capcap_process_video` hỗ trợ phụ đề, lồng tiếng hoặc cả hai.

## 19. Supporter và hỗ trợ
- Nút Supporter trên launcher: kích hoạt key CCSP-…, xem trạng thái/hạn dùng/mã bản cài đặt, làm mới hoặc gỡ key khỏi máy; mỗi key một bản cài đặt, lưu mã hóa DPAPI; không cần đăng nhập Google, tính năng xử lý video cơ bản vẫn miễn phí.
- Chuông thông báo ở launcher và editor: khi key còn hạn, xác minh online và có quyền `updates` sẽ hiển thị bản phát hành mới, tin admin, trạng thái phiếu hỗ trợ; **tin nhắn riêng gửi theo mã bản cài đặt vẫn có thể hiển thị khi chưa kích hoạt key**. Không tự tải/cài đặt, không bật popup, không polling liên tục; làm mới thủ công hoặc mở lại app.
- Hỗ trợ ưu tiên gửi câu hỏi/góp ý, tùy chọn đính kèm log gần nhất (xem/sửa trước khi gửi, che bí mật); không gửi video/project; giới hạn 5 báo cáo/key trong 24 giờ.
- Phản hồi thường qua GitHub Issues/trang cộng đồng; tab Nâng cao hiển thị log runtime, xuất/xóa log.

## 20. Công cụ khác
- **Công cụ Media** độc lập: Cắt/Trích đoạn video (kể cả tách video dài thành nhiều đoạn), Ghép video, Tách âm thanh/video, Ghép âm thanh vào video.
- **Từ điển chuẩn hóa phát âm** theo project (từ viết tắt, từ nước ngoài): ghi đè quy tắc series cùng tên, áp dụng cho TTS và không đổi chữ phụ đề.
- **OCR Translator** độc lập để dịch nhanh chữ trên khung hình; **Nhân bản giọng** cho VieNeu/OmniVoice; **Trình chỉnh sửa phụ đề** dạng bảng; **Xem trước nhanh 5 giây**.
- Thống kê sử dụng chạy nền ẩn danh (không gửi tên file, đường dẫn, lời thoại, video; có thể tắt trong `settings.json`), không có giao diện thống kê trong app.

## 21. Danh mục nút giao diện CapCap theo màn hình

Phụ lục này liệt kê các nút và control bấm được trong phạm vi Launcher, hàng đợi/trình chỉnh sửa Performance, quản lý tài nguyên, Cài đặt, Công cụ Media, Supporter/hỗ trợ/phản hồi/thông báo, hướng dẫn nhập môn, xuất video và nhập/xuất dự án - tài nguyên.

Quy ước: cột **Nút** ghi nhãn hiển thị bằng tiếng Việt; trong ngoặc là khóa/nhãn tiếng Anh gốc khi nhãn thay đổi theo trạng thái hoặc khi mã nguồn dùng chuỗi tiếng Anh. Các hộp thoại chọn tệp/thư mục mặc định của hệ điều hành không được liệt kê lại.

### 21.1 Launcher - Màn hình dự án

| Nút | Tác dụng và điều kiện |
|---|---|
| **CPU** | Chọn chế độ xử lý CPU cho dự án mới. |
| **GPU (Khuyến nghị)** / **GPU (Không khả dụng)** | Chọn chế độ xử lý GPU; nhãn chuyển thành "GPU (Không khả dụng)" và không chọn được khi máy không đáp ứng. |
| **+ Dự án mới** | Tạo dự án mới trong chế độ Quality; đổi thành **Thêm video** khi workspace là Performance. |
| **Thêm video** | Phiên bản của nút tạo dự án khi workspace là Performance; mở luồng thêm video vào hàng đợi. |
| **Nhập dự án** | Mở menu nhập dự án, gồm **Nhập gói CapCap…** và **Nhập gói CapCut đã xuất…** (xem thêm mục 21.11). |
| **Thẻ dự án** (biểu tượng/tiêu đề dự án) | Control bấm tùy biến: bấm trái để chọn và mở dự án trong Quality khi dự án hợp lệ và đang bật mở; thẻ dự án thuộc Performance bị chặn mở và hiển thị gợi ý dùng **Mở trong Quality** trong hàng đợi. |
| **Xóa** | Nút trên thẻ dự án; xóa dự án khỏi danh sách dự án gần đây. |
| **Công cụ Media** | Mở hộp thoại Công cụ Media (cắt/ghép/tách/ghép âm thanh - video). Gợi ý: "Cắt video, ghép nối video, tách hoặc ghép âm thanh & video". |
| **Quản lý tài nguyên** | Mở màn hình Quản lý tài nguyên để tải/cập nhật/tải lại các gói mô hình và công cụ. |
| **Xóa dữ liệu video** | Xóa dữ liệu dự án đã tạo và bộ nhớ đệm xem trước video; không đụng tới video nguồn, mô hình đã tải, giọng Piper, tệp CUDA hay tài nguyên ứng dụng. Bị chặn khi trình chỉnh sửa đang bận; mở hộp thoại xác nhận **Có** / **Không**. |
| **Có** / **Không** | Hai nút trong hộp thoại xác nhận **Xóa dữ liệu video**: **Có** thực hiện dọn dữ liệu, **Không** hủy thao tác. |
| **Mở thư mục dự án** | Mở thư mục chứa các dự án CapCap. Gợi ý: "Mở thư mục dự án CapCap". |
| **Giới thiệu / Trợ giúp** | Mở hộp thoại thông tin/trợ giúp của CapCap. |
| **Supporter** / **Supporter · Đang hiệu lực** / **Supporter · Kiểm tra key** | Mở hộp thoại Supporter; nhãn thay đổi theo trạng thái kích hoạt/kiểm tra key. |
| **Bắt đầu nhanh** | Mở hoặc tiếp tục thẻ Quick Start hướng dẫn nhập môn trên Launcher. |

Ghi chú Launcher: các nhãn **Không có bản xem trước**, **Đang mở dự án...**, **Đang chuẩn bị workspace...**, **Đang chuẩn bị môi trường và phần cứng...** là trạng thái/no-preview, không phải nút. Khi thiếu tài nguyên, thông báo thiếu tài nguyên chỉ hiển thị thông tin.

#### Hộp thoại Giới thiệu / Trợ giúp

| Nút | Tác dụng và điều kiện |
|---|---|
| **Hướng dẫn tương tác** | Mở hướng dẫn tương tác của CapCap. |
| **Đóng** | Đóng hộp thoại thông tin/trợ giúp. |

### 21.2 Performance - Hàng đợi xử lý

| Nút | Tác dụng và điều kiện |
|---|---|
| **Thêm video** (Add videos) | Thêm một hoặc nhiều video vào hàng đợi Performance. |
| **Thêm thư mục** (Add folder) | Thêm toàn bộ video trong thư mục được chọn vào hàng đợi. |
| **Cấu hình** (Configure) | Mở trình chỉnh sửa Performance cho mục đang chọn; bấm đúp vào hàng trong bảng cũng mở Cấu hình. |
| **Mở trong Quality** (Open in Quality) | Chuyển dự án đang chọn sang Quality và gỡ khỏi hàng đợi Performance; dùng khi cần chỉnh sửa đầy đủ trong Quality. |
| **Xóa** (Remove) | Gỡ mục đang chọn khỏi hàng đợi; khả dụng khi có mục được chọn và không bị khóa bởi tác vụ đang chạy. |
| **Di chuyển lên** (Move up) | Đưa mục đang chọn lên một vị trí trong hàng đợi; điều kiện có mục được chọn và chưa ở đầu hàng. |
| **Di chuyển xuống** (Move down) | Đưa mục đang chọn xuống một vị trí; điều kiện có mục được chọn và chưa ở cuối hàng. |
| **Xử lý lại** (Process again; nội bộ Retry) | Chạy lại mục đang chọn trong hàng đợi. |
| **Tự động xuất video sau khi xử lý** (Automatically export video after processing) | Ô chọn: khi bật, video sẽ tự xuất sau khi xử lý xong. |
| **Xử lý hàng đợi** (Process queue; nội bộ Start queue) | Bắt đầu xử lý tuần tự các mục trong hàng đợi; không khả dụng khi hàng đợi trống hoặc đang chạy. |
| **Xuất video đã chọn** (Export selected videos) | Xuất các video đang được chọn trong hàng đợi; điều kiện có mục được chọn. |
| **Dừng sau video hiện tại** (Stop after current video) | Yêu cầu dừng hàng đợi sau khi hoàn tất video đang chạy; điều kiện hàng đợi đang xử lý. |
| **Dừng ngay** (Stop now) | Dừng hàng đợi ngay lập tức; điều kiện hàng đợi đang xử lý. |

Bảng hàng đợi hiển thị các cột **Video**, **Trạng thái**, **Cấu hình**, **Tiến trình / đầu ra** (không phải nút). Bấm đúp vào một hàng là thao tác mở **Cấu hình**.

### 21.3 Performance - Trình chỉnh sửa

| Nút | Tác dụng và điều kiện |
|---|---|
| **Quay lại Launcher** (Back to Launcher) | Đóng trình chỉnh sửa Performance và quay về Launcher. |
| **Đổi khung hình** (Change frame) | Chọn/đổi khung hình tĩnh dùng cho xem trước và xử lý Performance; điều kiện dự án đã có video. |
| **Xóa** (Delete) | Xóa layer đang chọn trong danh sách layer của trình chỉnh sửa Performance; điều kiện có layer được chọn. |
| **Thêm lớp nhạc** (Add Music Layer) | Mục trong menu thêm layer (nút thêm layer) để thêm lớp nhạc nền; hiển thị trong trình chỉnh sửa Performance. |
| **Tạo lại giọng đã chọn** (Regenerate selected voice) | Tạo lại giọng TTS cho đoạn/giọng đang chọn; điều kiện có đoạn/giọng được chọn và cấu hình giọng khả dụng. |

Ghi chú: dòng **Static preview — animations are not played** (xem trước tĩnh — hoạt ảnh không được phát) là nhãn thông tin, không phải nút. Performance editor dùng chung các nút xuất, tiến trình và thanh công cụ được liệt kê tại các mục 21.8 và 21.10; các nút riêng của trình chỉnh sửa Quality không thuộc phạm vi phụ lục này.

### 21.4 Quản lý tài nguyên

| Nút | Tác dụng và điều kiện |
|---|---|
| **Tài nguyên** (Resources) | Tab danh sách tài nguyên mô hình/công cụ. |
| **OmniVoice** | Tab quản lý tài nguyên/giọng OmniVoice. |
| **Tất cả** (All) | Bộ lọc hiển thị toàn bộ tài nguyên. |
| **Đã cài đặt** (Installed) | Bộ lọc chỉ hiện tài nguyên đã cài đặt. |
| **Chưa tải xuống** (Not downloaded) | Bộ lọc chỉ hiện tài nguyên chưa tải xuống. |
| **Nút tiêu đề nhóm** (mũi tên ▾/▸) | Thu gọn hoặc mở rộng nhóm tài nguyên (ví dụ Tài nguyên CPU, Tài nguyên GPU, Tài nguyên nhận diện người nói). Điều kiện: nhóm đang hiển thị trong tab. |
| **Tải xuống** (Download) | Tải tài nguyên tương ứng vào thư mục đích. Nút có nhãn động theo tài nguyên, ví dụ **Tải xuống Whisper**, **Tải xuống GPU Pack**, **Tải xuống SenseVoice**, **Tải xuống Rapid OCR**, **Tải xuống Speaker Model**, **Tải xuống Voices**, **Tải xuống VieNeu Models**; điều kiện tài nguyên chưa cài và có thể tải tự động. Gợi ý: "Tải tài nguyên này vào thư mục đích". |
| **Đang tải xuống...** (Downloading...) | Nhãn trạng thái của nút tải trong lúc đang tải; nút không dùng để tải lại trong lúc này. |
| **Tải lại** (Re-download) | Tải lại/cập nhật tài nguyên đã cài đặt. Điều kiện: tài nguyên ở trạng thái đã cài hoặc cần tải lại. |
| **Mở trang tải xuống** (Open Download Page) | Mở trang tải xuống bên ngoài cho tài nguyên cần tải thủ công; điều kiện tài nguyên có trang tải tương ứng. |
| **Mở thư mục lưu trữ** (Open Storage Folder) | Mở thư mục lưu trữ tài nguyên đã tải; điều kiện thư mục lưu trữ khả dụng. |
| **Làm mới** (Refresh) | Quét lại danh sách và trạng thái tài nguyên. |
| **Đóng** (Close) | Đóng cửa sổ Quản lý tài nguyên. |

Ghi chú: **Không có tài nguyên nào khớp bộ lọc này.** là thông báo rỗng, không phải nút. Nút tải/cài đặt bị vô hiệu hóa trong lúc tác vụ tương ứng đang chạy. Tab **OmniVoice** dùng chung cơ chế nút tải xuống/tải lại/làm mới/đóng và nút thu gọn nhóm.

### 21.5 Cài đặt chung (Settings)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Nhận dạng giọng nói** (Transcription) | Tab cấu hình nhận dạng/chép lời. |
| **Dịch AI** (AI Translation) | Tab cấu hình dịch bằng AI, nhà cung cấp và Web AI. |
| **ElevenLabs** | Tab cấu hình nhà cung cấp giọng ElevenLabs. |
| **CapCut** | Tab cấu hình xuất CapCut. |
| **Quản lý tài nguyên** (Manage Resources) | Mở màn hình Quản lý tài nguyên từ tab Nhận dạng giọng nói. |
| **Giảm cụm từ lặp lại** (Reduce repeated phrases) | Ô chọn tùy chọn nâng cao nhằm giảm cụm từ lặp lại trong quá trình chép lời. |
| **Giảm phụ đề bịa trong khoảng lặng** (Reduce made-up subtitles during silence) | Ô chọn tùy chọn nâng cao nhằm giảm phụ đề tự tạo trong khoảng lặng. |
| **Nâng cao** (Advanced) | Tùy chọn/nút mở rộng hoặc thu gọn nhóm thiết lập nâng cao (theo tab, khi có hiển thị). |
| **Quét tài khoản** (Scan Accounts) | Quét tài khoản Web AI đang dùng; khu vực tài khoản Gemini chỉ hiển thị khi nền tảng là Gemini, còn gợi ý tài khoản ChatGPT hiển thị khi nền tảng là ChatGPT. Nhãn có thể chuyển sang trạng thái đang quét. |
| **Quét mô hình** (Scan Models) | Quét danh sách mô hình khả dụng từ Web AI; nhãn chuyển thành **Đang quét...** (Scanning...) khi đang quét. |
| **Trò chuyện tạm thời / Không lưu lịch sử trò chuyện (tránh rối lịch sử)** (Temporary chat / Do not save chat history (prevents chat clutter)) | Ô chọn chế độ trò chuyện tạm thời/không lưu lịch sử khi dùng Web AI. |
| **Cài đặt tiện ích nhanh** (Quick Install Extension) | Mở/cài đặt nhanh tiện ích trình duyệt cho Web AI. |
| **Mở tab Web AI** (Open Web AI Tab) | Mở tab Web AI trên trình duyệt để đăng nhập/chuẩn bị phiên. |
| **Kiểm tra kết nối** (Test Connection) | Kiểm tra kết nối cấu hình dịch/Web AI hiện tại và hiển thị trạng thái. |
| **Đồng bộ giọng từ ElevenLabs** (Sync voices from ElevenLabs) | Đồng bộ danh sách giọng ElevenLabs; nhãn có thể hiển thị **🔄 Đồng bộ giọng từ ElevenLabs** hoặc chuyển thành **Đang đồng bộ...** (Syncing...) khi đang chạy. |
| **Mở thư mục giọng nói** (Open Voices Folder) | Mở thư mục chứa giọng đã tải/cấu hình cho ElevenLabs. |
| **Duyệt...** (Browse...) | Chọn thư mục dự án CapCut trong tab CapCut. |
| **Lưu** (Save) | Lưu các thiết lập rồi đóng hộp thoại Cài đặt. |
| **Hủy** (Cancel) | Đóng hộp thoại Cài đặt mà không lưu thay đổi. |

### 21.6 Công cụ Media (Media Tools)

Tên cửa sổ: **Công cụ Media — Cắt, Ghép & Âm thanh/Video** (Media Tools — Split, Merge & Audio/Video).

| Nút | Tác dụng và điều kiện |
|---|---|
| **Tách / Cắt video** (Split / Trim Video) | Tab cắt hoặc cắt tỉa video. |
| **Ghép video** (Merge Videos) | Tab ghép nhiều video thành một. |
| **Tách âm thanh / video** (Separate Audio / Video) | Tab tách âm thanh/khỏi video. |
| **Ghép âm thanh + video** (Mux Audio + Video) | Tab ghép luồng âm thanh và video. |
| **Theo thời lượng mỗi đoạn** (By segment duration) | Nút chọn chế độ cắt theo độ dài mỗi đoạn; chỉ trong tab Tách / Cắt video. |
| **Chia đều các phần** (By equal parts) | Nút chọn chế độ chia video thành các phần bằng nhau; chỉ trong tab Tách / Cắt video. |
| **Cắt khoảng thời gian (Bắt đầu → Kết thúc)** (Trim range (Start → End)) | Nút chọn chế độ cắt theo khoảng thời gian; chỉ trong tab Tách / Cắt video. Ba chế độ loại trừ lẫn nhau. |
| **1m**, **5m**, **15m**, **30m**, **60m**, **120m** | Các nút đặt nhanh thời lượng mỗi đoạn; hiển thị/khả dụng trong chế độ Theo thời lượng mỗi đoạn. |
| **Duyệt...** (Browse...) | Mở hộp chọn video đầu vào hoặc thư mục đầu ra tùy vị trí, trong từng tab. |
| **Bắt đầu cắt** (Start Split) | Bắt đầu cắt/cắt tỉa video; điều kiện đầu vào hợp lệ và không có tác vụ đang chạy. |
| **+ Thêm video** (+ Add Videos) | Thêm video vào danh sách ghép trong tab Ghép video. |
| **Di chuyển lên** (Move Up) | Đưa video đang chọn lên một vị trí trong danh sách ghép; điều kiện có mục được chọn và chưa ở đầu. |
| **Di chuyển xuống** (Move Down) | Đưa video đang chọn xuống một vị trí; điều kiện có mục được chọn và chưa ở cuối. |
| **Xóa** (Remove) | Gỡ video đang chọn khỏi danh sách ghép; điều kiện có mục được chọn. |
| **Xóa hết** (Clear) | Xóa toàn bộ danh sách ghép; điều kiện danh sách không rỗng. |
| **Bắt đầu ghép** (Start Merge) | Bắt đầu ghép các video trong danh sách; điều kiện danh sách hợp lệ (đủ video) và không có tác vụ đang chạy. |
| **Bắt đầu tách** (Start Extract) | Bắt đầu tách âm thanh/video; điều kiện đầu vào hợp lệ và không có tác vụ đang chạy. |
| **Bắt đầu ghép luồng** (Start Mux) | Bắt đầu ghép luồng âm thanh + video; điều kiện đầu vào âm thanh/video hợp lệ và không có tác vụ đang chạy. |
| **Cắt đầu ra theo luồng ngắn hơn (-shortest)** (Trim output to the shorter stream (-shortest)) | Ô chọn trong tab Ghép âm thanh + video; khi bật sẽ cắt đầu ra theo luồng ngắn hơn. |
| **Hủy** (Cancel) | Dừng/hủy tác vụ media đang chạy; khả dụng khi có tác vụ đang xử lý. |
| **Mở thư mục đầu ra** (Open Output Folder) | Mở thư mục chứa tệp đầu ra; điều kiện đã có thư mục/đầu ra. |
| **Đóng** (Close) | Đóng hộp thoại Công cụ Media; nếu đang có tác vụ chạy, ứng dụng hỏi xác nhận thoát (Confirm Exit) trước khi đóng. |

### 21.7 Supporter và liên hệ hỗ trợ

#### Hộp thoại Supporter

| Nút | Tác dụng và điều kiện |
|---|---|
| **Kích hoạt key** (Activate key) | Gửi key Supporter đã nhập để kích hoạt; điều kiện có key hợp lệ trong ô nhập. |
| **Làm mới** (Refresh) | Làm mới trạng thái kích hoạt/key Supporter. |
| **Xóa key** (Remove key) | Xóa key/activation hiện có; điều kiện đã có key/kích hoạt. |
| **Trang web Supporter** (Supporter website) | Mở trang web Supporter. |
| **Liên hệ / Hỗ trợ** / **Liên hệ / Hỗ trợ ưu tiên (Supporter)** (SupportReportButton) | Mở hộp thoại gửi hỗ trợ/báo cáo; nhãn và trạng thái thay đổi theo trạng thái Supporter (ưu tiên hỗ trợ khi Supporter đang hiệu lực). |
| **Chuông thông báo** (biểu tượng 🔔) | Mở Trung tâm thông báo; điều kiện luôn hiển thị, có thể kèm chỉ báo thông báo chưa đọc. |
| **Trợ giúp** (biểu tượng ?) | Mở trợ giúp ngữ cảnh của hộp thoại Supporter. |
| **Đóng** (Close) | Đóng hộp thoại Supporter. |

#### Hộp thoại Liên hệ / Hỗ trợ (gửi báo cáo)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Kiểm tra quyền** (Check permission) | Kiểm tra quyền/điều kiện cần thiết để gửi hỗ trợ và cập nhật trạng thái cho phép gửi. |
| **Gửi** (Send) | Gửi báo cáo/yêu cầu hỗ trợ; điều kiện nội dung hợp lệ và đã kiểm tra quyền, không bị vô hiệu hóa khi đang gửi. |
| **Đính kèm log gần đây (tùy chọn)** (Attach recent log (optional)) | Ô chọn đính kèm log gần đây vào báo cáo. |
| **Đóng** (Close) | Đóng hộp thoại liên hệ/hỗ trợ. |

### 21.8 Phản hồi, báo lỗi và thông báo

#### Hộp thoại Phản hồi & Báo lỗi (Feedback & Bug Report)

| Nút | Tác dụng và điều kiện |
|---|---|
| **💾 Xuất tệp log** (Export Log File) | Xuất log gần đây ra tệp; điều kiện có log để xuất. |
| **📂 Mở thư mục log (tạm)** (Open Log Folder (temp)) | Mở thư mục log tạm; điều kiện thư mục log tồn tại/khả dụng. |
| **🚀 Mở GitHub Issues** (Open GitHub Issues) | Mở trang GitHub Issues của dự án trong trình duyệt. |
| **Liên hệ / Hỗ trợ ưu tiên (Supporter)** (priority support button) | Mở kênh liên hệ/hỗ trợ ưu tiên; dành cho trạng thái Supporter. |
| **Mở trang cộng đồng** (Open community page) | Mở trang cộng đồng trong trình duyệt. |
| **Đóng** (Close) | Đóng hộp thoại Phản hồi & Báo lỗi. |

#### Trung tâm thông báo (Notification Center)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Chuông thông báo** (biểu tượng 🔔) | Mở/đóng Trung tâm thông báo; điều kiện luôn hiển thị trên thanh công cụ, có thể hiển thị số/chỉ báo chưa đọc. |
| **Làm mới** (biểu tượng xoay vòng ↻ trong popup) | Tải lại danh sách thông báo. |
| **Đánh dấu tất cả đã đọc** (Mark all as read) | Đánh dấu toàn bộ thông báo là đã đọc; điều kiện có thông báo chưa đọc. |
| **Hàng thông báo** (tiêu đề/nội dung — control bấm tùy biến) | Chọn/mở chi tiết thông báo và cập nhật trạng thái đã đọc; điều kiện danh sách có thông báo. |
| **Sao chép key Supporter** (Copy Supporter key) | Sao chép key Supporter trong thông báo vào bộ nhớ tạm; hiển thị khi thông báo có key Supporter. |
| **Tải bản cập nhật** (Download update) | Mở/tải bản cập nhật; hiển thị khi thông báo là bản cập nhật có liên kết tải. |
| **Đóng** (Close) | Đóng popup Trung tâm thông báo. |

### 21.9 Hướng dẫn nhập môn (Onboarding)

#### Hộp thoại Chào mừng (Welcome)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Tôi mới dùng CapCap** (I'm new to CapCap) | Chọn lộ trình người mới, bắt đầu Guided Setup và mở hướng dẫn nhập môn trên Launcher. |
| **Tôi đã biết CapCap** (I already know CapCap) | Đánh dấu người dùng đã có kinh nghiệm, dùng Standard Workspace và vào làm việc không qua hướng dẫn người mới. |

Ghi chú: bộ chọn ngôn ngữ trong hộp thoại Chào mừng là hộp chọn (combo), không phải nút; khi đổi ngôn ngữ, giao diện Launcher được dịch lại theo lựa chọn.

#### Thẻ Quick Start trên Launcher (3 bước)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Nút số bước 1, 2, 3** (numbered pills) | Control bấm tùy biến để chuyển tới bước tương ứng; điều kiện thẻ hướng dẫn đang mở. Các bước: **Bước 1: Chế độ xử lý (CPU sẵn sàng)**, **Bước 2: Tài nguyên cốt lõi**, **Bước 3: Thử video mẫu**. |
| **Tiếp →** (Next →) | Chuyển sang bước kế tiếp; điều kiện chưa phải bước cuối. |
| **Mở Quản lý tài nguyên** (Open Manage Resources) | Mở màn hình Quản lý tài nguyên từ bước Tài nguyên cốt lõi. |
| **Mở dự án mẫu** (Open Sample Project) | Mở dự án/video mẫu đi kèm từ bước Thử video mẫu; nếu không tìm thấy video mẫu sẽ báo "Không tìm thấy video mẫu đi kèm." (Bundled sample video was not found.). |
| **Thu gọn** / **Mở rộng** (Collapse / Expand) | Thu gọn hoặc mở rộng nội dung thẻ hướng dẫn. |
| **Hiện nút** (Show Button) | Hiện lại nút Quick Start nổi khi thẻ/nút đang bị ẩn hoặc thu gọn. |
| **Bỏ qua** (Skip) | Bỏ qua hướng dẫn nhập môn. |
| **Đóng** (nút ×) | Đóng thẻ hướng dẫn trong phiên hiện tại. |

#### Thẻ hướng dẫn trong trình chỉnh sửa (10 bước)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Nút số bước 1–10** (numbered pills) | Control bấm tùy biến để chuyển tới bước tương ứng; điều kiện thẻ hướng dẫn trong trình chỉnh sửa đang mở. Các bước thuộc nhóm Workspace 1/3…3/3 và Workflow 1/5…5/5 (Workflow 5/5: Xuất video). |
| **Tiếp →** (Next →) | Sang bước hướng dẫn kế tiếp; điều kiện chưa phải bước cuối. |
| **Mở dự án mẫu** (Open Sample Project) | Mở dự án mẫu đi kèm để thực hành; hiển thị ở bước có hành động mẫu. |
| **Thu gọn** / **Mở rộng** (Collapse / Expand) | Thu gọn hoặc mở rộng nội dung thẻ hướng dẫn. |
| **Hiện nút** (Show Button) | Hiện lại nút Quick Start nổi để mở lại hướng dẫn. |
| **Bỏ qua** (Skip) | Bỏ qua hướng dẫn nhập môn trong trình chỉnh sửa. |
| **Đóng** (nút ×) | Đóng thẻ hướng dẫn trong phiên hiện tại. |

#### Lớp phủ hướng dẫn từng bước (Tour Overlay / Coachmark)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Đóng** (biểu tượng ×) | Đóng lớp phủ hướng dẫn/thoát tour; phím Esc cũng đóng lớp phủ theo hành vi thoát tour. |
| **Bỏ qua bước** (Skip step) | Bỏ qua bước hướng dẫn hiện tại và chuyển sang bước kế tiếp hoặc kết thúc tour; điều kiện đang có bước hướng dẫn hiển thị. |
| **Tiếp** (Next) / **Hoàn tất** (Finish) | Nút hành động chính: **Tiếp** chuyển sang coachmark kế tiếp; ở bước cuối nhãn đổi thành **Hoàn tất** để kết thúc tour. |

#### Màn hình khởi động (Splash Screen)

Không có nút tương tác; màn hình chỉ hiển thị tiến trình/trạng thái khởi động.

### 21.10 Xuất video và các nút xuất trong trình chỉnh sửa

#### Thanh công cụ và lệnh xuất

| Nút | Tác dụng và điều kiện |
|---|---|
| **Xuất** (Export) | Nút xuất chính trong trình chỉnh sửa; mở luồng chọn nơi lưu video cuối rồi mở hộp thoại Tóm tắt xuất. Nhãn có thể thay đổi theo chế độ; nút bị vô hiệu hóa khi chưa đủ điều kiện xuất hoặc đang xuất. |
| **Xem trước nhanh** (Fast Preview) | Chạy xem trước nhanh; khả dụng khi video/điều kiện xem trước hợp lệ. |
| **Mở xem trước khung hình lớn** (Open Large Frame Preview) | Mở xem trước khung hình chính xác; trong lúc kết xuất, nhãn đổi thành **Đang kết xuất khung hình...** (Rendering frame...) và nút bị vô hiệu hóa. Điều kiện: video hợp lệ và có đoạn đang hoạt động. |
| **Mở thư mục kết quả** (Open Results Folder) | Mở thư mục kết quả đã cấu hình; dùng khi thư mục tồn tại hoặc sau khi đã xuất. |
| **Tạo toàn bộ quy trình** (Generate Full Pipeline) | Hành động mặc định của nút chạy chính; chạy toàn bộ quy trình xử lý dự án theo cấu hình hiện tại. |
| **Thêm** (More menu) | Mở menu thêm trên thanh công cụ, chứa nhóm **Xuất âm thanh** và **Xuất tài nguyên**. |
| **Xuất âm thanh** (Export Audio) | Menu con xuất âm thanh gồm các lệnh bên dưới. |
| **Xuất giọng lồng tiếng (WAV)…** (Export Dubbed Voice (WAV)…) | Lưu giọng lồng tiếng đã tạo thành tệp WAV; điều kiện đã có giọng lồng tiếng. |
| **Xuất nhạc nền (WAV)…** (Export Background Music (WAV)…) | Lưu nhạc nền thành tệp WAV; nếu chưa có nhạc nền sẽ báo thiếu âm thanh ("Chưa có nhạc nền nào sẵn sàng."). |
| **Xuất âm thanh tổng hợp (WAV)…** (Export Full Audio Mix (WAV)…) | Lưu bản trộn âm thanh tổng hợp thành tệp WAV; điều kiện đã có âm thanh tổng hợp. |
| **Xuất tài nguyên** (Export Resources) | Menu con gồm **Xuất sang CapCut…** và **Xuất tài nguyên…** (chi tiết ở mục 21.11). |
| **Quality** / **Performance** | Các nút chuyển workspace giữa Quality và Performance khi thao tác được phép. |
| **Dọn dẹp** (Clean) | Mở luồng dọn dữ liệu đã tạo; bị chặn/không khả dụng khi trình chỉnh sửa hoặc tác vụ đang bận. |
| **Cài đặt** (Settings) | Mở hộp thoại Cài đặt chung. |
| **Phản hồi** (Feedback) | Mở hộp thoại Phản hồi & Báo lỗi. |
| **Trợ giúp (F1)** (Help Guide (F1)) | Mở hướng dẫn/trợ giúp của CapCap. |
| **Kiểm tra giao diện (Shift+F1)** (Inspect UI (Shift+F1)) | Bật chế độ kiểm tra/giải thích control giao diện; dùng phím tắt Shift+F1 hoặc nút tương ứng khi có hiển thị. |
| **Bắt đầu nhanh** (Quick Start Guide) | Mở hoặc tiếp tục hướng dẫn nhập môn trong trình chỉnh sửa. |
| **Quay lại Launcher** (Back to Launcher) | Đóng/ẩn trình chỉnh sửa và quay về Launcher; có thể bị chặn hoặc nhắc nếu tác vụ đang chạy. |

#### Hộp thoại Tóm tắt xuất (Export Summary)

Tiêu đề: **Tóm tắt xuất** (Export Summary); tiêu đề phụ: **Xem lại chi tiết xuất** (Review Export Details).

| Nút | Tác dụng và điều kiện |
|---|---|
| **Hộp chọn chất lượng video** (quality combo) | Chọn chất lượng/nén video; mặc định là Cân bằng (Khuyến nghị) nếu chưa có thiết lập. |
| **Loại bỏ metadata nguồn** (Strip source metadata) | Ô chọn quyết định có loại bỏ metadata gốc khi xuất hay không. |
| **Hủy** (Cancel) | Đóng hộp thoại Tóm tắt xuất mà không bắt đầu xuất. |
| **Bắt đầu xuất** (Start Export) | Xác nhận chất lượng/metadata đã chọn và bắt đầu render video cuối. |

#### Hộp thoại tiến trình xuất video

| Nút | Tác dụng và điều kiện |
|---|---|
| **Chạy nền** (Run in background) | Ẩn hộp thoại tiến trình và tiếp tục xuất ở nền; điều kiện đang xuất. |
| **Hủy xuất** (Cancel export) | Yêu cầu hủy tiến trình xuất; khi đang hủy, nhãn chuyển thành trạng thái đang hủy (**Đang hủy...** / **Đang hủy xuất...**) và không gửi yêu cầu lặp lại; điều kiện worker xuất đang chạy. |

Ghi chú: các trạng thái **Đang chuẩn bị xuất video cuối...**, **Đang xuất video**, **Đã hủy xuất**, **Lỗi** là thông báo tiến trình/kết quả, không phải nút. Khi xuất kết thúc, hộp thoại tiến trình tự đóng.

#### Hộp thoại tiến trình Pipeline AI (CapCap AI Pipeline)

| Nút | Tác dụng và điều kiện |
|---|---|
| **✕** (nút đóng góc) | Ẩn hộp thoại tiến trình; không dừng pipeline. |
| **Dừng** (Stop) | Yêu cầu dừng pipeline đang chạy; khi đang dừng nhãn đổi thành **Đang dừng...** (Stopping...) và trạng thái thành "Đang dừng pipeline..."; điều kiện pipeline đang chạy. |
| **Đóng** (Close) | Nút đóng xác nhận khi pipeline đã kết thúc (hoàn tất/lỗi/bỏ qua); đóng hộp thoại tiến trình. |

### 21.11 Nhập/xuất dự án và tài nguyên

#### Menu Nhập dự án trên Launcher

| Nút | Tác dụng và điều kiện |
|---|---|
| **Nhập dự án** (Import Project) | Mở menu nhập dự án/gói dự án. |
| **Nhập gói CapCap…** (Import CapCap package…) | Mở luồng chọn gói CapCap để nhập; mở hộp thoại chọn tài nguyên/nhập gói. |
| **Nhập gói CapCut đã xuất…** (Import exported CapCut package…) | Mở luồng nhập gói CapCut đã xuất trước đó; sau khi chọn gói sẽ nhập vào CapCap. |

#### Hộp thoại chọn tài nguyên (ResourceSelectionDialog)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Ô chọn từng tài nguyên** (checkbox trong cây tài nguyên) | Control bấm tùy biến chọn/bỏ chọn tài nguyên lẻ cần xuất/nhập. |
| **Chọn tất cả tài nguyên** (Select all resources) | Chọn toàn bộ tài nguyên có thể chọn; điều kiện danh sách không rỗng. |
| **Bỏ chọn tất cả** (Clear selection) | Bỏ chọn toàn bộ tài nguyên; điều kiện đang có tài nguyên được chọn. |
| **Xuất** (Export) | Nút xác nhận khi đang xuất gói CapCap (mục **Xuất tài nguyên…**); bắt đầu tạo gói từ tài nguyên đã chọn, vô hiệu hóa khi chưa chọn tài nguyên. |
| **Nhập** (Import) | Nút xác nhận khi đang nhập gói CapCap; bắt đầu nhập tài nguyên đã chọn từ gói, vô hiệu hóa khi thiếu lựa chọn/tài nguyên bắt buộc. |
| **Hủy** (Cancel) | Đóng hộp thoại và hủy thao tác nhập/xuất hiện tại. |
| **?** (Trợ giúp) | Mở trợ giúp ngữ cảnh cho hộp thoại xuất/nhập tài nguyên. |

#### Tiến trình xuất/nhập tài nguyên

| Nút | Tác dụng và điều kiện |
|---|---|
| **Hủy** (Cancel) / **Đang hủy truyền tài nguyên…** (Cancelling resource transfer…) | Yêu cầu hủy tác vụ truyền tài nguyên; khi đang hủy, nút chuyển sang trạng thái đang hủy và không nhận yêu cầu lặp lại; điều kiện worker xuất/nhập đang chạy. |

Ghi chú: các nhãn **Đang chuẩn bị tài nguyên…** (Preparing resources…), **Đang sao chép: {name}** (Copying: {name}), **Đang hoàn tất gói…** (Finalizing package…) là trạng thái tiến trình, không phải nút.

#### Hộp thoại trùng dự án/gói

| Nút | Tác dụng và điều kiện |
|---|---|
| **Mở dự án hiện có** (Open existing project) | Mở dự án đã tồn tại thay vì nhập trùng; hiển thị khi gặp thông báo **Project already exists**. |
| **Hủy** (Cancel) | Hủy thao tác nhập khi dự án đã tồn tại. |
| **OK** | Đóng thông báo **Package already imported** (gói đã được nhập) khi nhập lại gói đã có. |

#### Hộp thoại Xuất sang CapCut (Experimental)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Xuất** (Export) | Tạo ảnh chụp nhanh (snapshot) trình chỉnh sửa hiện tại và bắt đầu đóng gói/xuất dự án CapCut; điều kiện dự án hợp lệ và không có tác vụ xuất đang chạy. |
| **Hủy** (Cancel) | Hủy/đóng hộp thoại xuất CapCut; nếu tác vụ đang chạy thì yêu cầu hủy tác vụ (ExportCancelled). |

Ghi chú phạm vi: các hộp thoại chọn tệp/thư mục mặc định của hệ điều hành và các nút chuẩn của hộp thông báo/hộp chọn tệp hệ thống (Open, Save, Cancel...) không được liệt kê riêng; danh mục trên tập trung vào nút do CapCap tạo, nút động theo trạng thái và control bấm tùy biến. Các nút chỉ hiển thị theo điều kiện đã được ghi rõ trong cột điều kiện. Một số nhãn động trong tab Dịch AI/Cài đặt chưa xác định được nhãn hiển thị cố định nên không được suy đoán thêm.

## 22. Danh mục nút giao diện theo màn hình trong trình chỉnh sửa Quality

Phụ lục này liệt kê các nút bấm, nút biểu tượng, hộp kiểm và hộp chọn **đang hiển thị** trong các màn hình của trình chỉnh sửa Quality: thanh trên, vùng xem trước, timeline và menu chuột phải, panel Inspector theo từng loại layer, phụ đề, bộ lọc media, âm thanh và bố cục video. Nhãn tiếng Việt theo bản dịch giao diện; nhãn chưa có bản dịch được giữ nguyên văn tiếng Anh và có ghi chú. Các nút đã được mô tả chi tiết ở các mục 21, 23 và 24 được dẫn chiếu, không lặp lại toàn bộ. Danh mục dựa trên quét tĩnh mã nguồn và chuỗi bản dịch; các giới hạn chưa kiểm chứng thực tế được ghi rõ ở cuối mục.

### 22.1 Thanh trên (header) và nút điều khiển chung

| Nút | Tác dụng và điều kiện |
|---|---|
| **Điều khiển** | Nút bật/tắt panel điều khiển (sidebar) bên trái của trình chỉnh sửa. |
| **Thêm** (More) | Nút mở menu thao tác: **Xuất tài nguyên** (menu con: **Xuất sang CapCut…**, **Xuất tài nguyên…**), **Chuyển sang bố cục video dọc (9:16)**, **Dọn dẹp**, **Thoát**, **Cài đặt**, **Phản hồi / Báo lỗi**, **Hướng dẫn sử dụng (F1)**, **Soi giao diện (Shift+F1)**, **Hướng dẫn bắt đầu nhanh**. |
| **Xuất sang CapCut…** | Mở hộp thoại xuất snapshot trình chỉnh sửa sang CapCut (chi tiết tại 21.11). |
| **Xuất tài nguyên…** | Mở hộp thoại chọn tài nguyên để đóng gói xuất (chi tiết tại 21.11). |
| **Chuyển sang bố cục video dọc (9:16)** | Đổi workspace giữa bố cục ngang và dọc; khi bố cục dọc, thanh công cụ layer chuyển sang dạng dọc. |
| **Dọn dẹp** | Dọn dẹp dữ liệu dự án có thể tạo lại; giữ video gốc và model đã tải. |
| **Thoát** | Đóng dự án hiện tại và quay về Launcher. |
| **Cài đặt** | Mở hộp thoại Cài đặt chung. |
| **Phản hồi / Báo lỗi** | Mở hộp thoại Phản hồi & Báo lỗi (chi tiết tại 21.8). |
| **Hướng dẫn sử dụng (F1)** | Mở Hướng dẫn sử dụng (Help Guide). |
| **Soi giao diện (Shift+F1)** | Mở chế độ soi/biểu diễn nút điều khiển trên giao diện (Inspect UI). |
| **Hướng dẫn bắt đầu nhanh** | Mở hướng dẫn Quick Start. |
| **◀** | Nút thu gọn sidebar trái; bấm lần nữa để mở lại. |
| **Hiện tiến trình** | Chỉ hiện và bật khi có hộp thoại tiến trình đang được theo dõi; bấm để mở lại hộp thoại tiến trình đang hoạt động (chi tiết tại 23.1). |

### 22.2 Vùng xem trước (preview)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Nút biểu tượng phát (tam giác phát)** | Phát/tạm dừng xem trước video; tooltip: “Phát hoặc tạm dừng xem trước” (chi tiết tại 23.3.1). |
| **Nút biểu tượng đặt lại (mũi tên vòng)** | Đưa xem trước về đầu video (chi tiết tại 23.3.1). |
| **Nút biểu tượng xem trước (preview.svg)** | Render bản xem trước mới theo phụ đề và âm thanh hiện tại (chi tiết tại 23.3.1). |
| **Tốc độ phát** | Hộp chọn tốc độ phát: 0.75x, 1.0x, 1.25x, 1.5x, 2.0x; để chọn tốc độ chạy lại preview. |
| **OCR** | Nút bật/tắt lớp phủ vùng OCR; nhấp chuột phải mở menu **Tìm lại vùng phụ đề** (chi tiết tại 23.3.1). |
| **Tìm vùng** | Tự động tìm vùng phụ đề (hỗ trợ nhiều vùng chữ); chỉ hiện khi lớp phủ OCR đang bật (chi tiết tại 23.3.1). |
| **Dịch OCR** | Nút bật/tắt chế độ chụp và dịch chữ trên khung hình hiện tại (chi tiết tại 23.3.1). |
| **Blur** | Nút thêm vùng làm mờ; bật khi có video nguồn và không ở chế độ xem lại/đang tạo giọng (chi tiết tại 23.3.1). |
| **Logo** | Nút thêm layer logo/watermark; bật khi điều khiển layer tùy chọn sẵn sàng (chi tiết tại 23.3.1). |
| **Mask** | Nút thêm mặt nạ hình chữ nhật; bật khi điều khiển layer tùy chọn sẵn sàng (chi tiết tại 23.3.1). |
| **Text** | Nút thêm lớp chữ; bật khi điều khiển layer tùy chọn sẵn sàng (chi tiết tại 23.3.1). |
| **Nền** | Nút thêm nền phía sau video; bật khi có video nguồn, không xem lại và không đang tạo giọng (chi tiết tại 23.3.1). |
| Thanh công cụ dọc (Text, Logo, Blur, Mask, Nền, OCR) | Bản chuyển thể dọc của các nút layer/OCR; chỉ hiện ở bố cục dọc (portrait), đồng bộ trạng thái với nút ngang tương ứng (chi tiết tại 23.3.1). |

### 22.3 Timeline và menu chuột phải

| Nút | Tác dụng và điều kiện |
|---|---|
| **Undo** | Hoàn tác thao tác gần nhất trên timeline; bật khi còn lịch sử hoàn tác. |
| **Redo** | Làm lại thao tác đã hoàn tác; bật khi còn lịch sử redo. |
| **Split** | Cắt lớp/đoạn đang chọn tại vị trí đầu phát; bật khi có lớp được chọn. |
| **Gộp** | Gộp các đoạn đang chọn thành một; bật khi có từ hai đoạn liền kề được chọn. |
| **Xóa** | Xóa track/layer/đoạn đang chọn; bật khi có lựa chọn hợp lệ. |
| **Chọn đoạn** | Bật/tắt chế độ chọn nhiều đoạn trên timeline. |
| **Xóa đoạn chọn** | Bỏ chọn toàn bộ đoạn đang chọn; bật khi đang có đoạn được chọn. |
| **Chép lời thay thế** | Chạy chép lời thay thế cho đoạn/nguồn đang chọn; bật khi có video nguồn. |
| **Kéo dài video** | Mở điều khiển kéo dài video cho phân đoạn đang chọn. |
| **Layers** | Nút menu chọn layer track; khi chưa có layer hiện mục **No layers**, khi chưa có track layer hiện **No layer tracks**; mỗi mục là tên track để chọn/ẩn hiện. |
| **− / + / Fit** | Thu nhỏ / phóng to timeline; **Fit** đưa timeline về khớp vừa cửa sổ. |
| **+ Layer** | Nút menu thêm layer: **Subtitle Segment**, **Text**, **Logo / Watermark**, **Blur**, **Mask**, **Nền**; bật khi điều khiển layer tùy chọn sẵn sàng. |
| **Về đầu phát** | Đưa đầu phát (playhead) về đầu video trong timeline; bật khi có video nguồn. |
| **Tìm lại vùng phụ đề** | Mục menu chuột phải của nút **OCR**; chạy lại tự động tìm vùng phụ đề (chi tiết tại 23.3.1). |
| **❌ Revert** | Trên thẻ câu đã chỉnh thời gian: đưa tốc độ/thời lượng của đoạn về bản gốc và dịch chuyển timeline (−Δt); chỉ hiện khi đoạn đã kéo dài (chi tiết tại 23.7.3). |
| **+ Slow** | Trên thẻ câu: kéo chậm video cho đoạn theo thời lượng đã nhập (+Δt); chỉ hiện khi giọng vượt thời lượng (chi tiết tại 23.7.3). |
| **+ Cố định** (+ Freeze) | Trên thẻ câu: đóng băng khung hình cuối của đoạn theo thời lượng đã nhập và dịch chuyển các đoạn sau (+Δt); chỉ hiện khi giọng vượt thời lượng (chi tiết tại 23.7.3). |
| **⚡ Khớp giọng** (Fit Voice) | Trên thẻ câu: căn khớp thời gian video với giọng đọc; tự kéo chậm nếu cần; chỉ hiện khi giọng đọc vượt thời lượng câu (chi tiết tại 23.7.3). |
| Chip tô sáng `[ từ khóa ]` | Chip hiển thị cụm từ khớp trong trợ giúp tô sáng; bấm để làm nổi bật vị trí tương ứng; chưa kiểm chứng thao tác bấm thực tế trên desktop. |

### 22.4 Panel Inspector — từng loại layer

| Nút | Tác dụng và điều kiện |
|---|---|
| **▶** (Inspector gập) | Nút thu gọn/mở rộng panel Inspector (trái vùng preview); bật khi đã mở dự án. |

#### 22.4.1 Layer Video (V1) và bộ lọc

| Nút | Tác dụng và điều kiện |
|---|---|
| **Lật gương ngang** | Hộp kiểm lật ngang video gốc; phụ đề, chữ và logo giữ nguyên chiều. |
| **Preset** | Hộp chọn preset bộ lọc video: Original, Bright, Warm, Vivid, Cool, Soft; chọn preset đặt lại các giá trị độ mạnh mặc định. |
| **Intensity** | Thanh trượt độ mạnh áp dụng preset (0 = tắt, 100 = tối đa); kèm nhãn giá trị số. |
| **Brightness / Contrast / Saturation / Temperature / Gamma / Hue** | Các thanh trượt (cộng nhãn giá trị) tinh chỉnh từng thành phần bộ lọc từ −100 đến 100; thay đổi đánh dấu trạng thái cần áp dụng. |
| **Đặt lại** | Nút đặt lại toàn bộ bộ lọc về mặc định (Original, độ mạnh mặc định); tooltip: “Reset all video filters to their defaults.”. |
| **Áp dụng khung / Đặt lại khung** | Áp dụng định dạng khung hình video (inset, chiều cao, vị trí, bo góc, bóng) trong mục Video frame; bật khi có layer video được chọn và không đang phát (chi tiết tại 22.8). |

#### 22.4.2 Layer Text (T1)

| Nút | Tác dụng và điều kiện |
|---|---|
| **#FFFFFF** | Nút chọn màu chữ của Text layer đang chọn; mở bảng chọn màu. |
| **Không có** | Nút chọn màu/mẫu nền chữ; nhãn “Không có” khi chưa đặt nền; mở bảng chọn hoặc tùy chọn nền. |

#### 22.4.3 Layer Logo / Watermark (L1)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Đổi ảnh** | Thay thế ảnh logo/watermark của layer đang chọn; bật khi có logo layer không bị khóa, không ở chế độ xem lại và không đang tạo giọng. |

#### 22.4.4 Layer Blur (B1)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Tìm vùng phụ đề** | Tự động tìm vùng phụ đề để làm mờ; bật khi có video nguồn. |
| **Blur theo phụ đề** | Bật/tắt chế độ blur bám theo chuyển động/bound của vùng phụ đề. |
| **Khôi phục blur ban đầu** | Đưa vùng blur về trạng thái ban đầu sau khi người dùng chỉnh sửa. |
| **Bật hiệu ứng pixelate (khảm)** | Hộp kiểm bật hiệu ứng khảm hóa thay vì làm mờ thông thường cho vùng blur. |

#### 22.4.5 Layer Mask (M1)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Chọn ảnh** | Chọn ảnh làm chất liệu phủ (mask source) cho layer mask đang chọn. |
| **Gỡ ảnh phủ** | Bỏ ảnh phủ của mask; bật khi đang có ảnh phủ. |
| **#000000** | Nút chọn màu mask; mở bảng chọn màu (mặc định đen). |

#### 22.4.6 Layer Nền (Background)

| Nút | Tác dụng và điều kiện |
|---|---|
| **#101826** | Nút chọn màu nền; mở bảng chọn màu (màu tối mặc định). |
| **Chọn ảnh** | Chọn ảnh làm nền thay vì màu đơn sắc. |
| **Hiện nền** | Hộp kiểm bật/tắt hiển thị lớp nền trong preview và xuất. |
| **Áp dụng** | Áp dụng màu/ảnh nền đang thiết lập vào dự án; bật khi có thay đổi chưa áp dụng. |
| **Xóa** | Xóa layer nền đang chọn; bật khi có layer nền được chọn. |

### 22.5 Phụ đề

| Nút | Tác dụng và điều kiện |
|---|---|
| Tab **Danh sách / Chỉnh sửa / Công cụ** | Chuyển giữa ba tab của Inspector phụ đề: danh sách câu, chỉnh sửa từng câu, và công cụ thao tác hàng loạt. |
| Ô tìm kiếm danh sách phụ đề | Lọc nhanh các câu theo nội dung nhập vào. |
| **Bộ lọc danh sách** (Tất cả / ⚡ Needs TTS / Extended) | Hộp chọn lọc danh sách câu: tất cả, các câu chờ tạo TTS, hoặc các câu đã kéo dài thời gian. |
| **◀ / ▶** | Chuyển đến câu phụ đề trước/tiếp theo trong danh sách; tooltip “Trước”/“Tiếp”. |
| **Khôi phục thời gian** | Khôi phục mốc bắt đầu/kết thúc của câu từ lần xử lý thành công gần nhất; bật khi câu có thay đổi thời gian (chi tiết tại 23.7.3). |
| **Gộp với câu kế** | Gộp câu đang chọn với câu kế tiếp; bật khi câu không phải câu cuối. |
| **Tạo lại giọng đọc** | Tạo lại giọng đọc cho câu đang chọn; hiển thị trong tab Chỉnh sửa/Âm thanh; bật khi có giọng khả dụng và câu chưa bận xử lý (chi tiết tại 23.7.3). |
| **Phân biệt hoa thường** | Hộp kiểm bật/tắt phân biệt hoa–thường khi Tìm/Thay thế trong phụ đề. |
| **Thay thế tất cả** | Thay thế toàn bộ chuỗi tìm kiếm trong phụ đề; bật khi có chuỗi tìm kiếm khác rỗng. |
| **Nhập SRT** | Nhập tệp SRT phụ đề (bản dịch); bật khi có dự án video hợp lệ. |
| **⚡ Khớp giọng đọc toàn bộ** | Tự động căn thời gian giọng đọc cho toàn bộ câu; bật khi có câu phụ đề; hoàn tất hiện thông báo “Auto-Fit Voice Complete” (chi tiết tại 23.7.3). |
| **↺ Hoàn tác toàn bộ** | Hoàn tác toàn bộ các lần kéo giãn/đóng băng thời gian; bật khi có chỉnh thời gian hoặc có câu phụ đề (chi tiết tại 23.7.3). |
| **Viết lại** | Mở hộp thoại viết lại phụ đề bằng AI (chi tiết tại 23.4.5). |
| **Trình chỉnh sửa phụ đề** | Mở hộp thoại Trình chỉnh sửa phụ đề (xem từng câu, thay thế, xóa, viết lại) (chi tiết tại 23.7.4). |
| **Từ điển chuẩn hóa** | Mở hộp thoại Từ điển chuẩn hóa (chi tiết tại 23.8.2). |
| **Thêm tô sáng từ vùng chọn** | Thêm vùng chọn trong trường phụ đề thành highlight có thể bấm chuyển vị trí (chi tiết tại 23.4.6). |
| **Tìm lại vùng phụ đề** | Mục menu chuột phải trên nút OCR vùng; tìm lại vùng phụ đề (xem 22.2/23.3.1). |

Phụ đề phụ (khi có bật phụ đề phụ trong trang Ngôn ngữ): **Khôi phục thời gian**, **Trình chỉnh sửa phụ đề**, **Nhập SRT**, **Tạo / Cập nhật phụ đề phụ**, **×** (gỡ highlight) — cùng tác dụng tương ứng với bản chính (chi tiết tại 23.2.1). Các nút **Chọn SRT**, **Tạo / Cập nhật phụ đề phụ**, **Sao chép kiểu phụ đề chính**, **Đổi vị trí hai phụ đề** thuộc trang Ngôn ngữ (chi tiết tại 23.2.1).

### 22.6 Bộ lọc media (video filter)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Preset** | Hộp chọn preset màu: Original, Bright, Warm, Vivid, Cool, Soft; Warm/Vivid/Cool có kèm LUT; chọn preset áp dụng bộ giá trị độ mạnh tương ứng. |
| **Intensity** | Thanh trượt độ mạnh preset (0–100); có nhãn giá trị đi kèm. |
| Các thanh trượt điều chỉnh (Brightness, Contrast, Saturation, Temperature, Gamma, Hue) | Tinh chỉnh từng thành phần bộ lọc; khi còn thay đổi chưa áp dụng, trạng thái hiển thị “Có thay đổi bộ lọc đang chờ…”. |
| **Đặt lại** | Reset toàn bộ bộ lọc về mặc định. |
| **Áp dụng bộ lọc** (Apply Filter) | Render preview chuyển động với bộ lọc hiện tại; nhãn đổi thành **Đang áp dụng…** trong lúc render; chỉ bật khi có video hợp lệ, có bộ lọc đang bật và không đang render preview; **vị trí và điều kiện hiển thị chưa kiểm chứng thực tế**. |
| **✓ Đã áp dụng bộ lọc** | Nhãn trạng thái hiển thị khi đã áp dụng bộ lọc lên preview/xuất; không phải nút bấm. |

### 22.7 Âm thanh

| Nút | Tác dụng và điều kiện |
|---|---|
| Tab **Âm thanh** | Thẻ tab quy trình chuyển sang trang cấu hình âm thanh; ban đầu khóa, bật khi đã chọn video hợp lệ (chi tiết tại 23.1). |
| **A1 Original** (thanh trượt) | Âm lượng track âm thanh gốc (0–200%, mặc định 50%); có nhãn phần trăm đi kèm. |
| **TS1 Dub** (thanh trượt) | Âm lượng track lồng tiếng (0–200%, mặc định 100%); có nhãn phần trăm đi kèm. |
| **Music** (thanh trượt) | Âm lượng track nhạc nền (0–200%); chỉ hiệu lực khi có Music Layer; có nhãn phần trăm đi kèm. |
| **Preset trộn âm thanh** | Hộp chọn preset trộn nhanh (Chỉ bản gốc → Chỉ lồng tiếng) và preset riêng; chọn preset đặt lại ba thanh trượt. |
| **Tự hạ nhạc nền & âm gốc khi có giọng lồng tiếng** | Hộp kiểm bật ducking: tự giảm âm lượng nhạc nền và âm gốc khi có giọng lồng tiếng (chi tiết tại 8). |
| **Thêm Music Layer** | Thêm lớp nhạc nền độc lập; bật khi có video nguồn, không ở chế độ xem lại và không đang chạy worker (chi tiết tại 23.10.2). |
| **Fade In / Fade Out** | Hộp số thời lượng fade đầu/cuối của track âm thanh đang chọn trong Inspector Âm thanh (0–30 giây); không phải nút bấm. |
| **Tạo lại giọng đọc** | Trong Inspector phụ đề/Âm thanh: tạo lại giọng cho câu đang chọn (xem 22.5). |
| **Hộp chọn nguồn nghe thử** (Original Audio / Dub Voice) | Hộp chọn track để nghe thử trong preview khi có nhiều nguồn; **nhãn hiển thị và vị trí chưa kiểm chứng thực tế**. |
| Các nút ẩn: **Trích xuất âm thanh**, **Tách giọng nói và nhạc nền**, **Tạo phụ đề gốc**, **Nhập phụ đề gốc**, **Dịch sang tiếng Việt**, **Áp dụng phụ đề đã chỉnh vào bản xem trước**, **Hiện tệp đã xử lý**, **Mở thư mục tạm**, **Giữ âm thanh đã trích xuất**, **Tự động làm mới xem trước khung hình chính xác** | Tồn tại trong mã nhưng bị ẩn cố định trên giao diện hiện tại (xem 23.11). |

### 22.8 Bố cục video

| Nút | Tác dụng và điều kiện |
|---|---|
| Danh sách mẫu bố cục (Free layout, Hook + Subtitles, Title + Part, Cinematic frame) | Chọn mẫu bố cục; mẫu dùng để khởi tạo vị trí chữ/hook/khung hình trong trang Bố cục video (tab quy trình). |
| **Áp dụng bố cục** (Apply layout) | Áp dụng bố cục đang soạn vào dự án; bật khi bố cục có thay đổi chưa áp dụng hoặc chưa được áp dụng. |
| **Đặt lại bố cục** (Reset layout) | Đưa bố cục về mặc định của mẫu đang chọn; bật khi có thay đổi có thể đặt lại. |
| **Hoàn tác / Làm lại** (Undo / Redo) | Hoàn tác/làm lại các thao tác bố cục; bật khi còn lịch sử tương ứng. |
| **Giữ ảnh logo & ảnh nền gốc** | Hộp kiểm giữ nguyên ảnh logo/nền nguồn khi áp dụng bố cục preset (chống ghi đè tài nguyên). |
| **Lưu preset / Xóa preset** | Lưu bố cục hiện tại thành preset có tên hoặc xóa preset đang chọn (chi tiết lưu/ghi đè/xóa tại 24 cho preset mở đầu); dùng chung cho mục bố cục. |
| **Áp dụng khung** (Apply video frame) | Áp dụng các giá trị khung hình video (inset, chiều cao vùng video, vị trí ngang/dọc, bo góc, bóng) vào layer video đang chọn; bật khi có layer video được chọn và không đang phát. |
| **Đặt lại khung** (Reset video frame) | Đưa khung hình video về giá trị mặc định; bật khi có layer video được chọn. |

### 22.9 Ghi chú giới hạn chưa kiểm chứng thực tế

- Danh mục được dựng từ bản quét tĩnh mã nguồn (tên điều khiển + nhãn hiển thị) và chuỗi bản dịch; chưa được kiểm chứng bằng thao tác chuột/bàn phím trên desktop tương tác thực tế trong phiên này.
- Vị trí và điều kiện hiển thị của **Apply Filter (Áp dụng bộ lọc)**, hộp chọn nguồn nghe thử và các nhãn động trong chỉnh sửa phụ đề (như cờ trạng thái TTS) chưa xác nhận chắc chắn; đã ghi chú ở từng bảng.
- Các nút dùng chung với mục 21/23/24 (nút Tạo, Xuất, Xem trước nhanh, tab quy trình, hộp thoại dịch/TTS/OCR, Recap, mở đầu–kết thúc) được dẫn chiếu tới đúng mục đã mô tả, không liệt kê lại.
- Một số nút trong mã có thể bị ẩn theo trạng thái dự án (chưa có video, đang chạy worker, chế độ xem lại); điều kiện bật/tắt chi tiết nằm trong cột “Tác dụng và điều kiện” và các mục được dẫn chiếu.

## 23. Danh mục nút giao diện theo nhóm chức năng: quy trình chạy, tab ngôn ngữ, OCR/STT, dịch, ngữ cảnh, bộ nhớ series, TTS, từ điển, nhân bản giọng, nâng cao

Phụ lục này liệt kê các nút, nút biểu tượng, mục menu, hộp kiểm và nút động **đang hiển thị** trong các nhóm chức năng trên. Nhãn tiếng Việt theo bản dịch giao diện; nhãn chưa có bản dịch được giữ nguyên văn tiếng Anh và có ghi chú. Các hộp thông báo/nhập liệu chuẩn dùng nút mặc định của hệ thống (OK/Cancel/Yes/No...) trừ khi ứng dụng tạo nút tùy chỉnh.

### 23.1 Quy trình chạy — Thanh tab quy trình và nút Generate

| Nút | Tác dụng và điều kiện |
|---|---|
| **Phương tiện** | Thẻ tab chuyển sang trang cấu hình nguồn video/đầu ra. |
| **Âm thanh** | Thẻ tab chuyển sang trang cấu hình âm thanh; ban đầu bị khóa, chỉ bật khi đã chọn video hợp lệ. |
| **Ngôn ngữ** | Thẻ tab chuyển sang trang chọn ngôn ngữ gốc/ngôn ngữ đích. |
| **Ngữ cảnh** | Thẻ tab chuyển sang trang nhận diện người nói và phân tích ngữ cảnh. |
| **Giọng đọc** | Thẻ tab chuyển sang trang thiết lập engine, giọng đọc và thời gian giọng đọc. |
| **Kiểu subtitle** | Thẻ tab chuyển sang trang chọn kiểu/phong cách phụ đề. |
| **Bố cục video** | Thẻ tab chuyển sang trang bố cục/khung hình video. |
| **Mở đầu và kết thúc** | Thẻ tab chuyển sang trang cấu hình mở đầu/kết thúc. |
| **Tóm tắt** | Thẻ tab chuyển sang trang tóm tắt/recap. |
| **Đánh giá kết quả** | Thẻ tab chuyển sang trang đánh giá kết quả. |
| **Nâng cao** | Thẻ tab chuyển sang trang cài đặt nâng cao (log runtime). |
| **Hiện tiến trình** | Nút bấm; chỉ hiện và bật khi có hộp thoại tiến trình đang được theo dõi; bấm để mở lại hộp thoại tiến trình đang hoạt động. |
| **Tạo** | Nút mở menu quy trình. Bật khi có video hợp lệ và quy trình không đang chạy; khi chạy toàn bộ quy trình, nhãn đổi thành “Đang xử lý...” và nút bị khóa. |
| **Từng bước** | Mục menu con trong menu “Tạo”; chứa các mục chạy từng giai đoạn. |
| **Chạy đến bước Chép lời** | Mục menu con; chứa “Chép lời tự động” và “Import Transcript File.”. |
| **Chép lời tự động** | Mục menu con; chạy quy trình đến giai đoạn bản chép lời. |
| **Import Transcript File.** | Mục menu con; nhập file bản chép lời có sẵn. Nhãn hiển thị tiếng Anh do chưa có bản dịch. |
| **Chạy đến bước Dịch** | Mục menu con; chứa “Dịch tự động”, “Import Translated File.” và “Dùng phụ đề gốc”. |
| **Dịch tự động** | Mục menu con; chạy quy trình đến giai đoạn dịch. |
| **Import Translated File.** | Mục menu con; nhập file phụ đề đã dịch. Nhãn hiển thị tiếng Anh do chưa có bản dịch. |
| **Dùng phụ đề gốc** | Mục menu con; dùng phụ đề gốc làm phụ đề dịch, bỏ qua dịch tự động. |
| **Tạo giọng đọc / TTS** | Mục menu con; chứa “TTS” và “Bỏ qua”. |
| **TTS** | Mục menu con; chạy quy trình đến giai đoạn tạo giọng đọc. |
| **Bỏ qua** | Mục menu con; bỏ qua giai đoạn TTS (phụ đề có thể xuất với âm thanh gốc). |
| **Toàn bộ quy trình** | Mục menu con; chứa “Chạy toàn bộ quy trình”. |
| **Chạy toàn bộ quy trình** | Mục menu con; mở hộp thoại “Chọn bước xử lý” để chạy toàn bộ quy trình. |
| **Xuất** | Nút xuất kết quả; nhãn đổi thành “Đang xuất...” và bị khóa trong lúc xuất. Bật khi có video hợp lệ và có ít nhất một trong các điều kiện: có track phụ đề dịch, dự án chỉ giọng đọc có audio giọng, có overlay/layer, bật phần ghép mở đầu/kết thúc, dùng phụ đề gốc đã có câu, hoặc dự án recap. |
| **Xem trước nhanh** | Nút preview nhanh; bật khi có video hợp lệ; khi đang kết xuất đổi thành “Đang kết xuất...” và bị khóa. |
| **Mở xem trước khung hình lớn** | Nút mở preview khung hình lớn; bật khi có video hợp lệ và có câu phụ đề đang hoạt động; khi đang kết xuất đổi thành “Đang kết xuất khung hình...” và bị khóa. |
| **Mở thư mục kết quả** | Nút mở thư mục đầu ra đã cấu hình. |

#### 23.1.1 Hộp thoại Chọn bước xử lý

| Nút | Tác dụng và điều kiện |
|---|---|
| **?** | Nút trợ giúp mở hướng dẫn cho hộp thoại Chọn bước xử lý (tooltip: Hướng dẫn (F1) – Shift+F1 để soi nút điều khiển). |
| **Bản chép lời** | Hộp kiểm bước Bản chép lời; mặc định được chọn nếu chưa có bản chép lời. Thay đổi lựa chọn sẽ bật/tắt điều kiện của bước Dịch và Tạo giọng đọc. |
| **Dịch** | Hộp kiểm bước Dịch; chỉ bật khi “Bản chép lời” được chọn hoặc đã có bản chép lời hiện có; tự bỏ chọn và khóa nếu không đủ điều kiện. |
| **Tạo giọng đọc** | Hộp kiểm bước Tạo giọng đọc; chỉ bật khi chế độ đầu ra hỗ trợ giọng đọc và (“Dịch” được chọn hoặc có thể dùng lại bản dịch hiện có); tự bỏ chọn và khóa nếu không đủ điều kiện. |
| **Bắt đầu** | Nút xác nhận chạy các bước đã chọn; chỉ bật khi có ít nhất một trong ba hộp kiểm được chọn. |
| **Hủy** | Nút đóng hộp thoại mà không chạy quy trình. |

#### 23.1.2 Hộp thoại Quy trình AI CapCap (tiến trình)

| Nút | Tác dụng và điều kiện |
|---|---|
| **✕** | Nút biểu tượng đóng/ẩn nhanh hộp thoại tiến trình ở góc trên; có thể mở lại bằng nút “Hiện tiến trình”. |
| **Dừng** | Nút yêu cầu dừng quy trình đang chạy; khi đang dừng đổi thành “Đang dừng...” và bị khóa; footer hiển thị “Quy trình vẫn đang chạy.” nếu quy trình chưa dừng xong. |
| **Đóng** | Nút đóng hộp thoại tiến trình sau khi quy trình đã kết thúc. |

### 23.2 Tab Ngôn ngữ

#### 23.2.1 Trang Ngôn ngữ — Cặp ngôn ngữ và Phụ đề

| Nút | Tác dụng và điều kiện |
|---|---|
| **Ngôn ngữ gốc** | Hộp chọn ngôn ngữ nguồn; mặc định là tiếng Trung (zh) nếu có. |
| **Dịch sang** | Hộp chọn ngôn ngữ đích; mặc định theo cài đặt ngôn ngữ đích của ứng dụng hoặc tiếng Việt. |
| **Chế độ hiển thị phụ đề** | Hộp chọn “Không phụ đề” / “Có phụ đề” / “Song ngữ”. Chọn “Song ngữ” mở khối cấu hình phụ đề phụ và các nút kiểu phụ đề. |
| **Nguồn phụ đề phụ** | Hộp chọn trong khối song ngữ: “Phụ đề gốc” / “Nhập SRT” / “Dịch sang ngôn ngữ khác”. |
| **Ngôn ngữ phụ đề phụ** | Hộp chọn ngôn ngữ đích cho phụ đề phụ; chỉ hiện khi nguồn phụ đề phụ là “Dịch sang ngôn ngữ khác”. |
| **Chọn SRT** | Nút chọn file SRT nhập vào; chỉ hiện khi nguồn phụ đề phụ là “Nhập SRT”. |
| **Tạo / Cập nhật phụ đề phụ** | Nút tạo hoặc cập nhật phụ đề phụ từ nguồn đã chọn; bị khóa khi đang xử lý. Trạng thái bên dưới đổi giữa “Chưa tạo phụ đề phụ”, “Phụ đề phụ đã sẵn sàng”, “Bản gốc đã thay đổi. Hãy cập nhật phụ đề phụ.”, “Phụ đề chính đã thay đổi. Hãy kiểm tra hoặc cập nhật phụ đề phụ.” |
| **Kiểu phụ đề chính / Kiểu phụ đề phụ** | Hộp chọn vai trò kiểu phụ đề (primary/secondary); chỉ hiện trong khối song ngữ để chọn kiểu đang chỉnh. |
| **Sao chép kiểu phụ đề chính** | Nút sao chép style của phụ đề chính sang phụ đề phụ; chỉ hiện khi đang ở chế độ song ngữ. |
| **Đổi vị trí hai phụ đề** | Nút đổi vị trí hiển thị trên/dưới của hai phụ đề trong chế độ song ngữ. |
| **So sánh OCR + STT** | Nút trong khối “Kết hợp OCR + STT”; bật khi có video hợp lệ, có bản chép lời hiện tại và quy trình không chạy; mở hộp thoại “So sánh kết hợp OCR + STT” (xem 23.3.3). |

### 23.3 OCR/STT

#### 23.3.1 Thanh công cụ xem trước và phủ OCR

| Nút | Tác dụng và điều kiện |
|---|---|
| **Nút biểu tượng phát (tam giác phát)** | Phát hoặc tạm dừng xem trước video; tooltip: “Phát hoặc tạm dừng xem trước”. |
| **Nút biểu tượng đặt lại (mũi tên vòng)** | Đặt xem trước về đầu video; tooltip: “Đặt xem trước về đầu”. |
| **Nút biểu tượng xem trước** | Render bản xem trước mới theo phụ đề và âm thanh hiện tại; tooltip hiển thị tiếng Anh “Render a fresh preview using current subtitle and audio” (chưa có bản dịch). |
| **Blur** | Nút thêm vùng làm mờ; tooltip: “Thêm vùng làm mờ”; bật khi các điều khiển layer tùy chọn sẵn sàng (có video nguồn, không ở chế độ xem lại và không đang tạo giọng). |
| **Logo** | Nút thêm logo/watermark; bật khi điều khiển layer tùy chọn sẵn sàng. |
| **Mask** | Nút thêm mặt nạ hình chữ nhật; bật khi điều khiển layer tùy chọn sẵn sàng. |
| **Text** | Nút thêm lớp chữ có thể chỉnh sửa; bật khi điều khiển layer tùy chọn sẵn sàng. |
| **Nền** | Nút thêm nền phía sau video; bật khi có video nguồn, không ở chế độ xem lại và không đang tạo giọng. |
| **OCR** | Nút bật/tắt lớp phủ vùng OCR; có thể nhấp chuột phải để mở menu “Tìm lại vùng phụ đề”. Bật khi có video hợp lệ. Tooltip: “Ẩn/hiện vùng OCR. Nhấn chuột phải để tìm lại.” |
| **Tìm vùng** | Nút tự động tìm vùng phụ đề (hỗ trợ nhiều vùng chữ); chỉ hiện khi lớp phủ OCR đang hiển thị; bị khóa trong lúc đang dò tìm. Tooltip: “Tự động tìm vùng phụ đề (hỗ trợ nhiều vùng chữ)”. |
| **Dịch OCR** | Nút bật/tắt chế độ chụp và dịch chữ trên khung hình video hiện tại; bật khi có video hợp lệ; khi kích hoạt sẽ chụp vùng và mở hộp thoại “Trình dịch OCR”. |
| **Tìm lại vùng phụ đề** | Mục menu chuột phải của nút “OCR”; chạy lại tự động tìm vùng phụ đề. |
| **OCR (thanh công cụ dọc)** | Nút “OCR” trong thanh công cụ dọc ở chế độ bố cục dọc (portrait); bấm tương đương nút “Dịch OCR”; thanh công cụ dọc chỉ hiện ở chế độ dọc. |
| **Nút biểu tượng blur (“blur.svg”)** | Nút bật/tắt hiệu ứng làm mờ trên thanh xem trước; hiện bị ẩn cố định, chỉ còn điều khiển qua nhãn track B1 trên timeline. |

#### 23.3.2 Hộp thoại Trình dịch OCR

| Nút | Tác dụng và điều kiện |
|---|---|
| **Dịch** | Dịch văn bản OCR đã chụp bằng nhà cung cấp dịch đang cấu hình; khi đang dịch đổi thành “Đang dịch...” và bị khóa; xong trở lại “Dịch”. Lỗi dịch hiện hộp thoại cảnh báo. |
| **Sao chép bản gốc** | Sao chép toàn bộ văn bản OCR gốc vào clipboard. |
| **Sao chép bản dịch** | Sao chép toàn bộ văn bản đã dịch vào clipboard. |
| **Tạo Text Layer** | Thêm văn bản đã dịch (hoặc văn bản OCR gốc nếu chưa dịch) thành Text Layer có thời lượng trên track T1 Text tại đúng khung hình và vị trí hộp đã chụp; chỉ bật khi có timeline và có văn bản; tạo thành công thì đóng hộp thoại, thất bại hiện thông báo. |
| **Đóng** | Đóng hộp thoại Trình dịch OCR. |

#### 23.3.3 Hộp thoại So sánh kết hợp OCR + STT

| Nút | Tác dụng và điều kiện |
|---|---|
| **Ẩn video / Hiện video** | Nút động đổi nhãn theo trạng thái khung xem trước; ẩn hoặc hiện video trong hộp thoại so sánh. |
| **Chạy STT & So sánh / Chạy lại STT** | Nút chạy chính khi nguồn chính là OCR (hoặc nguồn đối diện là STT); nhãn đổi thành “Chạy lại STT” khi đã có kết quả STT đối diện; trong lúc chạy hiển thị trạng thái “Đang chạy…”/phần trăm. |
| **Chạy OCR & So sánh / Chạy lại OCR** | Nút chạy chính khi nguồn chính là STT (hoặc nguồn đối diện là OCR); nhãn đổi thành “Chạy lại OCR” khi đã có kết quả OCR đối diện. |
| **Hủy** | Nút hủy tác vụ OCR/STT đang chạy; trạng thái hiển thị “Đã hủy so sánh.”. |
| **Chỉnh vùng OCR** | Mở trình chỉnh vùng OCR trên preview; hiển thị trong nhóm điều khiển vùng OCR khi dùng OCR. |
| **Tìm vùng phụ đề** | Tự động tìm vùng phụ đề cho OCR trong hộp thoại; hiển thị trong nhóm điều khiển vùng OCR. |
| **Khác biệt** | Mục lọc nhóm câu: chỉ hiện các nhóm OCR/STT khác biệt. |
| **Cần xem lại (Khác biệt / Thiếu)** | Mục lọc các nhóm khác biệt hoặc thiếu ở một nguồn. |
| **Tất cả nhóm** | Mục lọc hiển thị toàn bộ nhóm câu. |
| **Chỉ có STT (OCR bỏ sót)** | Mục lọc nhóm chỉ có STT, OCR bỏ sót. |
| **Chỉ có OCR (có tiếng nói)** | Mục lọc nhóm chỉ có OCR nhưng có tiếng nói. |
| **Chữ trên màn hình (không có tiếng nói)** | Mục lọc chữ OCR xuất hiện trên màn hình nhưng không có tiếng nói. |
| **Khớp nhau** | Mục lọc các nhóm OCR và STT khớp nhau. |
| **Cân bằng (Chữ OCR + Thời gian STT)** | Mục chọn preset cân bằng giữa chữ OCR và thời gian STT. |
| **Ưu tiên OCR** | Mục chọn preset ưu tiên nguồn OCR. |
| **Ưu tiên STT** | Mục chọn preset ưu tiên nguồn STT. |
| **Áp dụng mẫu** | Nút áp dụng preset xử lý đang chọn cho các nhóm câu. |
| **Nghe đoạn này / Dừng nghe** | Nút động phát/dừng âm thanh của nhóm câu đang chọn; nếu không có file âm thanh/video sẽ báo “Không có tệp âm thanh hoặc video để phát.”. |
| **Dùng chữ đã sửa** | Nút áp dụng văn bản người dùng tự sửa cho nhóm câu đang chọn. |
| **Thêm chữ màn hình thành Text Layer** | Nút thêm các cụm chữ trên màn hình (OCR) thành Text Layer có thời gian trên track T1 Text; dùng khi có chữ màn hình không có tiếng nói. |
| **Khôi phục bản chép lời trước** | Nút khôi phục bản chép lời trước từ bản sao lưu; chỉ bật khi có bản sao lưu. |
| **Áp dụng vào bản chép lời** | Nút áp dụng các câu kết hợp đã duyệt vào bản chép lời dự án; bật khi có câu hội thoại để áp dụng. |
| **Đóng** | Đóng hộp thoại so sánh. |
| **Quản lý tài nguyên** | Nút trong hộp thoại lỗi “CapCap Cannot Start This Step” khi SenseVoice thiếu thành phần cục bộ; mở trình quản lý tài nguyên. |
| **Đóng (hộp thoại lỗi)** | Nút đóng hộp thoại lỗi không khởi động được bước này. |

#### 23.3.4 Hộp thoại Chép lời đoạn đã chọn

| Nút | Tác dụng và điều kiện |
|---|---|
| **Chép lời thay thế** | Nút trên thanh timeline để mở hộp thoại chép lời đoạn đang chọn; chỉ hiện khi có vùng chọn trên timeline; bật khi có vùng chọn và không có tác vụ chép lời thay thế đang chạy; khi chạy nhãn chuyển thành “Đang chạy… {pct}%”. |
| **Hủy** | Đóng hộp thoại chép lời đoạn đã chọn. |
| **Tiếp tục** | Áp dụng các lựa chọn engine/chế độ/ngôn ngữ/OCR rồi tiếp tục quy trình chép lời đoạn đã chọn (với OCR sẽ chuyển sang bước chỉnh vùng OCR trên preview). |
| **Engine** | Hộp chọn trong hộp thoại: “Audio (SenseVoice) - Speed”, “Audio (Whisper) - Quality”, “CapCut API (Beta)”, “Video (OCR)”. Mục SenseVoice có thể bị khóa nếu môi trường không hỗ trợ. |
| **Các đoạn phụ đề hiện có** | Hộp chọn chế độ xử lý đoạn trùng: “Thay thế các đoạn chồng lấn (khuyến nghị)” hoặc “Thêm đoạn mới”. |
| **OCR Engine** | Hộp chọn khi engine là OCR: “RapidOCR (Mặc định)” hoặc “Windows Media OCR (Native)”. |
| **Tốc độ lấy mẫu OCR** | Hộp chọn tần suất OCR: “Dùng mặc định trong Cài đặt”, “1 FPS (nhẹ hơn)”, “1.5 FPS”, “2 FPS”, “3 FPS”, “4 FPS (đèn flash ngắn)”. |
| **Chất lượng RapidOCR** | Hộp chọn: “Tiêu chuẩn (Mặc định)”, “Cân bằng”, “Nhanh”; chỉ hiện khi dùng RapidOCR. |

#### 23.3.5 Cài đặt nhận dạng (tab Nhận dạng & Phụ đề trong Settings)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Nhận dạng & Phụ đề** | Thẻ tab cấu hình engine nhận dạng, OCR, bộ lọc ASR. |
| **Giảm câu bị lặp** | Hộp kiểm bật bộ lọc giảm cụm từ lặp lại trong bản chép lời. |
| **Giảm câu tự xuất hiện trong khoảng lặng** | Hộp kiểm bật bộ lọc giảm phụ đề tự sinh trong khoảng lặng. |
| **Advanced** | Nút mở/đóng phần cài đặt ASR nâng cao. |
| **Quản lý tài nguyên** | Nút mở trình quản lý tài nguyên dùng chung ở chân hộp thoại Settings. |
| **Mở thư mục Voices** | Nút mở thư mục chứa giọng đọc ở chân hộp thoại Settings. |
| **Hủy** | Nút hủy và đóng hộp thoại Settings. |
| **Lưu** | Nút lưu cài đặt và đóng hộp thoại Settings. |

### 23.4 Dịch

#### 23.4.1 Hộp thoại Cài đặt dịch và kiểm tra prompt

| Nút | Tác dụng và điều kiện |
|---|---|
| **?** | Nút trợ giúp mở hướng dẫn cho hộp thoại dịch. |
| **Nhà cung cấp dịch** | Hộp chọn nhà cung cấp: “Google AI Studio (Gemini)”, “OpenAI”, “Ollama (Local)”, “Direct Browser AI (Gemini / ChatGPT Web)”, “Google Translate (free, no key)”, “Bing Translator (free, no key)”. Có tooltip nhắc đổi nhà cung cấp/API key trong Settings. |
| **Preset nội dung / prompt** | Hộp chọn preset prompt dịch theo ngôn ngữ nguồn/đích. |
| **Dùng nhân vật & ngữ cảnh đã lưu** | Hộp kiểm dùng nhân vật và ngữ cảnh hội thoại đã lưu; chỉ bật khi dự án có ngữ cảnh hội thoại đã lưu và mặc định được tích khi bật. Trạng thái bên dưới báo “Đã có nhân vật & ngữ cảnh được lưu”, “Chưa phân tích nhân vật & ngữ cảnh.” hoặc cảnh báo cần duyệt lại sau khi đổi nhãn người nói. |
| **Xem & chỉnh sửa nhân vật** | Mở hộp thoại “Nhân vật & ngữ cảnh” để sửa hồ sơ nhân vật và quy tắc xưng hô. |
| **Preset đã lưu** | Hộp chọn preset đã lưu; hiển thị tiếng Anh “Saved presets.” dù chưa có bản dịch, kèm danh sách preset đã lưu. |
| **Lưu preset** | Lưu prompt hiện tại thành preset; mở hộp nhập “Tên preset:”. Nếu trùng tên sẽ hỏi “Ghi đè preset {name}?” (Yes/No). |
| **Xóa preset** | Xóa preset đang chọn; chỉ bật khi đã chọn một preset đã lưu; hỏi xác nhận “Xóa preset {name}?” (Yes/No). |
| **Hủy** | Đóng hộp thoại mà không bắt đầu dịch. |
| **Dịch** | Nút chính xác nhận cài đặt và bắt đầu dịch phụ đề. |

#### 23.4.2 Hộp thoại Ngữ cảnh hội thoại & xưng hô (chỉ xem)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Đóng** | Đóng hộp thoại hiển thị ngữ cảnh hội thoại và xưng hô đã lưu. |

#### 23.4.3 Hộp thoại Bản dịch hiện có

| Nút | Tác dụng và điều kiện |
|---|---|
| **Dùng bản hiện có (Khuyến nghị)** | Dùng lại bản dịch đã có thay vì dịch lại. |
| **Dịch lại bằng AI** | Bỏ bản dịch hiện có và bắt đầu dịch lại bằng AI. |

#### 23.4.4 Hộp thoại tiến trình dịch

| Nút | Tác dụng và điều kiện |
|---|---|
| **Hủy (nút mặc định của hộp tiến trình)** | Hủy yêu cầu dịch đang chạy; trạng thái có thể hiển thị “Đang hủy yêu cầu dịch...” khi chờ dừng. Nhãn nút theo hệ thống. |

#### 23.4.5 Hộp thoại Viết lại phụ đề

| Nút | Tác dụng và điều kiện |
|---|---|
| **Phạm vi** | Hộp chọn “Tất cả phụ đề đã dịch” hoặc “Phụ đề đã đánh dấu”. |
| **Kiểu subtitle** | Hộp chọn kiểu viết lại từ file preset viết lại, có thêm mục “Tùy chỉnh”. |
| **Thêm chỉ dẫn tùy chỉnh** | Hộp kiểm hiện/ẩn ô nhập chỉ dẫn tùy chỉnh; thay đổi sẽ làm mất hiệu lực bản xem trước cũ. |
| **Chọn tất cả** | Chọn toàn bộ câu trong danh sách phạm vi viết lại. |
| **Bỏ chọn tất cả** | Bỏ chọn toàn bộ câu trong danh sách. |
| **Tạo bản xem trước** | Yêu cầu AI tạo bản viết lại thử; khi đang tạo đổi thành “Đang tạo...” và bị khóa; kiểm tra phải có ít nhất một câu được chọn trước khi tạo. |
| **Áp dụng bản viết lại** | Áp dụng kết quả viết lại đã xem trước vào phụ đề dịch; chỉ dùng sau khi đã tạo bản xem trước. |
| **Viết lại** | Nút trên tab Công cụ; chỉ hiện khi giai đoạn dịch hoàn tất; bật khi đã hoàn tất dịch, có bản chép lời và có văn bản dịch; khi đang viết lại đổi thành “Đang viết lại...”; mở hộp thoại Viết lại phụ đề. |

#### 23.4.6 Hộp thoại Cài đặt — tab Dịch bằng AI

| Nút | Tác dụng và điều kiện |
|---|---|
| **Quét tài khoản** | Quét tài khoản Google cho Browser AI; chỉ hiện trong khối Browser AI với nền tảng Gemini; đổi nhãn thành “Đang quét...” khi đang quét. |
| **Quét mô hình** | Quét model khả dụng trên web AI; hiện trong khối Browser AI; đổi nhãn thành “Đang quét...” khi đang quét. |
| **Cài đặt nhanh tiện ích** | Cài đặt nhanh tiện ích trình duyệt CapCap cho Browser AI. |
| **Mở tab Web AI** | Mở tab Web AI trên trình duyệt; hiện trong khối Browser AI. |
| **Kiểm tra kết nối** | Kiểm tra kết nối nhà cung cấp AI; chỉ hiện với nhà cung cấp AI (không phải Google/Bing/Browser AI); trạng thái cập nhật “Đang kiểm tra...”, “Đã kết nối: {model}”, hoặc thông báo lỗi. |
| **Đoạn chat tạm thời / Không lưu lịch sử chat (tránh rác danh sách chat)** | Hộp kiểm bật chế độ chat tạm thời cho Browser AI. |
| **Hủy** | Hủy và đóng hộp thoại Settings. |
| **Lưu** | Lưu cấu hình dịch và đóng hộp thoại Settings. |

### 23.5 Ngữ cảnh

#### 23.5.1 Trang Ngữ cảnh — điều khiển nhận diện và phân tích

| Nút | Tác dụng và điều kiện |
|---|---|
| **Nhận diện người nói** | Hộp kiểm bật nhận diện người nói; bị khóa khi đang xử lý; tooltip giải thích cách phát hiện người nói từ track âm thanh (với OCR) hoặc Nemotron-3 offline. Chỉ chạy khi bấm Phân tích. |
| **Chế độ** | Hộp chọn chế độ nhận diện người nói: “Tiêu chuẩn (≤4 người — nhanh)”, “Nhiều nhân vật (>4 người nói)”, “2 giọng: Nam / Nữ (gom theo giới tính)”; chỉ bật khi đã tích “Nhận diện người nói” và không bận. |
| **Phân tích ngữ cảnh & xưng hô** | Hộp kiểm bật phân tích ngữ cảnh và quy tắc xưng hô; bị khóa khi đang xử lý. |
| **Phân tích** | Chạy phân tích các tùy chọn đang tích; chỉ bật khi không bận, không có quy trình đang chạy, dự án đã mở, có bản chép lời và có ít nhất một trong hai tùy chọn nhận diện/phân tích được tích; tooltip báo lý do nếu thiếu bản chép lời. Nếu đã có phân tích sẽ hỏi xác nhận “Phân tích lại” trước khi thay thế. |
| **Duyệt & chỉnh sửa** | Mở hộp thoại Nhân vật & ngữ cảnh; chỉ bật khi không bận, dự án đã mở và có bản chép lời. |
| **Bộ nhớ series** | Mở hộp thoại Bộ nhớ series; chỉ bật khi không bận, dự án đã mở và có bản chép lời. Tooltip nhắc luồng: bản chép lời → nhãn người nói → xác nhận nhân vật → dùng cho tập này; phân tích lại là tùy chọn. |

#### 23.5.2 Hộp thoại Nhân vật & ngữ cảnh

| Nút | Tác dụng và điều kiện |
|---|---|
| **?** | Nút trợ giúp mở hướng dẫn cho hộp thoại Nhân vật & ngữ cảnh. |
| **Thêm nhân vật** | Mở hộp nhập tên nhân vật mới (“Thêm nhân vật” / “Tên”) và thêm vào danh sách. |
| **Chuyển toàn bộ lời thoại** | Chọn một nhân vật đích trong hộp chọn (“Chuyển toàn bộ lời thoại” / “Nhân vật”) rồi chuyển toàn bộ lời thoại sang nhân vật đó. |
| **Gộp nhân vật** | Gộp nhân vật đang chọn vào nhân vật khác sau khi xác nhận “Chuyển toàn bộ lời thoại và xóa hồ sơ nguồn?”. |
| **Phát đoạn video gốc** | Phát đoạn video gốc tương ứng câu đang chọn trong bảng. |
| **Tạm dừng** | Tạm dừng phát video gốc. |
| **Chuyển lời thoại đã chọn** | Chuyển các câu đang chọn sang nhân vật đích trong hộp chọn bên cạnh. |
| **Hồ sơ nhân vật** | Thẻ tab chỉnh hồ sơ nhân vật (tên, giới tính, vai trò, mô tả, engine/loại giọng/giọng đọc, bảng xưng hô với nhân vật khác). |
| **Ngữ cảnh chung** | Thẻ tab chỉnh văn bản ngữ cảnh chung của dự án. |
| **Đã kiểm tra ngữ cảnh & xưng hô** | Nút đánh dấu ngữ cảnh đã được kiểm tra (trong tab Ngữ cảnh chung). |
| **Cập nhật cần duyệt** | Thẻ tab xem các đề xuất cập nhật ngữ cảnh/nhân vật cần duyệt. |
| **Đã duyệt đề xuất** | Đánh dấu các đề xuất cập nhật đã duyệt và xóa danh sách chờ; chỉ bật khi có đề xuất. |
| **Hoàn tác thay đổi** | Khôi phục trạng thái ban đầu của hồ sơ, câu và phân công giọng trong phiên chỉnh sửa. |
| **Nhận diện người nói lại** | Chạy lại nhận diện người nói (có xử lý thay đổi chưa lưu trước khi chạy lại). |
| **Phân tích ngữ cảnh lại** | Chạy lại phân tích ngữ cảnh (có xử lý thay đổi chưa lưu trước khi chạy lại). |
| **Lưu** | Lưu các thay đổi hồ sơ/ngữ cảnh/phân công vào dự án. |
| **Lưu & dịch lại** | Lưu thay đổi rồi mở hộp thoại “Dịch lại” để chọn phạm vi dịch lại. |
| **Đóng** | Đóng hộp thoại; nếu có thay đổi chưa lưu sẽ hỏi “Có thay đổi chưa lưu” / “Lưu thay đổi trước khi đóng?” với các nút Lưu / Discard / Hủy. |
| **Toàn bộ phụ đề** | Nút trong hộp thoại “Dịch lại”: dịch lại toàn bộ phụ đề. |
| **Lời thoại đã chọn** | Nút trong hộp thoại “Dịch lại”: chỉ dịch lại các câu đang chọn. |
| **Hủy** | Nút trong hộp thoại “Dịch lại”: hủy thao tác dịch lại. |

#### 23.5.3 Hộp thoại Xem lại hồ sơ nhân vật & quy tắc xưng hô

| Nút | Tác dụng và điều kiện |
|---|---|
| **🔄 Phân tích lại theo góp ý** | Chạy lại phân tích hội thoại bằng AI kết hợp nội dung góp ý/chỉ dẫn người dùng; tooltip: “Chạy lại phân tích AI kết hợp với hướng dẫn/góp ý của bạn.”; trạng thái hiển thị “Đang phân tích lại...” và kết quả/lỗi. |
| **Bỏ qua xưng hô** | Bỏ qua quy tắc xưng hô nhân vật cho lần dịch này; tooltip: “Do not enforce any character pronoun rules for this translation.” |
| **Hủy** | Hủy và đóng hộp thoại xem lại ngữ cảnh. |
| **Tiếp tục dịch** | Chấp nhận hồ sơ nhân vật và quy tắc xưng hô hiện tại rồi tiếp tục quá trình dịch. |

### 23.6 Bộ nhớ series

#### 23.6.1 Hộp thoại Bộ nhớ series

| Nút | Tác dụng và điều kiện |
|---|---|
| **Chọn series** | Hộp chọn danh sách series hiện có; mục mặc định “Chọn series”. |
| **Tạo series mới** | Tạo series mới; mở hộp nhập “Tên series”; nếu đang có thay đổi chưa lưu sẽ hỏi “Bỏ các thay đổi chưa lưu?” (Discard/Hủy). |
| **Xóa series** | Xóa series đang chọn; hỏi xác nhận “Xóa bộ nhớ dùng chung này? Bản chụp trong dự án hiện có vẫn được giữ.” (Yes/No). |
| **Nhận diện người nói cho tập này / Nhận diện người nói lại** | Nút động theo trạng thái đã từng nhận diện người nói hay chưa; chạy lại nhận diện người nói cho toàn tập (tùy chọn). Tooltip nhắc có thể gán nhãn thiếu thủ công thay vì chạy lại. |
| **Thuật ngữ và quy tắc chung (tùy chọn)** | Nút gập/mở phần thuật ngữ và quy tắc dùng chung. |
| **Thêm thuật ngữ** | Thêm dòng thuật ngữ mới trong phần quy tắc chung. |
| **Xóa thuật ngữ** | Xóa thuật ngữ đang chọn. |
| **+ Thêm dòng** | Thêm dòng mới vào bảng từ viết tắt hoặc bảng từ không phải tiếng Việt (mỗi bảng có một nút). |
| **Xóa mục đã chọn** | Xóa các dòng đang chọn trong bảng từ viết tắt hoặc bảng từ không phải tiếng Việt (mỗi bảng có một nút). |
| **Lưu từ điển phát âm** | Lưu từ điển phát âm của series vào bộ nhớ series; thông báo “Đã lưu từ điển phát âm của series.”. |
| **Tập phim & quy tắc** | Thẻ tab quản lý nhân vật, quy tắc xưng hô, thuật ngữ của tập. |
| **Đồng nhất tên & Tìm/Thay thế** | Thẻ tab kiểm tra đồng nhất tên nhân vật và thay thế hàng loạt (xem 23.6.2). |
| **Từ điển phát âm** | Thẻ tab từ điển phát âm dùng chung của series. |
| **Dùng cho tập này** | Áp dụng bộ nhớ series cho tập hiện tại; có thể mở popup “Kiểm tra nhãn người nói” nếu còn câu thiếu nhãn hoặc nhân vật chưa liên kết. |
| **Cập nhật bộ nhớ series** | Lưu các thay đổi hiện tại vào bộ nhớ series dùng chung; thông báo “Đã cập nhật bộ nhớ series. Hãy dùng Dùng cho tập này để áp dụng thay đổi vào đây.” |
| **Bỏ liên kết series** | Gỡ quy tắc dùng chung của series khỏi tập hiện tại; hồ sơ nhân vật đã sao chép vẫn có thể sửa tại đây. Tooltip: “Remove shared rules from this project. Already copied character profiles remain editable here.” |
| **Đóng** | Đóng hộp thoại Bộ nhớ series; nếu có thay đổi chưa lưu sẽ hỏi “Bỏ các thay đổi chưa lưu?” (Discard/Hủy). |
| **Dùng an existing series** | Nút trong popup “Series memory”: dùng một series đã có. |
| **Tạo series mới từ tập này** | Nút trong popup “Series memory”: tạo series mới từ tập hiện tại. |
| **Hủy** | Nút trong popup “Series memory”: hủy thao tác. |

#### 23.6.2 Bảng Đồng nhất tên & Tìm/Thay thế

| Nút | Tác dụng và điều kiện |
|---|---|
| **Kiểm tra đồng nhất tên** | Kiểm tra các tên nhân vật/biến thể không thống nhất trong series đã liên kết. |
| **Đưa vào Tìm & Thay thế** | Đưa tên chuẩn/biến thể đang chọn vào ô Tìm & Thay thế. |
| **Chấp nhận là biến thể** | Chấp nhận một cách viết là biến thể hợp lệ của tên nhân vật chuẩn. |
| **Hàng trong bảng đồng nhất tên** | Bấm chọn một mục để bật **Đưa vào Tìm & Thay thế** và **Chấp nhận là biến thể**. |
| **Khớp nguyên từ / cụm từ** | Hộp kiểm giới hạn tìm kiếm theo nguyên từ/cụm từ. |
| **Phân biệt hoa thường** | Hộp kiểm phân biệt chữ hoa/chữ thường khi tìm và thay thế. |
| **Xem trước kết quả** | Xem trước các vị trí sẽ được thay thế trong phụ đề đã dịch của các tập liên kết. |
| **Ô chọn từng tập / từng câu trong cây kết quả xem trước** | Tích hoặc bỏ chọn tập và từng câu sẽ đưa vào thay thế; tích/bỏ cả tập đồng bộ các câu con. Tập đang chạy bị khóa và tự bỏ tích; các hàng còn lại chỉnh được khi không chạy. |
| **Áp dụng các thay thế đã chọn** | Áp dụng các thay thế đã chọn; chỉ khả dụng khi có kết quả xem trước/lựa chọn phù hợp. |
| **Bản sao lưu** (hộp chọn) | Chọn bản sao lưu để khôi phục; mỗi mục hiển thị mã bản sao lưu, thời điểm tạo, số câu và đánh dấu đã khôi phục nếu có. |
| **Khôi phục bản sao lưu** | Khôi phục bản sao lưu được chọn trong hộp “Bản sao lưu:”; chỉ bật khi có bản sao lưu được chọn. |

#### 23.6.3 Popup Kiểm tra nhãn người nói và xác nhận

| Nút | Tác dụng và điều kiện |
|---|---|
| **Nhận diện người nói cho tập này / Nhận diện người nói lại** | Nút động trong popup “Check speaker labels”, tùy trạng thái đã nhận diện trước đó; chạy lại nhận diện người nói cho tập (tùy chọn). |
| **Gán nhãn người nói thủ công** | Nút trong popup khi còn câu thiếu nhãn; mở bước chỉnh sửa nhãn người nói. |
| **Chỉ dùng các nhân vật đã chọn** | Nút trong popup khi có nhân vật chưa liên kết; chỉ áp dụng cho các nhân vật đã được chọn. |
| **Chỉ dùng thuật ngữ và quy tắc chung** | Nút trong popup; chỉ áp dụng thuật ngữ/quy tắc chung, không áp dụng hồ sơ nhân vật; bị khóa nếu series chưa có thuật ngữ/quy tắc. |
| **Quay lại chọn nhân vật** | Nút trong popup để quay lại bước chọn nhân vật. |
| **Xác nhận nhân vật** | Hộp xác nhận Yes/No khi có gợi ý liên kết nhân vật từ series. |
| **Discard** | Nút trong xác nhận “Bỏ các thay đổi chưa lưu?” để bỏ thay đổi và tiếp tục; nút còn lại là Hủy. |

### 23.7 TTS

#### 23.7.1 Trang Giọng đọc — Thiết lập giọng và thời gian

| Nút | Tác dụng và điều kiện |
|---|---|
| **Engine giọng đọc** | Hộp chọn engine: “Piper Voice”, “VieNeu TTS”, “OmniVoice (audio.cpp)”, “CapCut API (Beta)”, “ElevenLabs API”. |
| **OmniVoice generation quality** | Hộp chọn chất lượng tạo giọng OmniVoice; chỉ hiện khi engine là OmniVoice. |
| **Model giọng đọc** | Hộp chọn giọng đọc trong danh mục giọng khả dụng. |
| **+ Nhân bản giọng đọc** | Nút mở hộp thoại “Tạo bản sao giọng đọc”; chỉ hiện khi engine là “VieNeu TTS” hoặc “OmniVoice (audio.cpp)”; tooltip: “Create a new voice from a reference audio sample (VieNeu-TTS)”. |
| **Loại giọng** | Hộp chọn lọc giọng: “Bất kỳ”, “Nam”, “Nữ”. |
| **Tốc độ giọng** | Hộp chọn/nhập tốc độ giọng (các mốc 0.8x, 0.85x, 0.9x, 0.95x, 1.0x (Normal), 1.05x ... 2.0x). |
| **Đồng bộ thời gian giọng đọc** | Hộp chọn chế độ đồng bộ: “Off”, “Smart”, “Timeline Priority”, “Force Fit” và chế độ đọc theo nhịp. |
| **Tự động kéo dài video** | Hộp kiểm cho phép tự kéo dài video nếu giọng đọc còn vượt thời gian sau khi dùng khoảng trống; chỉ hiện khi chế độ đồng bộ hỗ trợ đọc theo nhịp. Tooltip: “Use gaps between lines first, then slow the video to fit the remaining speech.” |
| **Xem trước giọng đọc đã chọn** | Phát thử mẫu giọng đang chọn; khi đang tạo đổi nhãn thành “...” và bị khóa; nếu chưa có giọng/chưa chọn giọng/đang tạo sẽ hiện thông báo; sau khi xong trở lại nhãn cũ. |
| **TTS** | Mục menu con trong “Tạo” → “Từng bước” → “Tạo giọng đọc / TTS” (xem 23.1): chạy giai đoạn tạo giọng đọc. |
| **Bỏ qua (TTS)** | Mục menu con trong “Tạo” → “Từng bước” → “Tạo giọng đọc / TTS” (xem 23.1): bỏ qua giai đoạn tạo giọng đọc. |

#### 23.7.2 Thư viện xem trước giọng đọc

| Nút | Tác dụng và điều kiện |
|---|---|
| **Xem trước** | Nút “Preview” trên từng dòng giọng đọc trong thư viện; chỉ bật nếu mục giọng có media xem trước; khi đang phát nhãn đổi thành “Đang phát...”; mỗi dòng phát bằng trình phát riêng, không ảnh hưởng timeline chính. |
| **Đóng** | Đóng hộp thoại Thư viện xem trước giọng đọc và dừng phát thử. |

#### 23.7.3 Công cụ TTS trong tab Công cụ / thẻ câu

| Nút | Tác dụng và điều kiện |
|---|---|
| **Tất cả** | Mục lọc danh sách câu: hiện tất cả câu phụ đề. |
| **⚡ Chờ tạo TTS** | Mục lọc danh sách câu: chỉ hiện các câu cần tạo lại TTS (“Needs TTS”). |
| **Đã kéo dài** | Mục lọc danh sách câu: chỉ hiện các câu đã được kéo dài thời gian. |
| **Tạo lại giọng đọc** | Nút tạo lại giọng cho câu đang chọn (trong thẻ câu/inspector Âm thanh); nhãn có thể có tiền tố “⚡ ” khi câu đang chờ tạo TTS; tooltip/trạng thái theo câu đang chọn. |
| **⚡ Khớp giọng đọc toàn bộ** | Nút trong tab Công cụ; tự động căn thời gian giọng đọc cho toàn bộ câu; bật khi có câu phụ đề; hoàn tất hiện thông báo “Auto-Fit Voice Complete”. |
| **↺ Hoàn tác toàn bộ** | Nút hoàn tác toàn bộ các lần kéo giãn/đóng băng thời gian; bật khi có chỉnh thời gian hoặc có câu phụ đề. |
| **⚡ Fit Voice** | Nút trên thẻ câu khi giọng đọc vượt thời lượng câu; có thể đổi thành “⚡ Fit Voice (Slow +…)” khi cần kéo chậm thêm; dùng để căn giọng vào câu. |
| **+ Slow** | Nút trên thẻ câu có giọng vượt thời lượng: kéo chậm thời gian câu để khớp giọng. |
| **+ Freeze** | Nút trên thẻ câu: đóng băng khung hình để kéo dài thời lượng câu. |
| **❌ Revert** | Nút trên thẻ câu đã chỉnh thời gian: hoàn tác thay đổi thời gian của câu. |
| **Trước** | Nút điều hướng câu trước (biểu tượng “◀”, tooltip “Trước”) trong thẻ chỉnh sửa phụ đề. |
| **Tiếp** | Nút điều hướng câu tiếp theo (biểu tượng “▶”, tooltip “Tiếp”) trong thẻ chỉnh sửa phụ đề. |
| **Khôi phục thời gian** | Khôi phục thời gian bắt đầu/kết thúc của câu từ lần xử lý hoàn tất gần nhất; tooltip: “Khôi phục mốc bắt đầu/kết thúc sau lần chạy luồng thành công gần nhất.” |
| **Gộp với câu kế** | Gộp câu phụ đề hiện tại với câu kế tiếp; tooltip: “Gộp câu phụ đề này với câu kế tiếp”. |
| **Nhập SRT** | Nhập file SRT vào phụ đề đã dịch. |
| **Phân biệt hoa thường** | Hộp kiểm cho chức năng Tìm & Thay thế phụ đề. |
| **Thay thế tất cả** | Nút thực hiện thay thế tất cả trong Tìm & Thay thế phụ đề. |
| **Viết lại** | Nút mở hộp thoại Viết lại phụ đề (xem 23.4.5); chỉ hiện khi đã hoàn tất giai đoạn dịch; bật khi có bản chép lời và bản dịch. |
| **Trình chỉnh sửa phụ đề** | Nút mở hộp thoại “Trình chỉnh sửa phụ đề” (xem 23.7.4); chỉ hiện khi đã hoàn tất giai đoạn dịch; bật khi hoàn tất dịch và không đang phát xem lại. |
| **Từ điển chuẩn hóa** | Nút mở hộp thoại Từ điển chuẩn hóa (xem 23.8.2); chỉ hiện khi đã hoàn tất giai đoạn dịch; bật khi hoàn tất dịch và không đang phát xem lại. Tooltip tiếng Anh: “Project-specific Piper pronunciation dictionary”. |

#### 23.7.4 Hộp thoại Trình chỉnh sửa phụ đề

| Nút | Tác dụng và điều kiện |
|---|---|
| **?** (nút biểu tượng dấu hỏi) | Mở hướng dẫn CapCap cho hộp thoại Trình chỉnh sửa phụ đề; tooltip chuẩn của nút trợ giúp. |
| **Trước** | Chuyển tới câu phụ đề trước trong danh sách. |
| **Tiếp** | Chuyển tới câu phụ đề tiếp theo. |
| **Thay thế** | Thay thế một kết quả tìm kiếm hiện tại. |
| **Thay thế tất cả** | Thay thế tất cả kết quả tìm kiếm trong phụ đề. |
| **Xóa** (ô chọn từng dòng trong bảng) | Đánh dấu hoặc bỏ đánh dấu câu sẽ xóa khi bấm **Cập nhật**; dòng bị đánh dấu được tô nền khác. |
| **Xóa mục đã chọn** | Xóa (ẩn) câu phụ đề đang chọn khỏi danh sách. |
| **Khôi phục mục đã chọn** | Khôi phục câu đã xóa/ẩn đang chọn. |
| **Viết lại bằng AI…** | Mở quy trình viết lại bằng AI cho phụ đề/câu đang chọn (“AI Rewrite…”). |
| **Hủy** | Đóng hộp thoại mà không lưu chỉnh sửa. |
| **Cập nhật** | Lưu các chỉnh sửa phụ đề vào dự án. Nếu mọi câu đều được đánh dấu xóa, hỏi xác nhận trước khi áp dụng. |

#### 23.7.5 Hộp thoại Cài đặt — tab ElevenLabs và các nút TTS

| Nút | Tác dụng và điều kiện |
|---|---|
| **🔄 Đồng bộ danh sách giọng từ ElevenLabs** | Đồng bộ danh sách giọng, model và gói tài khoản ElevenLabs; khi chạy đổi nhãn thành “Đang đồng bộ...”; trạng thái báo đang tải, lỗi hoặc cảnh báo API key thay đổi giữa chừng. |
| **Quản lý tài nguyên** | Mở trình quản lý tài nguyên dùng chung ở chân hộp thoại Settings. |
| **Mở thư mục Voices** | Mở thư mục chứa giọng đọc ở chân hộp thoại Settings. |
| **Hủy** | Hủy và đóng hộp thoại Settings. |
| **Lưu** | Lưu cấu hình TTS và đóng hộp thoại Settings. |

### 23.8 Từ điển

#### 23.8.1 Nút mở Từ điển chuẩn hóa

| Nút | Tác dụng và điều kiện |
|---|---|
| **Từ điển chuẩn hóa** | Nút trong tab Công cụ mở hộp thoại “Từ điển chuẩn hóa”; chỉ hiện khi đã hoàn tất giai đoạn dịch; bật khi hoàn tất dịch và không đang phát xem lại. Nếu chưa mở dự án hoặc chưa hoàn tất dịch, chương trình hiện thông báo và không mở hộp thoại. |

#### 23.8.2 Hộp thoại Từ điển chuẩn hóa

| Nút | Tác dụng và điều kiện |
|---|---|
| **?** | Nút trợ giúp mở hướng dẫn cho hộp thoại Từ điển chuẩn hóa. |
| **Từ viết tắt** | Thẻ tab bảng từ viết tắt (cột từ viết tắt và phiên âm). |
| **Từ không phải tiếng Việt** | Thẻ tab bảng từ không phải tiếng Việt (cột từ gốc và phiên âm). |
| **+ Thêm dòng** | Thêm một dòng trống vào bảng của tab đang mở. |
| **Xóa mục đã chọn** | Xóa các dòng đang được chọn trong bảng của tab đang mở. |
| **Lưu tất cả** | Lưu toàn bộ từ điển phát âm của dự án; thành công hiện thông báo từ điển mới có hiệu lực ngay cho Xem trước giọng, Tạo lại giọng và TTS; thất bại hiện thông báo lỗi và không áp dụng thay đổi. |
| **Đóng** | Đóng hộp thoại Từ điển chuẩn hóa. |

### 23.9 Nhân bản giọng

#### 23.9.1 Hộp thoại Tạo bản sao giọng đọc

| Nút | Tác dụng và điều kiện |
|---|---|
| **?** | Nút trợ giúp mở hướng dẫn cho hộp thoại Tạo bản sao giọng đọc. |
| **Duyệt...** | Chọn file âm thanh mẫu tham chiếu; mở hộp chọn file và điền đường dẫn. |
| **▶ Play / ⏹ Stop** | Nút động phát hoặc dừng file âm thanh mẫu; ban đầu bị khóa cho tới khi chọn file âm thanh hợp lệ; khi đang phát đổi thành “⏹ Stop”. |
| **Hủy** | Đóng hộp thoại mà không tạo giọng nhân bản. |
| **Lưu giọng đọc** | Kiểm tra tên giọng, file âm thanh mẫu và văn bản tham chiếu; nếu thiếu sẽ hiện cảnh báo “Thiếu thông tin”; nếu lỗi lưu hiện “Lỗi sao chép giọng”; thành công lưu giọng mới vào danh mục giọng và đóng hộp thoại. |

### 23.10 Nâng cao

#### 23.10.1 Trang Nâng cao — Log runtime

| Nút | Tác dụng và điều kiện |
|---|---|
| **Nâng cao** | Thẻ tab chuyển sang trang Nâng cao (trùng với danh sách tab ở 23.1.1). |
| **Xuất log** | Xuất log runtime ra file để phục vụ gỡ lỗi/báo lỗi. |
| **Xóa log** | Xóa nội dung log runtime hiện tại. |
| **Cài đặt nâng cao (nút gập)** | Nút gập có nhãn “▼/▶ Cài đặt nâng cao” nhưng bị ẩn cố định nên không xuất hiện trên giao diện. |

#### 23.10.2 Music Layer (trong tab Âm thanh)

| Nút | Tác dụng và điều kiện |
|---|---|
| **Thêm Music Layer** | Chọn file âm thanh và thêm thành track nhạc nền độc lập (A2) trên timeline; bật khi có video nguồn, không ở chế độ xem lại và không đang tạo giọng. Tooltip: “Choose an audio file and add it as an independent music track.” |

#### 23.10.3 Hộp thoại Cài đặt — các nút dùng chung

| Nút | Tác dụng và điều kiện |
|---|---|
| **Cài đặt** | Tiêu đề hộp thoại Settings (mở từ nút Cài đặt ngoài giao diện chính). |
| **Nhận dạng & Phụ đề** | Thẻ tab cài đặt nhận dạng/phụ đề (xem 23.3.5). |
| **Dịch bằng AI** | Thẻ tab cài đặt nhà cung cấp dịch (xem 23.4.6). |
| **ElevenLabs** | Thẻ tab cài đặt ElevenLabs (xem 23.7.5). |
| **CapCut** | Thẻ tab cấu hình CapCut API (địa chỉ/ token kết nối CapCut). |
| **Quản lý tài nguyên** | Nút dùng chung mở trình quản lý tài nguyên. |
| **Mở thư mục Voices** | Nút dùng chung mở thư mục giọng đọc. |
| **Hủy** | Hủy và đóng hộp thoại Settings. |
| **Lưu** | Lưu toàn bộ cài đặt và đóng hộp thoại Settings. |

### 23.11 Ghi chú ẩn, loại bỏ và phần chưa xác minh

- Các nút sau tồn tại nhưng **bị ẩn cố định/không hiển thị** trên giao diện hiện tại: Extract Audio, Separate Voice and Background, Create Original Subtitle, Import Original Subtitle, Translate to Vietnamese, Apply Edited Subtitle To Preview, Show Processed Files, Open Temp Folder; nút gập Cài đặt nâng cao; biểu tượng làm mờ trên thanh xem trước; các mục chọn Keep extracted audio, Auto refresh exact frame preview, Keep timeline, Use AI Rewrite Dubbing for voice timing; các mục chọn nguồn âm thanh cũ.
- Nút trợ giúp **?** trong một số hộp thoại có tooltip “Hướng dẫn (F1) – Shift+F1 để soi nút điều khiển”.
- Chưa xác nhận nút **Tạo giọng đọc / Trộn âm thanh** (nhãn khi đang chạy: **Đang tạo... (TTS)**) có hiển thị thực tế hay không.
- Chưa xác nhận nút tạo lại giọng đọc cho câu đang chọn có hiển thị thực tế trong các màn hình đã rà soát hay không.
- Nhãn hộp kiểm “không hiển thị lại” trong hộp thoại duyệt ngữ cảnh chưa xác định được chuỗi hiển thị; không đưa vào bảng để tránh suy đoán.
- Một số chuỗi chưa có bản dịch nên hiển thị tiếng Anh: **Import Transcript File.**, **Import Translated File.**, **Saved presets.**, tooltip **Render a fresh preview using current subtitle and audio**; **AI Rewrite…** đã có bản dịch **Viết lại bằng AI…**.
- Chưa rà soát trọn vẹn toàn bộ giao diện; các màn hình ngoài phạm vi (Media, Style chi tiết, bố cục, mở đầu/kết thúc, tóm tắt, đánh giá kết quả, trình quản lý tài nguyên, các hộp thoại xác nhận chuẩn của hệ thống) không được liệt kê đầy đủ trong phụ lục này. Điều kiện bật/tắt chi tiết của một số nút trong Trình chỉnh sửa phụ đề và bảng Đồng nhất tên cần đối chiếu thêm.

## 24. Tóm tắt, Recap Studio, mở đầu–kết thúc, trailer, ảnh bìa, chuyển cảnh, đánh giá kết quả và đề xuất AI

Phụ lục này liệt kê các nút bấm, nút chọn, nút biểu tượng, mục/hộp chọn thao tác và liên kết bấm được của Tóm tắt, Recap Studio, mở đầu–kết thúc, trailer, ảnh bìa, chuyển cảnh, đánh giá kết quả và đề xuất AI. Nhãn tiếng Việt theo bản dịch giao diện. Không liệt kê riêng ô nhập số/chữ thuần.

### Tab Tóm tắt (sidebar trái)

| Nút | Tác dụng và điều kiện |
| --- | --- |
| Hộp chọn **Thời lượng mục tiêu** (số phút) | Chọn thời lượng mục tiêu cho kịch bản recap; mặc định là mốc cuối của danh sách thời lượng. |
| **Tạo tóm tắt** / **Tóm tắt lại** | Gửi các câu phụ đề gốc đến nhà cung cấp AI đã chọn để tạo/cập nhật bản tóm tắt; nhãn đổi thành “Tóm tắt lại” khi đã có kết quả. Chỉ bật khi có bản chép lời, có thư mục dự án và không bận. Hiện hộp xác nhận gửi các câu phụ đề gốc đến nhà cung cấp AI đã chọn để tạo tóm tắt và hộp tiến trình có nút **Hủy**. |
| **Sao chép tóm tắt** | Sao chép toàn bộ văn bản kết quả tóm tắt vào clipboard; chỉ hiện khi đã có kết quả tóm tắt. |
| **Mở Recap** | Mở hộp thoại Recap Studio; chỉ bật khi có bản chép lời, có dự án và đã có tóm tắt hoặc bản nháp recap. Tooltip báo “Hãy tạo hoặc nhập phụ đề trước.” khi thiếu bản chép lời. |
| **Tạo gợi ý hook** | Gửi bản tóm tắt video đến AI để tạo 3 gợi ý hook; chỉ hiện khi có kết quả tóm tắt, chỉ bật khi có bản chép lời, kết quả không cũ và không bận. Có hộp xác nhận gửi bản tóm tắt video đến nhà cung cấp AI đã chọn để tạo gợi ý hook và hộp tiến trình **Hủy**. |
| **Sao chép** (3 nút cạnh 3 gợi ý hook) | Mỗi nút sao chép nội dung hook tương ứng vào clipboard; chỉ hiện khi kết quả có đủ 3 gợi ý hook. |
| Liên kết mốc thời gian mm:ss trong kết quả tóm tắt | Bấm để tua video tới mốc thời gian tương ứng của ý chính/nhân vật; chỉ có ở các mục có mốc thời gian. |
| Tạo kịch bản recap / **Tạo lại recap** | Nút tạo kịch bản recap bằng AI theo thời lượng mục tiêu; nhãn là “Tạo lại recap” khi đã có bản nháp. Chỉ bật khi đã có tóm tắt không cũ và có bản chép lời, không bận. Hiện cảnh báo khi thiếu tóm tắt hoặc bản chép lời/tóm tắt đã đổi; hộp xác nhận nêu số phút và cảnh báo thay bản nháp hiện tại; hộp tiến trình có **Hủy**. |
| Thẻ **Lời dẫn** / **Giọng đọc** | Chuyển giữa hai tab trong Inspector của panel recap; toàn bộ Inspector chỉ bật khi đã có bản nháp kịch bản. |
| **Lời thoại tham chiếu** (nút công cụ có mũi tên phải/xuống) | Mở/đóng danh sách trích dẫn lời thoại của cảnh đang chọn; chỉ hiện khi cảnh có dẫn chứng lời thoại. Các mốc thời gian trong danh sách bấm được để tua video nếu dữ liệu tham chiếu còn khớp. |
| **Sao chép lời dẫn** | Sao chép lời dẫn của tất cả cảnh không rỗng, ngăn cách bằng dòng trống; nằm ở cuối tab Lời dẫn, dùng khi có bản nháp. |
| Hộp chọn **Engine**, **Giới tính** (Bất kỳ / Nam / Nữ), **Giọng** (Chọn giọng recap / Không có giọng phù hợp bộ lọc. / danh sách giọng) | Lọc và chọn giọng tiếng Việt cho recap; bị khóa khi đang bận tạo giọng/recap/AI hoặc đang dựng. Hộp chọn Giọng bị khóa nếu không có giọng khớp bộ lọc; chọn giọng sẽ lưu vào bản nháp. |
| **Tạo giọng đoạn này** | Tạo TTS cho lời dẫn của cảnh đang chọn; chỉ bật khi không bận, đã chọn giọng hợp lệ và lời dẫn cảnh không rỗng. Có thể yêu cầu tài nguyên giọng; tạm dừng phát xem thử. |
| **Nghe** | Phát file giọng đã tạo của cảnh đang chọn; chỉ bật khi không bận và cảnh đang chọn đã có file giọng. Dừng xem thử khác trước khi phát. |
| Hộp tiến trình tạo tóm tắt / gợi ý hook / kịch bản recap: **Hủy** | Hủy tác vụ AI đang chạy, đóng hộp tiến trình và hiện thông báo đã hủy. |

### Recap Studio — hộp thoại “Dựng video recap”

| Nút | Tác dụng và điều kiện |
| --- | --- |
| **Tránh trùng cảnh** (checkbox) | Mặc định bật; bật khi có bản nháp và đã tải thời lượng video gốc, không bận. Khi đổi sẽ lưu vào bản nháp và gợi ý lại các cảnh tự động, ưu tiên đoạn gốc ít trùng nhau. |
| **Tạo giọng đọc recap** | Tạo TTS cho mọi cảnh có lời dẫn nhưng chưa có file giọng; nằm ở thanh tác vụ trên của Recap Studio. Chỉ bật khi không bận, đã chọn giọng và còn cảnh thiếu giọng; tooltip nhắc chọn giọng tiếng Việt nếu chưa chọn. Hiện dòng tiến trình riêng có nút **Hủy**. |
| **Tạo phụ đề từ lời dẫn** (checkbox) | Mặc định tắt mỗi lần mở hộp thoại; bật khi không bận. Khi bật và dựng video đầy đủ (không phải xem trước), phụ đề được tạo từ lời dẫn và đưa vào dự án recap mới. |
| **Mở recap thành dự án mới** | Dựng MP4 recap đầy đủ rồi mở thành dự án mới và đóng Recap Studio. Chỉ bật khi không bận, có cảnh và mọi cảnh đủ điều kiện dựng (có đoạn cắt hợp lệ và file giọng); tooltip liệt kê cảnh thiếu. Nếu có cảnh lệch thời lượng hình/lời dẫn và không dùng bộ nhớ đệm xem trước, hiện hộp xác nhận “Lệch thời lượng” (Có/Không; Có = tiếp tục giữ khung cuối/thêm khoảng lặng, Không = hủy). Hiện hộp tiến trình có **Hủy**. |
| **?** (nút biểu tượng dấu hỏi) | Mở hướng dẫn CapCap cho Recap Studio; tooltip “Hướng dẫn (F1) · Shift+F1 để soi từng nút”. |
| **Hủy** (trong dòng tiến trình tạo giọng recap) | Hủy tác vụ tạo giọng recap đang chạy; chỉ hiện khi có tiến trình giọng và bật khi chưa ở trạng thái đang hủy. |
| **Hủy** (trong hộp tiến trình dựng/xem trước recap) | Hủy job dựng video hoặc xem trước điểm nối, đóng hộp tiến trình và báo “Đã hủy dựng video recap.” |
| Hộp chọn **Thời lượng mục tiêu** (số phút) | Chọn thời lượng khi tạo/tạo lại kịch bản recap trong Recap Studio. |
| **Tạo kịch bản recap** / **Tạo lại recap** | Giống tab Tóm tắt nhưng gọi từ hộp thoại Recap Studio; hộp xác nhận gắn với cửa sổ Recap Studio; khi thành công tạo bản nháp mới và giữ lựa chọn tránh trùng cảnh/giọng cũ nếu có. |
| Danh sách **Cảnh trong bản recap** | Bấm một cảnh để chọn; cập nhật lời dẫn, tham chiếu, timeline, điểm cắt và vị trí xem thử. |
| **Lời thoại tham chiếu** / liên kết mốc thời gian | Giống tab Tóm tắt: mở/đóng trích dẫn và tua video gốc nếu tham chiếu còn khớp. |
| **Sao chép lời dẫn** | Sao chép lời dẫn các cảnh không rỗng trong bản nháp recap. |
| **Video gốc** (nút bật/tắt) | Chuyển vùng xem sang video gốc để chọn đoạn cắt; chỉ bật khi không bận và đã có trình phát. Tooltip “Xem video gốc và chọn đoạn cắt.” |
| **Bản recap** (nút bật/tắt) | Dựng và phát bản recap đã ghép kèm lời dẫn; chỉ bật khi không bận, có cảnh và mọi cảnh đủ điều kiện dựng, đã có trình phát. Tooltip liệt kê cảnh thiếu hoặc “Xem bản recap đã ghép với lời dẫn.” |
| Thanh trượt xem trước (slider) | Tua bản recap đang xem trước; chỉ hiện khi đang ở chế độ Bản recap, bật khi video tua được và không bận. |
| Thước thời gian video gốc (bấm/kéo) | Tua video gốc; chỉ hiện khi không ở chế độ Bản recap, bật khi video tua được và không bận. |
| **Phát** | Phát video trong vùng xem; chỉ bật khi video đã tải xong, không bận/không có job AI-giọng-recap và đang không phát. Nếu đã hết video thì phát lại từ đầu; dừng nghe thử giọng recap trước. |
| **Tạm dừng** | Tạm dừng video đang phát; chỉ bật khi đang phát và không bận. |
| Timeline recap — bấm khối cảnh | Chọn cảnh và tua tới vị trí bấm trên timeline (cảnh bị khóa khi đang dựng). |
| Timeline recap — kéo tay nắm mép cảnh | Chỉnh điểm cắt đầu/cuối của cảnh đang chọn; bắt đầu kéo sẽ tạm dừng phát, thả ra tự áp dụng điểm cắt nếu nút **Áp dụng điểm cắt** đang bật. Tooltip “Kéo một mép để chỉnh điểm cắt của clip đang chọn.” |
| **Áp dụng điểm cắt** | Lưu khoảng cắt thủ công từ ô Bắt đầu/Kết thúc cho cảnh đang chọn; chỉ bật khi không bận, có cảnh và video gốc dài ít nhất 0,1 giây. Báo “Điều chỉnh mốc cảnh để chọn ít nhất 0,1 giây.” nếu khoảng không hợp lệ. |
| **Xem cảnh đã chọn** | Phát riêng cảnh nguồn đang chọn đến hết điểm cắt; chỉ bật khi có khoảng cắt hợp lệ, không bận, video tua được, có trình phát và đang không ở chế độ Bản recap. |
| **Gợi ý lại cảnh** | Gợi ý lại khoảng cảnh tự động cho cảnh đang chọn từ phụ đề/lời dẫn; chỉ bật khi có cảnh, có dữ liệu nguồn, đã tải thời lượng video và không bận. |
| **Khôi phục điểm cắt** | Khôi phục điểm cắt tự động đã lưu trước lần chỉnh tay đầu tiên hoặc dựng lại mốc tự động từ phụ đề và lời dẫn; chỉ bật khi không bận và cảnh hiện tại có mốc gốc để khôi phục. Tooltip thay đổi theo trạng thái “Trả cảnh về điểm cắt tự động trước lần chỉnh tay đầu tiên.” / “Dựng lại mốc tự động từ phụ đề và thời lượng lời dẫn.” |
| Hộp chọn **Engine**, **Giới tính**, **Giọng**; **Tạo giọng đoạn này**; **Nghe** | Dùng chung panel recap trong Recap Studio; điều kiện như mục tab Tóm tắt. Nút **Tạo giọng đọc recap** được chuyển lên thanh tác vụ trên của Recap Studio. |
| Hộp chọn **Chuyển cảnh** (Cắt thẳng / Mờ dần / Chuyển qua đen / Chuyển qua trắng / Hòa tan) | Chọn hiệu ứng chuyển cảnh giữa cảnh đang chọn và cảnh kế tiếp; chỉ bật khi không bận và cảnh đang chọn có cảnh kế tiếp. Đổi hiệu ứng sẽ lưu vào bản nháp và ghi nhớ trạng thái để hoàn tác. |
| **Thời lượng** (chuyển cảnh Recap) | Đặt thời lượng chuyển cảnh; bị khóa khi hiệu ứng là Cắt thẳng. |
| **Xem chuyển cảnh** (Recap) | Dựng xem trước quanh điểm nối của cảnh đang chọn; chỉ bật khi có thể dựng recap, có trình phát và cảnh có cảnh kế tiếp. Có hộp tiến trình **Hủy**. |
| **Áp dụng tất cả** (Recap) | Áp dụng chuyển cảnh hiện tại cho mọi điểm nối giữa các cảnh (trừ cảnh cuối); chỉ dùng khi cảnh đang chọn có cảnh kế tiếp và không bận; lưu vào bản nháp, ghi nhớ để hoàn tác. |
| **Hoàn tác chuyển cảnh** | Hoàn tác lần đổi chuyển cảnh gần nhất trên bản nháp hiện tại; chỉ bật khi không bận, có trạng thái hoàn tác và đúng bản nháp đó. |
| Hộp xác nhận **Lệch thời lượng**: Có / Không | Chỉ hiện khi dựng/xem trước có cảnh lệch thời lượng hình và lời dẫn (và không có bộ nhớ đệm xem trước). Có: tiếp tục giữ khung cuối khi hình ngắn hơn hoặc thêm khoảng lặng khi lời dẫn ngắn hơn; Không: dừng dựng. |

### Mở đầu và kết thúc — sidebar trái

| Nút | Tác dụng và điều kiện |
| --- | --- |
| Checkbox **Ảnh bìa**, **Trailer**, **Intro**, **Outro** (4 nút) | Bật/tắt từng phần để đưa vào xuất video; mặc định tắt cả 4, kể cả dự án cũ. Khi bật một phần cần tệp mà tệp chưa có/không tồn tại, tự mở hộp chọn tệp; hủy chọn tệp sẽ trả checkbox về trạng thái cũ. Thay đổi được lưu vào dự án. Tắt phần đang chọn sẽ chuyển sang phần đang bật kế tiếp hoặc Video chính. |
| **↑** (nút mũi tên lên, 3 nút cho Ảnh bìa/Trailer/Intro) | Đưa phần mở đầu lên một vị trí trong thứ tự; tooltip/accessible name “Đưa lên”. Chỉ bật khi phần đó không đứng đầu; không hiện với Outro (Outro cố định cuối). Không đổi trạng thái bật hay mở hộp thoại; lưu thứ tự vào dự án. |
| **↓** (nút mũi tên xuống, 3 nút cho Ảnh bìa/Trailer/Intro) | Đưa phần mở đầu xuống một vị trí; tooltip/accessible name “Đưa xuống”. Chỉ bật khi phần đó không đứng cuối trong nhóm mở đầu; không hiện với Outro. |
| **Chỉnh sửa** / **Thiếu tệp** (mỗi hàng Ảnh bìa/Trailer/Intro/Outro) | Chọn phần để chỉnh trong Inspector; tooltip hiện đường dẫn tệp. Nhãn đổi thành “Thiếu tệp” khi có đường dẫn nhưng tệp không tồn tại. Trailer mở bảng Trailer; các phần khác mở bảng nguồn. |
| **Xem trước phần ghép** | Dựng xem thử các phần phụ đang bật theo thứ tự, không gồm Video chính và cắt thẳng ở điểm nối trước Video chính. Chỉ bật khi có hơn 1 phần đang bật (tức có ít nhất một phần phụ). Trước khi dựng sẽ kiểm tra hợp lệ các phần đang bật; nếu lỗi thì chọn phần lỗi và báo lý do, không dựng. |
| Hộp chọn **Preset đã lưu…** | Liệt kê preset đã lưu theo tên; chọn preset sẽ áp dụng cấu hình (đường dẫn, thứ tự, chuyển cảnh; với Trailer chỉ lấy chuyển cảnh còn cảnh trailer hiện tại được giữ lại), lưu dự án và chọn phần phụ đầu tiên đang bật. |
| **Lưu preset** | Lưu cấu hình hiện tại thành preset có tên; mở hộp nhập “Tên preset:” (tiêu đề “Lưu preset”). Nếu tên đã tồn tại, hỏi “Ghi đè preset {name}?” (Có/Không). Không lưu nếu hủy hoặc tên rỗng. |
| **Xóa preset** | Xóa preset đang chọn sau khi xác nhận “Xóa preset {name}?” (Có/Không); chỉ bật khi hộp chọn đang trỏ tới một preset người dùng (không phải mục “Preset đã lưu…”). |
| **Hủy** (nút hủy job ở sidebar) | Hủy công việc nền đang chạy của phần ghép (xem trước, lấy ảnh bìa, lưu ảnh), xóa tệp tạm nếu có và xóa trạng thái; chỉ hiện khi đang có job. |

### Thanh phần ghép và trình phát xem thử (vùng preview)

| Nút | Tác dụng và điều kiện |
| --- | --- |
| Nút phần **Ảnh bìa**, **Trailer**, **Intro**, **Video chính**, **Outro** | Chỉ hiện các phần đang bật khi có hơn 1 phần; bấm để chọn phần đó trong Inspector (Video chính chọn layer video). Ảnh bìa/Trailer/Intro có thể kéo thả để đổi thứ tự mở đầu (tooltip “Kéo để đổi thứ tự các đoạn mở đầu”); Outro và Video chính không kéo đổi thứ tự theo mã hiện tại. |
| Nút nối **◇** / **◆** | Nằm giữa hai phần liền kề đang bật; hiện **◆** nếu phần trước có hiệu ứng chuyển cảnh khác Cắt thẳng, ngược lại **◇**. Tooltip “Chuyển cảnh · {phần trước} → {phần sau}”. Bấm để mở Inspector chuyển cảnh tại đúng điểm nối. |
| **Phát** / **Tạm dừng** (trình phát xem thử) | Phát hoặc tạm dừng video xem thử phần ghép/đoạn gốc/chuyển cảnh; nếu đã hết video thì phát lại từ đầu. Nhãn đổi theo trạng thái phát. |
| Thanh trượt tua (slider) của trình phát xem thử | Kéo để tua video đang xem thử. |
| **Về video chính** | Dừng trình phát xem thử, xóa nguồn, ẩn khung xem thử, hiện lại video chính và xóa tệp xem trước tạm. |

### Ảnh bìa — Inspector khi chọn Ảnh bìa

| Nút | Tác dụng và điều kiện |
| --- | --- |
| **Chọn tệp** | Mở hộp chọn ảnh (chỉ ảnh) để đặt nguồn ảnh bìa; lưu đường dẫn, loại ảnh và đặt lại mốc cắt. |
| **Lấy ảnh tại vị trí phát** | Chỉ hiện ở phần Ảnh bìa; chụp khung hình từ video chính tại vị trí phát hiện tại vào tệp tạm rồi đặt làm ảnh bìa. Chạy nền, có nút **Hủy** ở sidebar khi đang chạy. |
| **Lưu ảnh JPG / PNG** | Chỉ hiện ở phần Ảnh bìa; chỉ bật khi tệp ảnh bìa hiện tại tồn tại. Mở hộp lưu ảnh PNG/JPEG (mặc định tên “cover”), tự thêm đuôi nếu thiếu; lưu ảnh riêng không làm đổi thời lượng video. Chạy nền, có **Hủy**. |
| Hộp chọn **Canvas** (Fit / Lấp đầy) | Chọn cách đưa ảnh vào khung; cập nhật cấu hình ảnh bìa. |
| **Xem trước đoạn gốc** | Chỉ bật khi tệp ảnh bìa tồn tại; dựng xem thử ảnh bìa như một đoạn (tiêu đề “Xem trước đoạn gốc · Ảnh bìa”) trong trình phát xem thử; có **Hủy** khi đang dựng. |
| Nút phần **Ảnh bìa**, **↑**, **↓**, **Chỉnh sửa/Thiếu tệp**, **Xem trước phần ghép**, **◇/◆** | Dùng chung như mục sidebar/thanh phần ghép; xem điều kiện ở các bảng trên. |

### Trailer — Inspector khi chọn Trailer

| Nút | Tác dụng và điều kiện |
| --- | --- |
| Hộp chọn **Nguồn trailer** (Video chính / Video bên ngoài) | Chọn nguồn trailer; bị khóa khi AI đang chạy hoặc đang có bản nháp AI chưa duyệt/thay/bỏ. Đổi nguồn sẽ hiện bảng Video chính hoặc bảng nguồn ngoài và lưu cấu hình. |
| **Chọn tệp** (nguồn ngoài) | Mở hộp chọn video cho trailer ngoài; đặt nguồn thành Video bên ngoài, loại video, đặt lại mốc cắt và lưu. |
| **Xem trước đoạn gốc** (nguồn ngoài) | Dựng xem thử clip trailer ngoài (tiêu đề “Xem trước đoạn gốc · Trailer”); chỉ bật khi tệp tồn tại; có **Hủy** khi đang dựng. |
| Hộp chọn **Canvas** (Fit / Lấp đầy) | Chọn cách đưa video trailer ngoài vào khung; dùng chung bảng nguồn. |
| Hộp chọn **Âm thanh gốc** / **Lồng tiếng** | Chọn nguồn tiếng cho trailer lấy từ Video chính; mục “Lồng tiếng” bị vô hiệu nếu dự án chưa có video hoặc chưa có file giọng lồng tiếng. Đổi lựa chọn sẽ lưu/cập nhật bản nháp. |
| **Phụ đề** (checkbox) | Bật/tắt phụ đề cho trailer lấy từ Video chính; khi xuất/kiểm tra, nếu bật mà không có phụ đề đang dùng sẽ báo “No subtitles are available.” (kiểm tra hợp lệ ở controller). |
| **AI gợi ý cảnh** | Chỉ hiện khi chưa có bản nháp AI và không có job AI. Kiểm tra có lời thoại kèm mốc thời gian (nếu không báo “Cần lời thoại có mốc thời gian.”); hỏi xác nhận gửi lời thoại có mốc thời gian và tóm tắt nếu có đến nhà cung cấp AI đã chọn (tiêu đề Trailer, Có/Không, mặc định Không); chạy nền, đổi nút thành **Hủy**, khóa nguồn trailer, hiện “Đang chọn cảnh…”. Thành công tạo bản nháp AI; lỗi hiện “Lỗi AI. {error}”; nguồn đổi giữa chừng báo “Nguồn đã đổi. Hãy thử lại.” |
| **Hủy** (hủy AI gợi ý cảnh) | Chỉ hiện khi job AI đang chạy; yêu cầu dừng job, hiện lại nút **AI gợi ý cảnh**, ẩn nút Hủy, báo “Đã hủy.” và mở khóa nguồn trailer. |
| **Thay trailer** | Chỉ hiện khi có bản nháp AI; chỉ bật khi bản nháp có ít nhất một cảnh. Thay trailer hiện tại bằng bản nháp (giữ trạng thái bật/tắt và chuyển cảnh ngoài của trailer), rồi lưu/publish. |
| **Bỏ nháp** | Chỉ hiện khi có bản nháp AI; bỏ bản nháp, trở về trailer hiện tại và không lưu thay đổi nháp. |
| Danh sách cảnh trailer | Bấm chọn cảnh để sửa mốc cắt/chuyển cảnh; hiển thị dạng “số thứ tự: bắt đầu → kết thúc (giây)”. Trong lúc có bản nháp, sửa danh sách chỉ tác động bản nháp đến khi **Thay trailer**. |
| **↑** (đổi thứ tự cảnh) | Đưa cảnh đang chọn lên trước một vị trí; chỉ bật khi cảnh đang chọn không phải cảnh đầu. Lưu/publish (hoặc sửa bản nháp). |
| **↓** (đổi thứ tự cảnh) | Đưa cảnh đang chọn xuống sau một vị trí; chỉ bật khi có cảnh kế tiếp. |
| **Xóa** | Xóa cảnh đang chọn; chỉ bật khi có cảnh hợp lệ đang chọn. Lưu/publish (hoặc sửa bản nháp). |
| **Xem cảnh** | Dựng xem thử riêng cảnh đang chọn; chỉ bật khi có cảnh hợp lệ đang chọn. Có hộp tiến trình **Hủy**. |
| **Đánh dấu đầu** | Ghi thời điểm phát hiện tại của video gốc (đã quy đổi nếu có time-warp) vào ô bắt đầu của cảnh. |
| **Đánh dấu cuối** | Ghi thời điểm phát hiện tại của video gốc vào ô kết thúc của cảnh. |
| **Sửa cảnh** | Cập nhật mốc bắt đầu/kết thúc cho cảnh đang chọn; chỉ bật khi có cảnh hợp lệ. Nếu khoảng không hợp lệ hoặc vượt thời lượng video, báo “Chọn khoảng hợp lệ trong video.” và không lưu. |
| **Thêm cảnh** | Thêm cảnh mới từ khoảng bắt đầu/kết thúc đang nhập; kiểm tra khoảng hợp lệ trong video, báo lỗi nếu sai; sau khi thêm chọn cảnh mới và lưu/publish (hoặc sửa bản nháp). |
| **Xem trailer** | Dựng xem thử toàn bộ trailer (dùng bản nháp nếu đang có, kèm lựa chọn âm thanh/phụ đề); chỉ bật khi có ít nhất một cảnh. Có **Hủy** khi đang dựng. |
| Hộp chọn **Chuyển cảnh** (Cắt thẳng / Mờ dần / Chuyển qua đen / Chuyển qua trắng / Hòa tan) | Chỉ hiện khi cảnh đang chọn có cảnh kế tiếp; chọn hiệu ứng chuyển sang cảnh kế tiếp. Lưu/publish hoặc sửa bản nháp. |
| **Thời lượng** / **Hòa âm giữa hai đoạn** | Chỉ dùng khi hiệu ứng chuyển cảnh khác Cắt thẳng; đặt thời lượng và bật/tắt hòa âm giữa hai cảnh. |
| **Xem chuyển cảnh** (Trailer) | Dựng xem thử điểm nối giữa cảnh đang chọn và cảnh kế tiếp; có **Hủy** khi đang dựng. |
| **Áp dụng tất cả** (Trailer) | Áp dụng thông số chuyển cảnh hiện tại cho mọi điểm nối giữa các cảnh trailer (trừ cảnh cuối); lưu/publish hoặc sửa bản nháp. |

### Intro / Outro — Inspector khi chọn Intro hoặc Outro

| Nút | Tác dụng và điều kiện |
| --- | --- |
| **Chọn tệp** | Mở hộp chọn ảnh hoặc video cho Intro/Outro; tự xác định loại theo đuôi tệp, đặt lại mốc cắt và lưu. |
| **Xem trước đoạn gốc** | Dựng xem thử riêng đoạn Intro/Outro (tiêu đề “Xem trước đoạn gốc · Intro” hoặc “… · Outro”); chỉ bật khi tệp nguồn tồn tại; có **Hủy** khi đang dựng. |
| Hộp chọn **Canvas** (Fit / Lấp đầy) | Chọn cách đưa ảnh/video vào khung; cập nhật cấu hình và lưu. |
| Nút phần **Intro/Outro**, checkbox, **↑**, **↓**, **Chỉnh sửa/Thiếu tệp** | Dùng chung như mục Mở đầu và kết thúc; Outro không có ↑/↓ và luôn đứng cuối. Lưu ý bảng nguồn ẩn nút chụp/lưu ảnh vì chỉ dành cho Ảnh bìa. |

### Chuyển cảnh — Inspector điểm nối và dùng chung cho Trailer/Recap

| Nút | Tác dụng và điều kiện |
| --- | --- |
| Hộp chọn **Chuyển cảnh** | Gồm Cắt thẳng (mặc định), Mờ dần, Chuyển qua đen, Chuyển qua trắng, Hòa tan. Ở điểm nối Mở đầu/Kết thúc, đổi hiệu ứng sẽ lưu ngay vào dự án; ở Trailer/Recap lưu vào bản nháp/cấu hình tương ứng. |
| **Thời lượng** | Chỉnh thời lượng chuyển cảnh (0,05–2,5 giây); bị khóa khi chọn Cắt thẳng. |
| **Hòa âm giữa hai đoạn** (checkbox) | Bật/tắt hòa âm giữa hai đoạn; bị khóa khi Cắt thẳng. Bị ẩn trong Recap Studio. |
| **Xem chuyển cảnh** | Dựng xem thử quanh điểm nối đang chọn (Mở đầu/Kết thúc: tiêu đề “Xem chuyển cảnh”; Trailer/Recap: xem điểm nối cảnh tương ứng); có **Hủy** khi đang dựng. Ở Recap Studio chỉ bật khi có thể dựng và có trình phát. |
| **Áp dụng tất cả** | Mở đầu/Kết thúc: áp dụng thông số chuyển cảnh cho mọi điểm nối và báo “Đã áp dụng cho tất cả điểm nối.”; Trailer: áp dụng cho mọi điểm nối giữa các cảnh; Recap Studio: áp dụng cho mọi chuyển cảnh giữa các cảnh (trừ cảnh cuối), lưu bản nháp. |
| **Hoàn tác chuyển cảnh** | Chỉ có ở Recap Studio; hoàn tác lần đổi chuyển cảnh gần nhất trên bản nháp hiện tại; chỉ bật khi không bận, có lịch sử và đúng bản nháp. |
| Nút nối **◇** / **◆** trên thanh phần ghép | Mở Inspector chuyển cảnh tại điểm nối giữa hai phần liền kề; **◆** khi phần trước đã có hiệu ứng khác Cắt thẳng. |

### Tab Đánh giá kết quả (sidebar trái)

| Nút | Tác dụng và điều kiện |
| --- | --- |
| **Đánh giá video** / **Đánh giá lại** | Chạy đánh giá tham khảo phụ đề, giọng đọc, layer, tài nguyên; nhãn đổi thành “Đánh giá lại” khi đã có báo cáo. Chỉ bật khi có dự án và không đang đánh giá. Không chặn xuất video. |
| **Hủy** (đánh giá) | Chỉ hiện khi đang đánh giá; yêu cầu hủy, giữ lại kết quả trước đó và báo “Đã hủy đánh giá. Kết quả trước đó được giữ lại.” |
| **Xem chi tiết** | Mở hộp thoại “Đánh giá kết quả” không chặn cửa sổ chính; chỉ bật khi đã có báo cáo đánh giá. |
| **Kiểm tra nội dung bằng AI** | Mở hộp thoại kiểm tra nội dung bằng AI; chỉ bật khi có dự án và không đang đánh giá. |

### Hộp thoại Đánh giá kết quả

| Nút | Tác dụng và điều kiện |
| --- | --- |
| Hộp chọn lọc nhóm: **Tất cả**, **Phụ đề**, **Giọng đọc**, **Layer**, **Tài nguyên** | Lọc bảng theo nhóm vấn đề; đổi bộ lọc sẽ chọn lại dòng đầu và cập nhật chi tiết/nút. |
| Hộp chọn lọc mức: **Cần xem lại trước** (mặc định), **Cần xem lại**, **Gợi ý** | Lọc bảng theo mức độ; kết hợp với bộ lọc nhóm. |
| **Đánh giá lại** | Chạy lại đánh giá với ảnh chụp dữ liệu đầy đủ; bị khóa khi đang đánh giá; hiện tiến trình/trạng thái trong hộp thoại. |
| **Hủy** | Chỉ hiện khi đang đánh giá; yêu cầu hủy job đánh giá. |
| **?** (nút biểu tượng dấu hỏi) | Mở hướng dẫn CapCap cho hộp thoại Đánh giá kết quả; tooltip “Hướng dẫn (F1) · Shift+F1 để soi từng nút”. |
| Bảng kết quả — bấm chọn dòng / giữ Ctrl hoặc Shift | Chọn một hoặc nhiều mục để xem chi tiết và cập nhật nút; tooltip “Giữ Ctrl hoặc Shift để chọn nhiều câu phụ đề.” |
| Bảng kết quả — nhấp đúp dòng | Nhảy tới vị trí của mục đang chọn (tương đương **Đến vị trí**). |
| **Đến vị trí** | Tua video và chọn layer/phụ đề/bản chép lời/đoạn lời thoại bị sót tương ứng; chỉ bật khi mục đang chọn có vị trí đích. Nếu mục đã đổi, báo “Mục này đã thay đổi. Hãy đánh giá lại để mở đúng vị trí.” |
| **Rút gọn bằng AI** (hiển thị số mục có thể rút gọn) | Mở hộp thoại rút gọn phụ đề cho các mục đang chọn có thể rút gọn; chỉ bật khi có ít nhất một mục chọn phù hợp (phụ đề chính/phụ có lỗi chữ dài, tràn chữ, tốc độ đọc nhanh hoặc giọng vượt thời lượng). Nếu quy trình đang bận hoặc không có câu hợp lệ sẽ báo trên tab đánh giá thay vì mở. |
| **Kiểm tra nội dung bằng AI** | Mở hộp thoại kiểm tra nội dung AI; bật khi có dự án và không đang đánh giá. |

### Hộp thoại Rút gọn phụ đề bằng AI

| Nút | Tác dụng và điều kiện |
| --- | --- |
| Ô chọn **Áp dụng** (cột đầu bảng) | Tích/bỏ tích từng câu để đưa vào áp dụng; chỉ tích được khi câu đã có đề xuất khác nội dung hiện tại và không bận. Mặc định tích các câu có thay đổi sau khi tạo đề xuất. |
| **Tạo đề xuất** / **Thử lại phần còn thiếu** (hiển thị số câu còn lại) | Gửi các câu chưa có đề xuất đến AI để rút gọn; nhãn đổi thành “Thử lại phần còn thiếu” kèm số câu khi đã có một phần đề xuất và còn câu chưa xử lý. Bật khi không bận; nếu chưa chọn nhà cung cấp AI phù hợp, quy trình bận hoặc dữ liệu đã đổi sẽ báo trạng thái và không chạy. |
| **Hủy** | Chỉ hiện và bật khi đang tạo đề xuất; yêu cầu hủy, báo “Đang hủy rút gọn… Phản hồi đang chờ sẽ được bỏ qua.” và tự khóa nút; khi xong ẩn lại. |
| **Áp dụng các đề xuất đã chọn** | Áp dụng các câu đã tích vào phụ đề chính/phụ (giữ nguyên thời gian/người nói; phụ đề chính đánh dấu giọng cần tạo lại), đẩy bước hoàn tác, làm mới và tự đánh giá lại, rồi đóng hộp thoại. Chỉ bật khi có câu được tích và không bận; kiểm tra dữ liệu/quy trình trước khi áp dụng. |
| **Đóng** | Đóng hộp thoại; nếu đang có job thì thao tác đóng/hủy sẽ yêu cầu hủy job. |
| **?** (nút biểu tượng dấu hỏi) | Mở hướng dẫn CapCap cho hộp thoại Rút gọn phụ đề bằng AI; tooltip chuẩn của nút trợ giúp. |

### Hộp thoại Kiểm tra nội dung bằng AI

| Nút | Tác dụng và điều kiện |
| --- | --- |
| **Kiểm tra bản dịch & xưng hô** (checkbox) | Mặc định bật; bật khi không bận. Bật để AI kiểm tra bản dịch/xưng hô; phải chọn ít nhất một trong hai mục kiểm tra, nếu không sẽ báo “Hãy chọn ít nhất một mục kiểm tra ở trên.” |
| **Phát hiện nghi sai transcript** (checkbox) | Mặc định bật; bật khi không bận. Bật để AI phát hiện nghi sai trong bản chép lời gốc. |
| Hộp chọn lọc loại vấn đề (**Tất cả** và từng loại vấn đề) | Lọc bảng theo loại vấn đề; bị khóa khi bận; đổi bộ lọc sẽ chọn lại dòng đầu nếu có. |
| **Chọn tất cả** | Tích mọi phát hiện có thể áp dụng (đề xuất khác nội dung hiện tại); bị khóa khi bận. |
| **Bỏ chọn tất cả** | Bỏ tích mọi phát hiện; bị khóa khi bận. |
| **Tự phân tích ngữ cảnh & xưng hô trước khi kiểm tra** (checkbox) | Chỉ hiện khi chưa có ngữ cảnh hội thoại đã lưu; khi đó mặc định bật. Ẩn và bỏ tích khi đã có ngữ cảnh lưu. Bị khóa khi bận; nếu bật khi chạy kiểm tra, AI phân tích ngữ cảnh/xưng hô trước rồi lưu ngữ cảnh. |
| **Chạy kiểm tra AI** / **Thử lại phần còn thiếu** (hiển thị số câu còn lại) | Chạy kiểm tra các câu chưa xử lý; nhãn đổi thành “Thử lại phần còn thiếu” kèm số câu khi đã xử lý một phần và còn câu. Bật khi không bận; kiểm tra quy trình bận, nhà cung cấp AI, lựa chọn kiểm tra và dữ liệu không đổi trước khi chạy. |
| **Hủy** | Chỉ hiện và bật khi đang kiểm tra; yêu cầu hủy job, báo “Đang hủy kiểm tra AI… Phản hồi đang chờ sẽ bị bỏ qua.” và tự khóa nút; khi xong ẩn lại. |
| Ô chọn **Áp dụng** (cột đầu bảng) | Tích/bỏ tích từng phát hiện để áp dụng; chỉ tích được khi đề xuất khác nội dung hiện tại và không bận. Mặc định tích sẵn các phát hiện mức Cao có thể áp dụng. |
| **Đến vị trí** | Nhảy tới câu phụ đề chính tương ứng của phát hiện đang chọn; chỉ bật khi có phát hiện đang chọn. Nhấp đúp một dòng trong bảng cũng thực hiện thao tác này. |
| **Áp dụng đề xuất đã chọn** | Áp dụng nội dung đề xuất (kể cả nội dung đã sửa trong ô “Đề xuất sửa (có thể chỉnh tay)”) cho phụ đề chính, đánh dấu giọng cần tạo lại, đẩy bước hoàn tác, xóa bộ nhớ đệm kiểm tra, làm mới và tự đánh giá lại rồi đóng hộp thoại. Chỉ bật khi có mục được tích và không bận; kiểm tra dữ liệu/quy trình trước khi áp dụng. |
| **Đóng** | Đóng hộp thoại; nếu đang có job thì thao tác đóng sẽ yêu cầu hủy job. |

### Hộp thoại xác nhận, nhập liệu và tiến trình dùng chung

| Nút | Tác dụng và điều kiện |
| --- | --- |
| Nút chuẩn **Có** / **Không** trong hộp xác nhận | Dùng cho xác nhận gửi AI (tóm tắt, hook, kịch bản recap, AI gợi ý cảnh trailer), xác nhận tiếp tục khi lệch thời lượng ở Recap Studio, và xác nhận ghi đè/xóa preset. Ở các hộp gửi AI và lệch thời lượng, mã đặt nút mặc định là Không. |
| Nút chuẩn của hộp nhập **Lưu preset** (“Tên preset:”) | Xác nhận hoặc hủy lưu preset; hủy hoặc để trống tên thì không lưu. |
| Nút chuẩn của hộp chọn/lưu tệp (“Chọn tệp”, “Lưu ảnh JPG / PNG”) | Chọn tệp nguồn hoặc chọn nơi lưu ảnh; nhãn nút phụ thuộc hộp thoại hệ thống. |
| **Hủy** trong hộp tiến trình dùng chung | Hủy job AI đang chạy (tóm tắt, hook, kịch bản recap) hoặc job dựng/xem trước recap. |
| **?** (nút biểu tượng dấu hỏi) | Nút dùng chung ở Recap Studio, Hộp thoại Đánh giá kết quả, Hộp thoại Rút gọn phụ đề bằng AI; mở hướng dẫn CapCap cho hộp thoại tương ứng. |

### Phần chưa xác minh

- Nhãn thực tế của các nút chuẩn hệ thống (Có/Không, OK/Cancel, hộp nhập liệu, hộp chọn tệp) phụ thuộc bản dịch/hệ điều hành và không do CapCap đặt nhãn tiếng Việt tường minh; bảng ghi theo giao diện và bản dịch hiện có.
- Một số chuỗi tiếng Anh chưa có bản dịch (ví dụ thông báo “AI check canceled…”, “Pause playback…”, “Select subtitles…” trong luồng kiểm tra AI). Bảng ưu tiên nhãn tiếng Việt có sẵn; không suy diễn thêm nhãn ngoài giao diện.
- Chưa chạy giao diện desktop tương tác; điều kiện bật/ẩn được suy ra từ giao diện và luồng xử lý. Trạng thái focus bàn phím, phím tắt toàn cục và hành vi kéo thả thực tế trên desktop chưa được kiểm chứng trong phiên này.
- Chưa kiểm tra hành vi của tiến trình nền/AI thật; các luồng AI chỉ được đối chiếu từ giao diện và luồng xử lý, không gửi yêu cầu AI trả phí.

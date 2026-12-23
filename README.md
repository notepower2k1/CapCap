# <img src="assets/capcap.png" style="width: 5%; height: auto;"> CapCap

[English](README_en.md) | [Tiếng Việt](README.md)

| 🖥️ Giao diện Video Ngang (16:9) | 📱 Giao diện Video Dọc (9:16) |
| :---: | :---: |
| ![Giao diện CapCap 16:9](assets/preview_1.png) | ![Giao diện CapCap 9:16](assets/preview_2.png) |

<p align="center">
  <a href="https://github.com/notepower2k1/CapCap/releases"><img src="https://img.shields.io/github/v/release/notepower2k1/CapCap?style=flat-square&color=blue" alt="Latest Release"></a>
  <a href="https://github.com/notepower2k1/CapCap/releases"><img src="https://img.shields.io/github/downloads/notepower2k1/CapCap/total?style=flat-square&logo=github&color=2ea44f" alt="Downloads"></a>
  <a href="https://github.com/notepower2k1/CapCap/stargazers"><img src="https://img.shields.io/github/stars/notepower2k1/CapCap?style=flat-square&color=gold" alt="Stars"></a>
  <a href="https://github.com/notepower2k1/CapCap/issues"><img src="https://img.shields.io/github/issues/notepower2k1/CapCap?style=flat-square&color=orange" alt="Open Issues"></a>
  <a href="https://github.com/notepower2k1/CapCap/issues?q=is%3Aissue+is%3Aclosed"><img src="https://img.shields.io/github/issues-closed/notepower2k1/CapCap?style=flat-square&color=purple" alt="Closed Issues"></a>
  <a href="https://github.com/notepower2k1/CapCap/blob/main/LICENSE"><img src="https://img.shields.io/github/license/notepower2k1/CapCap?style=flat-square" alt="License"></a>
</p>

![Demo CapCap](assets/demo_gif.gif)

### [🎬 Video hướng dẫn sử dụng](https://www.tiktok.com/@nguyenthach617)

**CapCap** là ứng dụng biên tập và bản địa hóa video tất-cả-trong-một dành cho Windows. Giúp tự động hóa toàn bộ quy trình: nhận diện giọng nói, dịch thuật AI, lồng tiếng tự nhiên, chỉnh sửa lớp phủ và xuất video hoàn chỉnh.

---

## ✨ Điểm nổi bật

* 🔄 **Quy trình 5 bước trực quan:** Chuẩn bị → Chép lời (OCR + STT lai, tự nhận diện nhiều vùng phụ đề) → Dịch AI → Lồng tiếng (TTS) → Xuất video.
* 🧠 **Dịch thuật AI & [Bộ nhớ series](docs/series-memory.md):** Dịch trực tiếp qua trình duyệt (tiện ích Gemini / ChatGPT), API (Google AI Studio, OpenAI, DeepSeek), Ollama (offline) và Google/Bing; kiểm soát xưng hô, dùng lại hồ sơ nhân vật và thuật ngữ giữa các tập.
* 🎙️ **Lồng tiếng đa giọng & tách nhạc nền:** ElevenLabs, Piper (offline), Edge TTS, CapCut TTS, VieNeu TTS (nhân bản giọng) và OmniVoice; tách giọng gốc bằng `UVR-MDX-NET-Inst_HQ_3.onnx` (ONNX Runtime CUDA/CPU), giữ trọn nhạc nền (BGM). Hỗ trợ **cân bằng âm lượng TTS**, **chuẩn hóa LUFS đầu ra**, **Audio Ducking**, **tốc độ nền (`base_speed`) & đồng bộ tốc độ giữa các giọng clone** trong **Nhân vật & ngữ cảnh**.
* 🎬 **Timeline đa tầng & Inspector chia tab:** Chỉnh sửa **V1/A1 không phá hủy** (split, merge đoạn liền kề, **Ripple Move** bật/tắt theo track, **lịch sử chỉnh sửa** Undo/Redo) và tab `Danh sách` ảo hóa, `Chỉnh sửa`, `Công cụ`. Khóa câu phụ đề chống ghi đè, phím tắt duyệt nhanh, sao chép/dán & áp dụng style hàng loạt. Inspector chia tab gọn (**Video**: Bố cục / Cắt & xoay / Màu sắc; **Blur**: Hiệu ứng / Vùng & thời gian; **Text**: Chữ & kiểu dáng / Chuyển động & thời gian).
* ✂️ **Crop, Zoom/Pan, Xoay & Blur 3 chế độ:** Cắt khung trực tiếp trên preview, zoom `1.0x–3.0x`, dịch ngang/dọc, xoay 90°/lật dọc và xoay nghiêng tự do `-45°..+45°` (tự zoom lấp góc đen) đồng bộ Preview ↔ Export. Làm mờ 3 chế độ (**Gaussian làm mềm viền**, **Mosaic**, **Hòa nền / Delogo**) cùng độ mạnh & độ mờ đồng nhất khi xuất.
* **[Bố cục video](docs/video-layout.md):** Hook + phụ đề, tiêu đề + part, khung điện ảnh; nền màu/ảnh/nền mờ, bo góc và đổ bóng, lưu theo project.
* 🛠️ **Tab Trợ giúp & chẩn đoán:** Xem nhanh phím tắt, từ điển chuẩn hóa phát âm, **System Doctor** kiểm tra môi trường (FFmpeg/libmpv/GPU/RapidOCR/extension), phân tích dung lượng dự án & **dọn cache** theo dung lượng/thời gian.
* 🗂️ **Quality / Performance:** Chọn editor đầy đủ hoặc giao diện frame tĩnh cho video dài. Performance có hàng đợi chạy tuần tự, lưu cấu hình từng video và cho phép xuất video riêng khi cần hoặc tự xuất sau xử lý.
* 📱 **Giao diện tự thích ứng (16:9 & 9:16):** Tự động nhận diện và tối ưu bố cục chuyên biệt cho video ngang (YouTube, Phim) hoặc video dọc (TikTok, Shorts, Reels).
* 🧭 **Khởi động & hướng dẫn lần đầu:** Màn hình chào có hiệu ứng, tour Coachmark tương tác trên project mẫu đi kèm và trình quản lý tài nguyên hiển thị rõ trạng thái Đã cài / Chưa tải.
* ⚡ **Xuất video siêu tốc:** Tự chọn bộ mã hóa phù hợp NVIDIA NVENC, Intel Quick Sync, AMD AMF hoặc CPU; hỗ trợ xuất riêng file âm thanh (Voice, BGM, Mix) hoặc xuất sang dự án **CapCut Draft** để dựng tiếp.

---

## 📚 Tài liệu chi tiết

* 📖 [Hướng dẫn sử dụng](docs/how-to-use.md)
* 🗂️ [Quality, Performance và hàng đợi video](docs/performance-mode.md)
* 💻 [Yêu cầu hệ thống và tài nguyên](docs/requirements.md)
* ⚙️ [Công nghệ sử dụng](docs/technical-stack.md)
* 📁 [Cấu trúc dự án](docs/project-structure.md)
* 📋 [Ghi chú phát hành (Release Notes)](release.md)
* 🎙️ [Chọn CapCut Web / PC cho STT và TTS](docs/capcut-web-pc.md)
* 💬 [Chế độ phụ đề video và song ngữ](docs/subtitle-presentation.md)
* 🧠 [Bộ nhớ series và gợi ý nhân vật](docs/series-memory.md)
* 🔄 [Tiếp tục dịch](docs/translation-recovery.md) và [khôi phục tạo giọng](docs/tts-recovery.md)

---

### 💡 Khắc phục sự cố trình phát xem trước video (MPV)

Chế độ **Quality** sử dụng **libmpv** để xem trước video mượt mà và chuẩn xác từng khung hình. **Performance** dùng frame tĩnh, không khởi tạo trình phát MPV:
* **Yêu cầu Visual C++:** `libmpv-2.dll` yêu cầu **Microsoft Visual C++ 2015–2022 Redistributable (x64)** (phiên bản >= 14.20).
* **Nếu MPV không khởi động được:** Chạy file cài đặt có sẵn tại `installer\vc_redist.x64.exe` hoặc tải trực tiếp từ [Microsoft Visual C++ Redistributable (x64)](https://aka.ms/vs/17/release/vc_redist.x64.exe).

---

## ❤️ Ủng hộ dự án

Nếu CapCap hữu ích với công việc của bạn, hãy ủng hộ để giúp dự án tiếp tục được hoàn thiện:


<img src="assets/qr.png" style="width: 20%; height: auto;">

---

## 💬 Hỗ trợ & Phản hồi

Nếu bạn gặp lỗi hoặc có ý tưởng cải tiến tính năng mới:
- 🐛 **Báo lỗi:** Mở một [Issue mới](https://github.com/notepower2k1/CapCap/issues/new) và kèm theo ảnh chụp màn hình/log lỗi.
- 💡 **Đóng góp ý tưởng:** Thảo luận tại mục [Discussions](https://github.com/notepower2k1/CapCap/discussions) (nếu đã bật) hoặc tạo feature request.
- ⭐ **Ủng hộ dự án:** Đừng quên để lại **1 Star** nếu công cụ này hữu ích với bạn!


## 📈 Star History

[![Star History Chart](https://api.star-history.com/svg?repos=notepower2k1/CapCap&type=Date)](https://star-history.com/#notepower2k1/CapCap&Date)


## 📄 Giấy phép

CapCap được phát hành theo **Apache License 2.0**. Xem chi tiết tại [LICENSE](LICENSE).

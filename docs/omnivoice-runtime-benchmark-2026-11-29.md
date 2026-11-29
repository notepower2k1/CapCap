# Benchmark OmniVoice: audio.cpp v0.9.3 và v0.9.6

Ngày đo: 29/11/2026. Máy: Intel Core i5-12400F, NVIDIA RTX 2060 6 GB, Windows.

## Phương pháp

- Cùng model `omnivoice-q8_0.gguf`, cùng giọng mẫu `omnivoice:vieneu:trung_caha` và ba câu tiếng Việt ngắn/vừa/dài trong script benchmark.
- Cả CUDA và Vulkan dùng 32 steps, guidance 2, seed 1234, speed 1.0. CUDA dùng bộ DLL CUDA 12 hiện có trong project.
- Kiểm tra version thật của executable: v0.9.3 (`41c1f8ff`) và v0.9.6 (`04a37f2e`). Không đổi runtime đang cài để chạy bản cũ: bản cũ chạy từ thư mục sao lưu riêng.
- Mỗi phiên tải model rồi làm nóng cả ba độ dài câu trước khi đo, tránh tính lần biên dịch shader/graph đầu tiên vào lượt đo Vulkan.
- Mỗi câu chạy ba lần: 9 yêu cầu/phiên bản/backend. Thứ tự được xáo trộn bằng seed cố định.
- Đo qua adapter TTS thật của CapCap, gồm chuẩn bị reference, gọi server, nhận WAV và chuẩn hóa WAV. Không dùng cache TTS; server/model được giữ giữa các câu. Thời gian khởi động và lượt suy luận đầu được ghi riêng.
- CPU đã dừng theo yêu cầu người dùng; không dùng dữ liệu CPU trong kết luận.

## Kết quả sau khi làm nóng

| Backend | v0.9.3: tổng 9 lượt | v0.9.6: tổng 9 lượt | Giảm thời gian | RTF cũ → mới |
|---|---:|---:|---:|---:|
| CUDA 12, 32 steps | 22,27 s | 16,42 s | 26,3% | 0,491 → 0,363 |
| Vulkan, 32 steps | 22,05 s | 18,42 s | 16,5% | 0,486 → 0,406 |

RTF là thời gian xử lý chia thời lượng âm thanh tạo ra; thấp hơn là tốt hơn. Giảm thời gian được tính bằng `1 - thời gian mới / thời gian cũ`.

Median của ba lượt cho từng câu:

| Backend | Câu | v0.9.3 | v0.9.6 |
|---|---|---:|---:|
| CUDA | Ngắn | 1,613 s | 1,104 s |
| CUDA | Vừa | 2,235 s | 1,662 s |
| CUDA | Dài | 3,528 s | 2,706 s |
| Vulkan | Ngắn | 1,510 s | 1,368 s |
| Vulkan | Vừa | 2,410 s | 1,719 s |
| Vulkan | Dài | 3,415 s | 3,036 s |

Tổng WAV tạo ra gần bằng nhau: CUDA 45,33 → 45,30 giây; Vulkan 45,36 → 45,42 giây. Kết quả nhanh hơn không đến từ việc tổng audio bị rút ngắn đáng kể.

Lượt suy luận đầu, có tải model: CUDA 3,43 → 2,85 giây; Vulkan 4,44 → 3,51 giây. Đây là một lượt mỗi phiên bản, không dùng để tính phần trăm cải thiện chính.

## Giới hạn và chạy lại

Đây là benchmark trên một máy và một giọng mẫu, chưa đánh giá phát âm/độ giống giọng bằng nghe hoặc ASR. Chưa dùng native batching hay bật tùy chọn FlashAttention riêng. Không suy rộng thành mức tăng cố định cho mọi máy, ngôn ngữ hoặc độ dài câu.

Script: [benchmark_omnivoice_runtime.py](../scripts/benchmark_omnivoice_runtime.py). Sau khi chuẩn bị thư mục runtime cũ có các thư mục con `cuda` và `vulkan`, chạy:

```powershell
.\.venv\Scripts\python.exe -u scripts/benchmark_omnivoice_runtime.py --old-runtime D:\bench\audio_cpp_v0.9.3 --output temp\omnivoice_benchmark --backends cuda vulkan
```

Kết quả và WAV của lượt đo này ở `temp/omnivoice_benchmark_gpu_warmed/`. Bản sao runtime cũ đã được xóa sau khi đo theo yêu cầu; runtime đang cài vẫn là v0.9.6. Muốn chạy lại so sánh cần chuẩn bị lại bản cũ từ release gốc.

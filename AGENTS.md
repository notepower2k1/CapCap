# Quy trình làm việc với CapCap

- Codex chỉ điều phối, giao việc và rà soát kết quả; không trực tiếp sửa mã, chạy kiểm thử hay cập nhật tài liệu trong các phiên theo quy trình này và không giao việc cho Codex subagent.
- OpenCode trực tiếp thực hiện toàn bộ phần triển khai, sửa lỗi, chạy kiểm thử và cập nhật tài liệu. Giữ nguyên các thay đổi đang có trong working tree khi người dùng đã cho phép.
- Ngoại lệ phối hợp: `ui/help/catalog.py` do một session riêng phụ trách rà soát; không sửa file này trong các session triển khai khác.
- Giao rõ mục tiêu, phạm vi file và cách kiểm tra cho từng session OpenCode. Dùng lại session đúng nhiệm vụ nếu có; tách session cho các việc độc lập. Không dùng subagent lồng nhau.
- Chỉ commit hoặc build khi người dùng yêu cầu. Không tự thay đổi version.
- Khi làm ảnh bìa, trailer, intro, outro hoặc chuyển cảnh, đọc `docs/video-sequence-plan.md` trước khi bắt đầu. Chỉ đánh dấu `[x]` và ghi nhật ký sau khi đã kiểm thử đạt tiêu chí nghiệm thu; ghi rõ phần còn thiếu hoặc giới hạn chưa kiểm tra được.
- Không gửi yêu cầu AI trả phí trực tiếp khi kiểm thử; dùng dữ liệu giả lập hoặc mock.

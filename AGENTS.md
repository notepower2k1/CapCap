# Quy trình làm việc với CapCap

- Orchestrator chỉ điều phối, giao việc, rà soát diff và kiểm chứng kết quả; ủy quyền toàn bộ phần triển khai mã, sửa lỗi, viết/chạy kiểm thử và cập nhật tài liệu cho subagent **Helium** (`Gemini Helium`).
- Subagent Helium trực tiếp thực hiện phần triển khai, sửa lỗi, chạy kiểm thử và cập nhật tài liệu trong phạm vi file được giao. Giữ nguyên các thay đổi đang có trong working tree khi người dùng đã cho phép.
- Ngoại lệ phối hợp: `ui/help/catalog.py` do một session riêng phụ trách rà soát; không sửa file này trong các session triển khai khác.
- Giao rõ mục tiêu, phạm vi file và cách kiểm tra cho từng subagent. Không dùng subagent lồng nhau.
- Chỉ commit hoặc build khi người dùng yêu cầu. Không tự thay đổi version.
- Khi làm ảnh bìa, trailer, intro, outro hoặc chuyển cảnh, đọc `docs/video-sequence-plan.md` trước khi bắt đầu. Chỉ đánh dấu `[x]` và ghi nhật ký sau khi đã kiểm thử đạt tiêu chí nghiệm thu; ghi rõ phần còn thiếu hoặc giới hạn chưa kiểm tra được.
- Không gửi yêu cầu AI trả phí trực tiếp khi kiểm thử; dùng dữ liệu giả lập hoặc mock.

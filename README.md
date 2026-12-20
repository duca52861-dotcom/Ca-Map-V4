# Cá Mập V4

Phòng dựng quảng cáo dọc trên Mac Apple Silicon. Người dùng chọn clip và duyệt lời. Bốn vai phối hợp qua hàng đợi SQLite để đề xuất cách dựng, ghép cảnh, kiểm tra bản xuất và ghi lại kết quả.

**Bản phát triển 0.4.0, tạm dừng ngày 20/12/2026.** Chưa nghiệm thu chất lượng dựng tự động. Ứng dụng không đăng quảng cáo hay chi tiêu ngân sách.

[Hướng dẫn cài](CAI-DAT.md) · [Cách dùng](SU-DUNG.md) · [Nguồn clip thử](docs/NGUON-CLIP.md) · [Giấy phép](LICENSE)

## Thử mã mà chưa tải model

Trên Mac đã cài [Homebrew](https://brew.sh/), chạy từ thư mục chứa README.

```sh
brew install python@3.12 ffmpeg
python3.12 -m venv .venv
.venv/bin/python -m pip install -r setup/env/base.txt
.venv/bin/python -Bs -m tools.test_public
```

Bộ thử có 104 bài. Lệnh tạo hai clip màu, dữ liệu âm thanh và các bản ghi mẫu trong thư mục tạm, sau đó tự dọn dẹp. Các bài kiểm tra bao gồm thời lượng, quan hệ giữa nguồn và cảnh, khả năng tạm dừng, phục hồi hàng đợi và điều kiện xuất. Kết quả không đo chất lượng sáng tạo của model.

## Mở phòng dựng

Sau khi [chuẩn bị môi trường, model và Hebrus](CAI-DAT.md), chạy trong cùng cửa sổ Terminal.

```sh
./ca-map doctor
./ca-map studio --open
```

Chọn **Tạo dự án**, trỏ tới thư mục có các clip anh chị được phép dùng, nhập mục tiêu và lời muốn giữ. Mở [phòng dựng cục bộ](http://127.0.0.1:8846) khi máy chủ đang hoạt động. Dùng Control-C để đóng. Dữ liệu ở `var/` cạnh mã nguồn. Hãy sao lưu thư mục này trước khi dọn máy.

| Vai | Công việc | Công cụ chính |
|---|---|---|
| Director | Đề xuất hướng dựng và chọn nháp đủ điều kiện | Qwen 3.6 35B qua Hebrus |
| Editor | Lập chỉ mục cảnh, canh lời và dựng | SigLIP 2, Qwen 4B, VieNeu, FFmpeg |
| Critic | Kiểm tra hình, chữ, tiếng trên tệp xuất | Apple Vision, Whisper, MLX |
| Researcher | Đặt giả thuyết để thử với nhóm đối chứng | Qwen 4B và số liệu từ hàng đợi |

## Dữ liệu mẫu và giới hạn

- [Đề bài cà phê](examples/ca-phe-local.json) đọc clip của bạn trong `examples/media/`. Các đề bài lịch sử khác có thể trỏ đến kho clip riêng của máy phát triển.
- Thư mục công khai có mã, kiểm thử, mô tả cảnh, [thống kê 20 đề](docs/de-tu-chu.json) và hướng dẫn dựng môi trường. Video khách hàng, cơ sở dữ liệu, bản nháp, mã xác thực và model nền được giữ ngoài kho.
- Các lệnh đối chứng cũ như `shadow`, `bench` và `replay` phụ thuộc bộ nguồn riêng. Để kiểm tra trên máy mới, dùng `tools.test_public`. Để dựng một sản phẩm mới, cung cấp clip của bạn.
- Đây là công cụ thử nghiệm. Kiểm tra bằng mắt và tai trước khi sử dụng bản xuất.

Mã gốc theo [MIT](LICENSE). Xem [ghi chú bên thứ ba](NOTICE.md). Dự án cùng bộ công cụ là [Cá Đuối v1](https://github.com/duca52861-dotcom/Ca-Duoi-v1).

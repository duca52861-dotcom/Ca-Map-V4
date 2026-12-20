# Cài trên Mac Apple Silicon

Hai dự án dùng chung bộ chạy Python và các model trên SSD. Làm phần cài môi trường một lần. Nếu chỉ muốn đọc mã, xem báo cáo hoặc chạy kiểm thử, dừng ở hướng dẫn nhanh trong README.

## 1. Chuẩn bị

Máy phát triển dùng Apple Silicon, 16 GiB bộ nhớ hợp nhất, macOS 26.5.1, Python 3.12.14 và Homebrew ở `/opt/homebrew`. Các gói MLX ghim phiên bản có thể cần macOS mới. Máy Intel, Windows và Linux chưa được thử. Các tính năng Vision, Metal, AppKit và kiểm soát tài nguyên phụ thuộc macOS.

Cài Command Line Tools bằng `xcode-select --install` nếu máy chưa có. Với [Homebrew](https://brew.sh/) đã cài, chạy trong thư mục gốc của kho vừa tải.

```sh
brew install python@3.12 ffmpeg ffmpeg-full whisper.cpp node
python3.12 setup/models.py list
```

## 2. Chuẩn bị môi trường Python

```sh
python3.12 setup/install.py full
python3.12 setup/install.py check
```

Lệnh đầu tải các gói Python và biên dịch công cụ Vision. Lệnh sau thử nhập các thư viện và kiểm tra công cụ hệ thống. Bốn môi trường tách biệt dùng cho ứng dụng, bộ tách từ, đọc tiếng Việt và MLX. Hai danh sách `voice.txt` và `vlm.txt` dùng `--no-deps` để khớp nhóm thư viện cục bộ đã thử. Một số chức năng tùy chọn của SDK, như máy chủ web của model và huấn luyện ngoài dự án, cần gói bổ sung. `pip check` có thể báo thiếu các gói tùy chọn này.

Thư mục mặc định là `~/Library/Application Support/SubVox/Runtime`. Nếu đã có môi trường từ trước, hãy chạy `check` trước. Trình cài từ chối sửa thư mục có dữ liệu do công cụ khác tạo. Muốn tách riêng bản thử dòng lệnh, dùng cùng đường dẫn tuyệt đối cho cả hai tập lệnh.

```sh
export CAMAP_RUNTIME="$HOME/Library/Application Support/CaStudio-Dev/Runtime"
export SHORTS_RUNTIME="$CAMAP_RUNTIME"
python3.12 setup/install.py full --runtime "$CAMAP_RUNTIME"
python3.12 setup/models.py fetch vlm4 siglip voice whisper --runtime "$CAMAP_RUNTIME"
```

Ứng dụng Mac của Cá Đuối dùng đường dẫn mặc định của SubVox. Hai biến trên áp dụng cho dòng lệnh. Nếu đã dùng thư mục riêng, thêm `--runtime "$CAMAP_RUNTIME"` vào các lệnh model bên dưới.

## 3. Tải đúng model cần dùng

```sh
python3.12 setup/models.py fetch vlm4 siglip voice whisper
python3.12 setup/models.py check vlm4 siglip voice whisper
```

Bốn nhóm này chiếm khoảng 4,23 GB. Lệnh `fetch` tải từ Hugging Face qua HTTPS, cho phép tiếp tục tệp dở và đối chiếu SHA-256 trước khi ghi nhận. Lệnh `check` chỉ đọc tệp. [Danh sách phiên bản](setup/sources.json) ghi nguồn, mã phiên bản, đường dẫn, kích thước và SHA-256 từng tệp. Nếu một tệp chính đã tồn tại nhưng khác phiên bản, lệnh sẽ dừng để giữ tệp đó. Tệp tải dở có đuôi `.part`.

| Nhóm | Công dụng | Dung lượng gần đúng |
|---|---|---:|
| `vlm4` | Qwen 3.5 4B cho hình ảnh và văn bản | 3,06 GB |
| `siglip` | So khớp lời với hình | 412 MB |
| `voice` | VieNeu v3 Turbo và MOSS cho giọng Việt | 566 MB |
| `whisper` | Nhận dạng lời nói | 190 MB |
| `director` | Qwen 3.6 35B cho Hebrus | 20,81 GB |
| `vlm2` | Tái lập thí nghiệm 2B cũ của Cá Đuối | 1,75 GB |

Bản sản xuất thử của Cá Mập cần `director`. Cá Đuối có thể dùng 4B khi thiếu 35B. Nhóm 2B chỉ phục vụ thí nghiệm cũ. Với Cá Đuối, các lệnh riêng `./support/get-qwen9`, `./support/get-checker` và `./support/get-whisper` tải thêm model 9B, kiểm tra phát biểu và Whisper Turbo nếu cần.

## 4. Cài Hebrus khi cần 35B

[Phiên bản Hebrus đã dùng](https://github.com/hebrus-labs/hebrus/tree/7600fe183325b0c56fbdd8cc31120789724293ba) có thể biên dịch bằng công cụ Apple. Chạy các lệnh sau từ kho dự án. Nếu đã có bản tương thích, chỉ cần trỏ tới tệp thực thi bằng các biến bên dưới.

```sh
export HEBRUS_DIR="$HOME/Library/Application Support/CaStudio-Dev/hebrus"
mkdir -p "$(dirname "$HEBRUS_DIR")"
git clone https://github.com/hebrus-labs/hebrus.git "$HEBRUS_DIR"
git -C "$HEBRUS_DIR" checkout --detach 7600fe183325b0c56fbdd8cc31120789724293ba
make -C "$HEBRUS_DIR" -j2
export CAMAP_HEBRUS="$HEBRUS_DIR/hebrus"
export CADUOI_HEBRUS="$CAMAP_HEBRUS"
"$CAMAP_HEBRUS" --build-info
python3.12 setup/models.py fetch director
python3.12 setup/models.py check director
```

Mở lại Terminal thì đặt lại biến môi trường. Hai dòng lệnh đọc trọng số từ `~/Library/Application Support/SubVox-Bench/HebrusModels.noindex/`. Dùng `CAMAP_35B` hoặc `CADUOI_35B` nếu muốn chỉ định tệp khác có cùng SHA-256. Giao diện Mac của Cá Đuối dùng đường dẫn Hebrus cố định dưới `~/Documents/Codex/Astra 6.3/Bench-Hebrus-20261218/hebrus/` của máy phát triển. Nếu muốn dùng 35B ở giao diện đó, đặt `HEBRUS_DIR` thành đường dẫn này trước khi clone và biên dịch.

## 5. Giới hạn cần biết

- Máy cần mạng khi tải thư viện, model hoặc tìm tư liệu. Các phép suy luận cục bộ dùng model trên SSD. Không cần gửi video lên dịch vụ để chạy thử ngoại tuyến.
- Tải đủ tệp chưa bảo đảm model sẽ được cấp đủ RAM, đặc biệt với 35B. Cá Mập còn có ngưỡng dự phòng SSD 240 GiB cho các lượt nặng. Các giới hạn gốc được giữ lại.
- Ứng dụng đang phát triển. Kiểm tra lời, khung hình, quyền dùng tư liệu, giọng và nhạc trước khi đăng. Đọc [ghi chú bản quyền](NOTICE.md).

# Sử dụng Cá Mập V4

Đọc [cách cài](CAI-DAT.md) trước. Dùng video gốc của bạn khi mở dự án mới.

## Mở phòng dựng

Nhấp đúp [Mở Cá Mập V4.command](./Mở%20Cá%20Mập%20V4.command). Nếu phòng đã mở, truy cập [127.0.0.1:8846](http://127.0.0.1:8846). Dùng Control-C trong cửa sổ khởi chạy để đóng máy chủ. Mở lại sẽ dùng tiếp dữ liệu đã lưu.

1. Chọn **Tạo dự án**, trỏ tới thư mục chỉ chứa clip gốc của một sản phẩm. Ứng dụng đọc trực tiếp các tệp ở cấp đầu tiên. Đừng trộn bản đã xuất hoặc sản phẩm khác trong cùng thư mục.
2. Ghi tên, mục tiêu, câu mở, câu minh họa và câu cuối. Đây là lời do chủ dự án xác nhận. Ứng dụng khóa nội dung và dùng riêng từ điển hình cho từng nhóm. Có thể chọn chỉ nhạc và chữ.
3. Chọn **Chạy ngay** để cho phép chạy khi đang dùng máy, hoặc **Chạy khi máy rảnh** để nhường máy khi có thao tác. Cả hai đều kiểm tra nguồn điện, tối thiểu 60 giây ổn định, RAM, swap, nhiệt và dung lượng. Một lượt qua giao diện cấp việc trong tối đa 30 phút. Phiếu dở được giữ lại. **Dừng hàng đợi** dừng lượt sản xuất đang chạy, kể cả lượt khởi chạy từ Terminal trên cùng kho dữ liệu. **Tạm dừng** thu hồi quyền chạy của dự án trên mọi tiến trình.
4. Chọn một bản A hoặc B để xem đúng video, mốc và cảnh báo. Bấm **So với cảnh gốc** để xem sáu hình từ Editor, hình gốc trùng thời gian kiểm nếu có và hình giải mã từ MP4. Có thể tải tệp JSON ghi chi tiết nguồn, lời và vị trí từng cảnh. Nếu còn nghi vấn có thể kiểm thủ công, chỉ xác nhận sau khi nghe và xem đúng bản. Không thể dùng xác nhận này để bỏ qua lỗi chặn hoặc thiếu phép kiểm.
5. Tiếp tục hàng đợi sau khi xác nhận. Chỉ Director 35B chọn bản qua kiểm định. Bản giao 1080 × 1920 được dựng từ nguồn gốc và kiểm lại. Bấm **Duyệt bản giao** chỉ ghi nhận tại máy. Không có chức năng đăng quảng cáo, thanh toán hay gửi video đi.

## Thiết kế đang chạy

| Vai | Đầu vào và công cụ | Quyền hạn |
| --- | --- | --- |
| Director | Qwen3.6-35B-A3B Affine4 G64 chạy qua Hebrus AUTO | Chọn hướng, phương án trong mỗi nhánh, rồi chọn trong số các nháp đủ điều kiện. Trả sai mẫu tối đa hai lần thử lại. Không giao quyền chốt cho 4B. |
| Editor | FFprobe, SigLIP 2 Q8, Qwen3.5-4B MLX, VieNeu, FFmpeg | Đọc dải sáu hình, đo giọng thật, dựng theo khung nguyên, tìm lại cảnh và thay đúng đoạn khi có đủ chứng cứ. |
| Critic | Giải mã MP4, OCR Apple Vision, Whisper, đối chiếu sóng âm và một phiên MLX mới | Đối chiếu lời và hình trên bản xuất. Phiếu gắn với SHA-256 và phiên bản. Có thể chặn cả hai nhánh. |
| Researcher | Thống kê theo dự án và Qwen 4B | Đề xuất giả thuyết khi hết việc sản xuất. Có phòng chấm mù, lệnh thử kỹ năng, phê duyệt và hoàn tác. Hiện chỉ thử thay trọng số ưu tiên minh chứng. |

Bảng việc SQLite, khóa máy và bộ điều phối chịu trách nhiệm nhường tài nguyên. Chỉ một nhóm tiến trình nặng được phép chạy cùng lúc. Mốc rảnh khi chạy nền là 3 phút cho dựng và 10 phút cho công việc chuyên sâu. Trần nhóm tương ứng 6 và 8 GiB. Dưới tải chữ ngắn, yêu cầu 5,5 GiB khả dụng cho 35B và 6,6 GiB cho 4B. Tăng swap 256 MiB trong một phút hoặc báo áp lực sẽ dừng việc nặng. Giữ dự phòng 240 GiB trống. Hạn chế tạo bộ đệm khi dự kiến từ 768 MiB, hoãn ghi tùy chọn từ 1 GiB mỗi dự án. Số ghi logic chưa bao gồm toàn bộ SQLite và tệp tạm cấp hệ điều hành.


## Tạo đề bài từ thư mục clip

Chuẩn bị các clip pha latte có tổng thời lượng tối thiểu 15 giây, chép vào thư mục mới bên dưới và đọc [đề mẫu](examples/ca-phe-local.json). Sửa tên, lời, mục tiêu và từ điển hành động theo đúng hình thực tế trước khi tạo đề.

```sh
mkdir -p examples/media
# Chép clip vào examples/media trước khi chạy hai lệnh sau.
./ca-map create examples/ca-phe-local.json
./ca-map list
```

Lệnh tạo đề chỉ ghi hàng đợi. Khi muốn dựng, mở Studio để kiểm tra và cấp quyền cho lượt chạy. Ghi lại mã dự án mà lệnh trả về. Thay `MA_DU_AN` trong từng lệnh quản lý dưới đây.

```sh
./ca-map show MA_DU_AN
./ca-map usage MA_DU_AN
./ca-map history MA_DU_AN
./ca-map pause MA_DU_AN
./ca-map resume MA_DU_AN
```

## Tách dữ liệu và thử nghiệm

- `CAMAP_STATE` đổi vị trí lưu trạng thái. Mặc định là `var/`. Cơ sở dữ liệu có thể giữ đường dẫn tuyệt đối tới tư liệu. Khi chuyển máy, lưu cả tư liệu lẫn trạng thái.
- `CAMAP_RUNTIME`, `CAMAP_HEBRUS` và `CAMAP_35B` chỉ định môi trường, tệp thực thi và trọng số.
- Các đề cũ gắn với tập tham chiếu lịch sử. Bản công khai đã thay các định danh nguồn nội bộ bằng tên ví dụ. Dữ liệu kiểm thử tạm chỉ dùng để kiểm tra thuật toán, không dùng để đánh giá khả năng nhận biết hình ảnh.
- `./ca-map evaluate report` cho biết tình trạng đánh giá tại máy. Một lượt chạy qua kiểm tra kỹ thuật vẫn cần người xem độc lập. Hàng đợi đặt mục tiêu an toàn tài nguyên lên trước tốc độ.

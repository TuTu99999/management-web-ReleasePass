# Theo dõi APDU và phân quyền — 02/12/2026

## Mở màn hình APDU

Bật hệ thống như bình thường:

```powershell
Set-Location -LiteralPath 'D:\JavaCard'
& '.\.venv\Scripts\python.exe' -B -E -m releasepass.dev
```

Mở **http://127.0.0.1:8766/apdu-monitor**, đăng nhập `admin` bằng mật khẩu demo hiện tại. Tài khoản demo đã được đổi theo yêu cầu sang `88888888`; PIN thẻ vẫn giữ nguyên. Mật khẩu không được ghi vào log APDU.

Giữ màn hình này mở, rồi chạy app/client ở PowerShell khác:

```powershell
Set-Location -LiteralPath 'D:\JavaCard\management-web-ReleasePass'
& '.\backend\.venv\Scripts\python.exe' -B -E '.\tools\oracle_client.py' --user approver show
```

Nhập mật khẩu và PIN khi client hỏi. Monitor sẽ hiện SELECT, đọc danh tính/khả năng thẻ, xác thực PIN, bằng chứng ECC, hồ sơ và hạn mức. Các lệnh ký/nhận hạn mức/archive tiếp theo cũng hiện nếu đi qua bridge này.

Mỗi lượt có thời gian, reader/transport thực tế, tên lệnh, CLA/INS/P1/P2/Lc/Le, short/extended APDU, TX/RX, SW và thời gian phản hồi. `9000` là thành công; `63Cx` hiển thị số lần thử PIN còn lại. Có tìm kiếm, tạm dừng hiển thị, tự cuộn, xóa khỏi màn hình và tải bản log đã che. Thao tác xóa/tạm dừng chỉ ảnh hưởng trang đang mở, không tác động thẻ.

Đây là bản quan sát tại lớp transport: chuyển nguyên APDU tới PC/SC/Oracle rồi ghi bản đã che của dữ liệu gửi/nhận, không tạo phản hồi giả. Chỉ thấy giao tiếp đi qua bridge này, không thu toàn bộ APDU từ các chương trình khác. Log Oracle console riêng vẫn dùng `releasepass.oracle_runtime start --console`; monitor không yêu cầu tắt/chạy lại Oracle.

## Bảo vệ dữ liệu

- Chỉ Admin đang hoạt động xem được buffer. Các role khác và token đã logout bị từ chối. Trang chỉ chạy ở loopback và từ chối origin khác; không mở API gửi APDU tùy ý.
- PIN xác thực, PIN cũ/mới, cá nhân hóa thẻ, hồ sơ và khối ảnh được che **trước khi thêm vào buffer**. Lệnh lạ/khung sai cũng che dữ liệu; thông báo lỗi transport không lấy chuỗi lỗi có thể chứa PIN.
- Bộ đệm tối đa 500 lượt trong RAM, không ghi vào DB/file. Khởi động lại bridge xóa bộ đệm; nút tải log chỉ xuất dữ liệu đã che.
- Trang không giữ token trong localStorage, sessionStorage, cookie hoặc URL; reload phải đăng nhập lại. Logout hủy phiên tương ứng ở backend. Monitor không thay đổi PIN, khóa, NVM hay hạn mức.

## Menu và quyền theo vai trò

Menu chia **Cá nhân**, **Quản trị**, **Nghiệp vụ theo vai trò**, **Theo dõi hệ thống**; bỏ nhóm không có mục và không lặp link giữa nhóm. Các link nghiệp vụ dùng membership của dự án đang chọn; công cụ thẻ cá nhân cần ít nhất một membership Approver.

| Vai trò | Nghiệp vụ |
| --- | --- |
| Admin | Người dùng, dự án/phân quyền, thẻ/chính sách, môi trường/runner, audit, cấp hạn mức; theo dõi dữ liệu dự án |
| Developer | Upload APK, tạo/sửa/gửi yêu cầu, tạo rollback trong dự án được cấp role |
| Approver | Hàng chờ ký, thẻ của tôi, biên nhận, hạn mức ký; ký/hủy duyệt bằng thẻ |
| Operator | Chuẩn bị/triển khai APK đã duyệt; runner kiểm tra trước khi cài |
| Auditor | Theo dõi dữ liệu/lịch sử dự án, không có công cụ mutation nghiệp vụ |

Admin thuần không thấy “Thẻ của tôi”, “Biên nhận đã lưu”, “Hạn mức ký”, cảnh báo thẻ cá nhân hoặc nhóm nghiệp vụ. Gõ thẳng đường dẫn các trang này cũng bị 403. Hồ sơ của người không có role Approver hiển thị là hồ sơ cá nhân, không yêu cầu thao tác thẻ.

Admin được cấp thêm Developer/Approver/Operator sẽ có đúng công cụ bổ sung theo membership, không suy ra từ `is_admin`. Backend vẫn là nơi quyết định quyền thực tế, giữ các kiểm tra chỉ định người duyệt, chống tự duyệt, chủ thẻ, project, freeze, quorum và approval dùng một lần. Các quyền quản trị khẩn cấp đã có không biến thành quyền ký bằng thẻ của người khác.

## Kiểm tra đã thực hiện

- Test APDU ngắn/mở rộng: che PIN và dữ liệu nhạy cảm cả khi card/exception phản chiếu dữ liệu; command/response chuyển qua transport không đổi.
- Test API monitor: không đăng nhập → 401; Approver → 403; Admin → đọc được; sai origin/host → 403; logout → token không dùng lại được.
- Test PostgreSQL/API: Admin không tự upload/tạo/ký/triển khai; Auditor chỉ đọc; cấp rồi thu hồi role Developer cho Admin có hiệu lực ngay ở API.
- Kiểm tra thật trên thẻ gốc: 45 lượt PC/SC, xác thực PIN/ECC, không có PIN trong buffer; khóa v8, số dư 96 và counter 6 giữ nguyên.
- Báo cáo backend: `.runtime/apdu-role-final-tests.xml`; báo cáo giao tiếp thật: `.runtime/apdu-monitor-live-check.json`. Kiểm tra UI dùng các tài khoản mẫu, gồm Admin thuần, role đơn và đa role qua dự án khác nhau.

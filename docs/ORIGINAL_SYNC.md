# ReleasePass đã đồng bộ — 02/12/2026

Luồng hiện tại: **React → FastAPI mới → bridge Windows PC/SC → applet V3 trong Oracle → NVM gốc**. Web bàn giao thao tác ký cho ứng dụng cục bộ, không nhận PIN hay gọi bridge.

Đã thêm [màn hình APDU và menu theo role](APDU_MONITOR.md): http://127.0.0.1:8766/apdu-monitor, đăng nhập Admin. Log có TX/RX/SW thực tế, che PIN trước khi lưu bộ đệm RAM. Năm tài khoản demo hiện dùng chung mật khẩu `88888888` theo yêu cầu; PIN thẻ giữ nguyên.

| Thành phần | Cấu hình chính |
| --- | --- |
| Web | http://127.0.0.1:5173 |
| Backend / bridge | http://127.0.0.1:8001 / http://127.0.0.1:8766 |
| Transport | Windows PC/SC, `Oracle Java Card PCSC Reader 0` |
| Oracle | Cổng 9025, `D:\JavaCard\data\oracle-card\card.nvm` |
| DB | PostgreSQL 17 tại 55433, database `releasepass_original` |
| Thẻ chính | `92c3686f-78f4-41d3-ae56-63d332091ee3`, chủ thẻ `approver`, khóa v8 |

## Bật hệ thống

```powershell
Set-Location -LiteralPath 'D:\JavaCard'
& '.\.venv\Scripts\python.exe' -B -E -m releasepass.dev
```

Mở http://127.0.0.1:5173. Tài khoản `admin`, `developer`, `approver`, `operator`, `auditor` giữ mật khẩu cũ tại `D:\JavaCard\data\demo-credentials.json`; PIN giữ nguyên tại `D:\JavaCard\data\demo-card.json`. Không cấp lại thẻ, không chạy bootstrap hay nhận thêm 20 lượt của thẻ demo riêng.

Đọc thẻ bằng ứng dụng cục bộ:

```powershell
Set-Location -LiteralPath 'D:\JavaCard\management-web-ReleasePass'
& '.\backend\.venv\Scripts\python.exe' -B -E '.\tools\oracle_client.py' --user approver show
```

Ứng dụng hỏi mật khẩu/PIN tại máy. Sau khi web giao `request_id`, dùng `sign-request <request_id>` thay cho `show`; ứng dụng tạo challenge bằng chính phiên đăng nhập, hiển thị nội dung xác nhận rồi ký trên thẻ. Android APK demo cũ dùng hợp đồng API cũ, cần đổi sang API mới nếu tiếp tục dùng APK đó; không mô tả APK cũ là đã chuyển đổi tự động.

## Dữ liệu đã chuyển

- 32 bảng, 1.513 bản ghi nguồn giữ nguyên trong `original_records`, mã hóa AES-GCM với AAD theo bảng và định danh bản ghi.
- Ánh xạ nghiệp vụ: 8 tài khoản, 7 membership, 10 hồ sơ thẻ, 11 khóa lịch sử, 42 yêu cầu, 39 approval, 11 hủy duyệt, 28 triển khai, 6 APK và 818 audit nguồn.
- Giữ nguyên descriptor nhị phân, signing input, chữ ký, khóa công khai. Đã xác minh chữ ký gốc, không ký lại lịch sử.
- Thẻ chính giữ số dư 96, grant sequence 1, sign counter 6; không cấp thêm lượt. Chứng từ hủy duyệt không tiêu lượt được lưu riêng với counter tương ứng.
- Không phục hồi phiên/challenge đang chờ. Deployment `PREPARED` thành `CANCELLED`, `STARTED` thành `UNKNOWN` để tránh cài lại không rõ kết quả; trạng thái gốc nằm trong bản ghi mã hóa. Approval đã hết hạn được đánh dấu `EXPIRED`.
- Ba environment trùng tên thêm hậu tố ID để đáp ứng ràng buộc BE mới; ID và liên kết giữ nguyên.
- Mật khẩu scrypt cũ dùng được; đăng nhập thành công nâng sang Argon2. Không đặt lại mật khẩu.

DB nguồn PostgreSQL 18 tại 55432 và DB/NVM demo riêng được giữ đối chiếu. Chỉ backend mới phục vụ ghi nghiệp vụ. Lệnh bật cũ chuyển tới launcher mới; `releasepass.serve` chặn khởi động backend/bridge cũ sau cutover.

## Mã hóa và backup

Hồ sơ chữ, lý do yêu cầu/triển khai/thu hồi thẻ/cấp hạn mức được mã hóa AES-256-GCM tại lớp lưu trữ; ảnh, audit, idempotency và bằng chứng Oracle tiếp tục mã hóa theo lớp riêng. ID/status/trường truy vấn còn đọc được. Khóa `.runtime/database-key.dpapi` và bản xuất `.runtime/source-export.dpapi` được Windows bảo vệ theo tài khoản hiện tại. Không commit `.runtime`/`.env`.

Tác vụ `ReleasePass-Full-Backup-21h` giữ lịch 21h, trigger đăng nhập và chạy bù; action mới là `scripts/backup_original_stack.py --due`. Không cần mở Codex. Bộ mới gồm dump DB chính, APK, NVM gốc, CAP, mã nguồn và cấu hình/khóa phục hồi, mã hóa cả archive bằng AES-256-GCM, giữ 7 ngày và 4 tuần khác nhau.

Lưu tại `D:\JavaCard\backups\full\synchronized` và `E:\ReleasePassBackups\full\synchronized`; bản trước chuyển đổi vẫn giữ ở `full\prechange`.

```powershell
Set-Location -LiteralPath 'D:\JavaCard\management-web-ReleasePass'
& '.\backend\.venv\Scripts\python.exe' -B -E '.\scripts\backup_original_stack.py'
```

Backup bật bảo trì, đợi mutation, dừng bridge an toàn và tắt Oracle để flush NVM; tạo dump, kiểm tra hash mọi file, phục hồi dump vào DB thử và so số lượng. Sau đó tự mở lại Oracle/bridge, trả cờ bảo trì về trạng thái ban đầu. Có job `STARTED` thì từ chối để chạy lại sau. Báo cáo tại `.runtime/synchronized-backup-last.json`.

## Kiểm chứng

`scripts/verify_original_live.py` đăng nhập bằng 5 tài khoản cũ, xác thực PIN/ECC qua PC/SC, đọc hồ sơ và đối chiếu quota/counter, không tiêu lượt ký. `/native-provider` công bố `windows-pcsc`, reader Windows và `host_side_card_signing=false`. Suite ký/ghi trên Oracle dùng NVM test riêng để không tiêu hạn mức thẻ chính; kết quả tại `.runtime/final-sync-tests.xml`.

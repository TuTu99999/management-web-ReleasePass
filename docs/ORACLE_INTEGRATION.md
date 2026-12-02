# Kết nối backend/web với Oracle Java Card V3

> **02/12/2026: đã đồng bộ dữ liệu nguồn và nối thẻ gốc qua Windows PC/SC.** Xem [cấu hình đang dùng](ORIGINAL_SYNC.md). Demo SDK socket bên dưới là cấu hình trước cutover; launcher chọn chế độ mới khi có `.runtime/cutover.json`.

Cập nhật 01/12/2026. Backend của repo đã nhận chữ ký và receipt từ applet V3 chạy trong Oracle JCDK Simulator thật. Web React/TypeScript giữ nguyên nghiệp vụ; chỉ thêm cấu hình proxy và sinh lại type từ OpenAPI. Không đưa PIN hay khóa riêng thẻ vào web/backend.

## Bản demo đang chạy trên máy này

| Thành phần | Địa chỉ / vị trí |
| --- | --- |
| React web | http://127.0.0.1:5173 |
| FastAPI backend mới | http://127.0.0.1:8001 |
| Local card bridge | http://127.0.0.1:8766 |
| PostgreSQL test/demo riêng | 127.0.0.1:55433, `.runtime/postgres/pgdata` |
| Thẻ demo V3 riêng | `.runtime/oracle-card/card.nvm` |
| Tài khoản, mật khẩu và PIN local | `.runtime/DEMO_ACCESS.txt` — không đưa lên Git |

Thẻ demo mới thuộc `appr1`, hồ sơ Pham Khac Tu, được Admin cấp 20 lượt và chủ thẻ nhận bằng PIN/ECC. CardId mới khác thẻ demo cũ. Không chép số dư bằng cách sửa DB/NVM. Khởi chạy lại giữ nguyên ảnh, PIN, khóa và số dư đã dùng.

Docker Desktop trên máy hiện thoát với mã 1. Theo hướng dẫn `RUN_WITHOUT_DOCKER.md` của repo, môi trường này dùng PostgreSQL 17.11 đã có sẵn, chạy instance riêng bằng `scripts/dev-db.ps1`. Không dùng hoặc sửa service PostgreSQL cũ. Bản 16 trong Docker vẫn được giữ làm cấu hình mặc định cho máy khác.

Bridge của demo này dùng **Oracle SDK socket transport** nối tới `jcsw.exe`, không phải công cụ `card_sim` ký trên máy chủ. VM tự chạy applet/CAP và lưu NVM; không có khóa riêng thẻ trong Python. Đây là một VM riêng để không phải đổi cấu hình đầu đọc Windows PC/SC đang phục vụ demo cũ. `/native-provider` công bố rõ loại transport; không gọi socket này là đầu đọc PC/SC hoặc NFC.

## Bật lại demo

PowerShell tại `D:\JavaCard\management-web-ReleasePass`:

```powershell
.\scripts\start-oracle-demo.ps1
```

Lệnh bật PostgreSQL riêng, migrate/seed DB mới, backend 8001, bridge 8766, kiểm tra/cấp thẻ demo riêng và bật Vite 5173. Cấu hình môi trường/backend dependency và Node dependency trên máy đã được chuẩn bị. Lệnh không tải runtime và không cài lại applet khi NVM đã có. Nếu cần đổi vị trí project thẻ hoặc PostgreSQL:

```powershell
.\scripts\start-oracle-demo.ps1 -CardRoot D:\JavaCard -PgBin D:\DevTools\PostgreSQL17\pgsql\bin
```

File `.runtime/integration.json`, `backend/.env`, `.runtime/demo-card.json` chứa cấu hình riêng của máy và bị Git bỏ qua. `ORACLE_AUTHORITY_KEY_FILE` phải chỉ tới authority P-256 có public key khớp trust anchor trong CAP; đây không phải private key của thẻ. Máy khác cần cấu hình authority/CAP của chính môi trường đó.

## Handoff từ web sang ứng dụng local

Web không có ô nhập PIN và không gọi bridge. Người dùng tạo yêu cầu/cấp hạn mức/prepare trên web, sau đó chuyển mã thao tác sang ứng dụng local. CLI dưới đây là client tối thiểu cho việc đó:

```powershell
# Đọc hồ sơ, capability, hạn mức và bộ nhớ thẻ.
.\backend\.venv\Scripts\python.exe -B -E tools/oracle_client.py --user appr1 show

# Nhận khoản cấp do Admin tạo trên web.
.\backend\.venv\Scripts\python.exe -B -E tools/oracle_client.py --user appr1 claim-grant <grant_id>

# Đọc bản so sánh, tạo challenge trong cùng phiên của ứng dụng và ký bằng thẻ.
.\backend\.venv\Scripts\python.exe -B -E tools/oracle_client.py --user appr1 sign-request <request_id>

# Đổi PIN hoặc archive lô biên nhận.
.\backend\.venv\Scripts\python.exe -B -E tools/oracle_client.py --user appr1 change-pin
.\backend\.venv\Scripts\python.exe -B -E tools/oracle_client.py --user appr1 archive
```

Client hỏi mật khẩu/PIN bằng prompt local, không đặt trong URL/đối số lệnh/log. Một challenge phải complete bằng đúng phiên tạo nó; ứng dụng tạo challenge từ request_id, không lấy token phiên web để dùng lại.

Runner ADB được chuẩn bị tại `tools/oracle_runner.py`; chạy bằng đúng Operator đã prepare và token runner từ lần cấp/rotate-token:

```powershell
.\backend\.venv\Scripts\python.exe -B -E tools/oracle_runner.py <deployment_id> --card-root D:\JavaCard --operator-user op1 --runner-token-file <file_token_local>
```

Runner kiểm raw receipt/signature, quota, nhóm người duyệt, đích và hash file, giữ Windows read lock khi commit/cài, không tự cài lại khi đã có journal. Kết quả cài không xác định báo UNKNOWN và vẫn khóa thiết bị để đối soát. Trong lần nghiệm thu này, giao thức runner được test với Android stub; Emulator đang tắt nên **chưa nghiệm thu cài APK thật qua runner mới**. Không coi kết quả SUCCEEDED của stub là bằng chứng ADB.

## API và dữ liệu đã nối

- Namespace `/oracle` cho enrollment/proof, PIN generation, auth challenge/card session, operation grant, rollover, profile sync, quota claim/receipt, archive, signing ticket và complete. API web cũ và các simulator dev giữ contract của chúng.
- Nhánh thẻ V3 trong API tạo/complete signing challenge dùng TLV/domain/signing input đúng applet. Một receipt V3 xác minh cả quyết định và số dư; không yêu cầu chữ ký JSON thứ hai.
- Raw receipt được đối soát một lần theo counter và lưu mã hóa AES-GCM. Counter/số dư không bị đổi lần hai khi retry. Bằng chứng receipt được ghi riêng trước khi complete approval để giữ dấu vết lượt đã dùng nếu approval sau đó bị từ chối.
- Archive verify và commit DB trước khi trả ACK ký gắn đúng batch. Các receipt nhận hạn mức và quyết định cùng được đếm vào sức chứa 32 ô của thẻ.
- PIN/rotation proof ràng buộc đúng thẻ/khóa/phiên; proof PIN generation không tăng business counter. Thu hồi gửi qua operation grant được thẻ latch bền.
- Bundle runner thêm raw descriptor/receipt/signing input/public key lịch sử và target; backend tiếp tục kiểm quyền, freeze, quorum và approval dùng một lần ở commit.
- Schema mới ở migration `0013`; model/operation/decision/receipt payload Oracle được mã hóa với AAD theo record. OpenAPI được xuất từ code, TypeScript type được sinh lại.

## Kiểm tra và giới hạn

Đã chạy kiểm thử với PostgreSQL thật và Oracle native, ảnh NVM riêng. Báo cáo cuối nằm trong `.runtime/final-integration-tests.xml`; web có 66 test unit/component qua, lint/typecheck/build qua. Các ca native kiểm cấp thẻ/auth, grant/sign/archive/restart, lượt cuối, rollover, ảnh 32.000 byte/đổi PIN hết hạn/PIN cũ, sửa receipt, ràng buộc phiên, thu hồi bền và bundle/runner protocol.

```powershell
Set-Location backend
$env:RELEASEPASS_CARD_ROOT = 'D:\JavaCard'
.\.venv\Scripts\python.exe -B -E -m pytest -q --basetemp=../.runtime/retest
.\.venv\Scripts\ruff.exe check . ../tools/oracle_bridge ../tools/oracle_client.py ../tools/oracle_runner.py
.\.venv\Scripts\mypy.exe app
.\.venv\Scripts\alembic.exe check
.\.venv\Scripts\python.exe -B -E -m app.export_openapi
```

Không đặt biến RELEASEPASS_CARD_ROOT khi chạy ở CI không có Oracle SDK: các ca native được skip có lý do, không gọi đó là nghiệm thu native.

Chưa chuyển dữ liệu DB/NVM đang vận hành từ backend cũ. Chưa nối DB/NVM staging này vào bộ backup 21h của demo cũ. Phạm vi mã hóa field DB và full backup ở R6/R7 của báo cáo review vẫn cần một đợt riêng; không tuyên bố mọi cột hồ sơ/ledger đều đã mã hóa. Luồng hai thẻ native đồng thời cũng chưa được nghiệm thu trong lần này, dù backend giữ nghiệp vụ quorum và runner kiểm chứng từng bằng chứng.

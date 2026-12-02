# Rà soát backend web với thẻ Oracle ReleasePass V3

> **02/12/2026:** đã bổ sung migration dữ liệu, mã hóa hồ sơ/lý do và backup AES-GCM DB mới + NVM gốc tại D/E; bridge chính dùng PC/SC. Xem [bộ đã đồng bộ](ORIGINAL_SYNC.md). Các phát hiện R6/R7 bên dưới mô tả snapshot trước sửa.

> Đây là bản ghi review trước tích hợp. Ngày 01/12/2026 đã bổ sung adapter/giao thức native cho R1–R5 và chạy demo riêng; xem [trạng thái và cách chạy hiện tại](ORACLE_INTEGRATION.md). Không dùng kết luận tương thích của snapshot bên dưới để mô tả bản đã tích hợp. R6/R7 và các giới hạn đã ghi vẫn cần xử lý riêng.

Ngày: 01/12/2026. Repo: `Thees-Anh/management-web-ReleasePass`, commit `7b4f31b1a2709e461943ae8b03bcb4203eb25f7a`.

## Kết luận

Backend có nền tảng nghiệp vụ để tiếp tục phát triển: phân quyền theo project, chống tự duyệt, revision/idempotency, quorum, freeze, so sánh APK, ledger hạn mức, khóa đồng thời khi commit và đối soát sau restore. Tuy nhiên **chưa tương thích trực tiếp với applet, bridge và runner Oracle V3 đang vận hành ở D:\JavaCard**. Không nên thay backend cũ bằng repo này rồi kết luận hệ thống đã tích hợp.

Repo tự ghi rõ đang dùng `tools/card_sim` và `tools/runner_sim`. Các quyết định về JSON và chữ ký được chốt để hai simulator này chạy với nhau, còn đối chiếu thiết bị được để mở trong `backend/README.md` và `docs/ACCEPTANCE.md`. Các vấn đề dưới đây chủ yếu là khoảng trống tích hợp so với thẻ V3 hiện có; không phải kết luận toàn bộ backend không hoạt động trong môi trường simulator riêng.

Phạm vi: đọc backend và công cụ, đối chiếu source/contract hiện tại; không rà soát UI đầy đủ. Không chạy dịch vụ, sửa DB, cấp lại thẻ hoặc dùng khóa/PIN thật. Chỉ bổ sung báo cáo và script kiểm tra độc lập, không sửa logic sản phẩm.

## Những điểm cần sửa trước khi tích hợp

### R1 — P1: Thiếu chuỗi xác thực, cấp quyền và quản lý vòng đời thẻ mà bridge gọi

Bằng chứng: [enrollment](../backend/app/routers/cards.py#L76), [schema thẻ](../backend/app/schemas/cards.py), `contracts/backend.openapi.json`. Đối chiếu với `../releasepass/bridge.py` trong checkout thẻ, các đoạn `personalize`, `synchronize_pin_state`, `authenticate_card`, `operate` và `rollover`.

- Bridge cần `/cards/{id}/auth-challenges`, `/card-auth-challenges/{id}/complete`, `/cards/{id}/access`, `/cards/{id}/operation-grants`, `/cards/{id}/pin-state-challenges`, `/cards/{id}/key-rotations`; backend mới chưa có các route này.
- Enrollment mới chỉ trả id/nonce; bridge cần `ticket_hex` và `signature_hex` để gửi INS 70. Complete mới nhận `proof_signature_hex` ký nonce, còn applet trả proof có domain và ticket riêng; bridge gửi `signature_hex` và `applet_version`.
- `/pin-events` yêu cầu tăng business counter và ký thông điệp JSON hash. V3 đổi PIN dùng pin generation/proof, không tăng business counter. Chỉ có API đặt rotation policy chưa tạo được luồng tự đổi khóa trên thẻ.
- Login mới trả `token`, bridge/demo hiện tại đọc `access_token`. Cần mapping rõ ràng, không chỉ đổi base URL.

Hậu quả: dừng ở đăng nhập/cấp thẻ/xác thực hoặc không thể cấp grant cho thao tác bảo vệ. Không được bỏ qua bước xác thực/grant để làm cho demo chạy.

Cách xử lý: bổ sung adapter/API theo OpenAPI hiện tại hoặc sửa bridge có kiểm thử tương đương; authority ký ticket phải khớp trust anchor của applet. Giữ đúng kiểm tra user/session/card/PIN/key và hỗ trợ proof đổi PIN/rollover gốc.

### R2 — P1: Bytes descriptor và thông điệp ECDSA không trùng applet V3

Bằng chứng: [tạo descriptor](../backend/app/routers/approvals.py#L96), [xác minh complete](../backend/app/routers/approvals.py#L338), [signed_counter_message](../backend/app/security/card_signatures.py#L39).

Backend này ký/verify `SHA256(canonical JSON descriptor) || counter_u64_be` (40 byte), domain descriptor `releasepass.decision.v1`. Applet V3 nhận TLV tuần tự và ký:

```text
RP/DECISION-QUOTA/v3\0 || counter8 || balanceBefore8 || balanceAfter8
                      || descriptorLength4 || descriptorTLV
```

Descriptor V3 dùng domain `ReleasePass/Decision/v2` và có các field chưa được biểu diễn tương đương trong schema mới: approvalId, releaseId, versionName, apkSize, requester, issuedAt, context/policy/group/requiredApprovals; rollback/revoke có ràng buộc riêng. Backend mới chưa có `/signing-challenges/{id}/card-ticket` để phát ticket đúng expected counter.

Kiểm tra ECC độc lập đã chứng minh: chữ ký hợp lệ trên thông điệp V3 không xác minh được theo helper mới; JSON cũng bị decoder V3 từ chối. Đổi JSON thành TLV sau khi đã ký không sửa được chữ ký.

Cách xử lý: dùng codec thống nhất với `releasepass/protocol.py` và `releasepass/card_v3.py`; lưu descriptor bytes/receipt nguyên gốc, verify đúng signing input rồi mới diễn giải sang dữ liệu web. JSON trình bày có thể giữ nhưng không được thay bytes đã ký.

### R3 — P1: Nhận và dùng hạn mức đang dùng ticket/receipt khác thẻ

Bằng chứng: [issue_ticket](../backend/app/services/quota.py#L166), [accept_ticket](../backend/app/services/quota.py#L204), [apply_spend](../backend/app/services/quota.py#L263).

- Ticket mới là JSON `releasepass.quota.grant-ticket.v1`; nonce do server sinh, thiếu grant sequence theo layout V3. Thẻ yêu cầu ticket nhị phân `RP/QUOTA-GRANT/v1\0` chứa nonce lấy từ INS 51, sequence, expected balance, Admin và operation ID.
- Route mới dùng `/quota-grants/{id}/claim` và `/complete`; bridge cần `/claim-challenges` và `/cards/{id}/quota-receipts`.
- Complete quyết định mới cần chữ ký quyết định và một `quota_receipt` có chữ ký JSON riêng. V3 trả **một receipt loại 3**, chữ ký đó đồng thời ràng buộc descriptor/counter/số dư. Không có APDU yêu cầu thẻ ký JSON receipt thứ hai.
- Public key ký ticket đang được suy ra từ AUDIT_KEY; không mặc định trùng authority đã pin trong applet đang cài.

Cách xử lý: nhận raw receipt V3, xác minh bằng public key lịch sử rồi cập nhật ledger một lần. Lấy nonce/counter/sequence từ thẻ khi phát ticket. Giữ cơ chế đối soát receipt khi approval không còn được chấp nhận; không tự hoàn lượt hoặc ghi số dư thẳng vào thẻ.

### R4 — P1: Archive chưa trả ACK thẻ chấp nhận; cách đếm ô bỏ qua receipt cấp lượt

Bằng chứng: [save_receipts](../backend/app/routers/cards.py#L315), [require_receipt_space](../backend/app/services/cards.py#L94). Bridge hiện hành: `archive_current` ở `../releasepass/bridge.py`.

Backend mới nhận `{receipts:[descriptor_hash,counter,signature,...]}` và trả danh sách đã lưu. Bridge gửi `{receipts_hex:[...]}` gồm receipt loại 2/3, cần phản hồi `ticket_hex/signature_hex` của ACK `RP/ARCHIVE/v1\0` gắn card/key/count/counter/batch hash rồi mới gửi INS 43.

Chỉ lưu DB hoặc trả HTTP thành công chưa làm thẻ giải phóng ô. Cách đếm hiện tại chỉ đếm challenge quyết định đã chấp nhận, trong khi V3 dùng chung 32 ô cho cả receipt nhận hạn mức và quyết định. Công cụ card_sim hiện cũng không đưa receipt nhận lượt vào cùng danh sách archive.

Cách xử lý: verify và lưu bền đủ raw receipt, commit DB rồi mới phát ACK đúng lô; thử một khoản cấp + 31 quyết định, archive, ký tiếp. Không xóa thẻ hoặc reset counter để vượt giới hạn.

### R5 — P1: Runner thật không dùng được endpoint/bundle mới

Bằng chứng: [runner_bundle](../backend/app/routers/deployments.py#L244), [Bundle](../backend/app/schemas/deployments.py#L60), `tools/runner_sim/__main__.py`. Runner thật: `../releasepass/runner.py`.

Runner hiện gọi `GET /runner/jobs/{id}`, cần deployment/device/artifact, descriptor_hex, signing_input_hex và card_public_key_hex để kiểm chứng trước ADB. Backend mới dùng `/runner/jobs/{id}/bundle`, bundle chỉ có các view approval và metadata APK, thiếu các bytes/public key đó. Cơ chế token runner cũng khác. `runner_sim` chỉ mô phỏng cài, không gọi ADB, nên E2E của repo chưa chứng minh APK đã được cài lên Emulator.

Cách xử lý: cung cấp bundle đủ bằng chứng và adapter xác thực runner, hoặc nâng runner thật theo contract mới, vẫn giữ xác minh ECC/hash/đích/trạng thái trước commit. Với quorum 2 cần mở rộng runner hiện tại (đang chặn requiredApprovals=2), kiểm riêng từng thẻ và cùng commitment.

### R6 — P2: Chưa giữ phạm vi mã hóa DB như hệ thống hiện tại

Bằng chứng: [Profile](../backend/app/models/cards.py#L79), [sync_profile](../backend/app/routers/profile.py#L62), [QuotaGrant/QuotaTransaction](../backend/app/models/quota.py), [Challenge/Approval](../backend/app/models/approvals.py).

AES-GCM hiện được gọi cho ảnh, audit payload và idempotency response. Hồ sơ chữ được gán trực tiếp vào cột String; descriptor/ticket là JSONB; reason và một số chi tiết ledger cũng lưu rõ. Không có TypeDecorator/hook mã hóa chung trong lớp DB. Không nên nói toàn bộ dữ liệu nhạy cảm DB đã mã hóa chỉ vì ảnh/audit có AES-GCM.

Cách xử lý: chốt danh sách field nhạy cảm cần mã hóa như bản đang dùng, dùng AES-GCM với AAD gắn bảng/record/schema, khóa quản lý riêng và có migration dữ liệu cũ. Giữ các ID/status/index cần truy vấn ở dạng rõ theo thiết kế đã thống nhất. Không chỉ mã hóa response API.

### R7 — P2: Backup mới chưa là bản phục hồi toàn hệ thống và chưa mã hóa archive

Bằng chứng: [backup.ps1](../scripts/backup.ps1#L27), [README backup](../backend/README.md).

Script gọi pg_dump custom format, chép APK/config và SHA-256 manifest. Custom format và checksum không phải mã hóa; các cột hồ sơ rõ cũng sẽ nằm trong dump. Không thu NVM/CAP và các khóa/cấu hình Oracle/bridge; chưa nối vào bộ backup mã hóa 21h D/E của máy hiện tại.

Cách xử lý: khi chọn backend chính thức, cập nhật bộ backup nhất quán để gồm đúng DB/schema mới + APK + NVM + CAP + cấu hình/khóa cần khôi phục, mã hóa cả gói, tách nơi lưu khóa phục hồi, giữ retention/lịch 21h. Thử restore ở môi trường riêng trước khi thay backup cũ.

### R8 — P2: Backend chấp nhận hồ sơ/ảnh lớn hơn khả năng thẻ

Bằng chứng: [MAX_PHOTO_BYTES](../backend/app/routers/profile.py#L26), [ProfileInput](../backend/app/routers/profile.py#L32), `../releasepass/card_v3.py`, `../card/src/releasepass/card/CardRecords.java`.

Ảnh backend cho 32.768 byte; V3 tối đa 32.000 byte. Backend cho email 254 ký tự; thẻ giới hạn 128 byte UTF-8. Các trường giới hạn số ký tự (tên, đơn vị, chức vụ) cũng có thể vượt giới hạn byte của thẻ khi dùng tiếng Việt. Backend đã có chuẩn hóa ảnh/pixel, nên phần đó có thể tái sử dụng khi tích hợp.

Cách xử lý: kiểm UTF-8 byte và tổng profile 640 byte theo capability; ảnh chuẩn hóa phải <=32.000 byte trước khi đồng bộ thẻ. Nếu cố ý cho hồ sơ web lớn hơn, phải phân biệt rõ field/bản trên web và bản trên thẻ, không báo đã đồng bộ khi thẻ từ chối.

## Kiểm tra đã thực hiện trong lần rà soát này

- Clone và đọc source ở commit nêu trên; không chạy seed/migration hay thay dịch vụ cổng 8000.
- Parse/compile trong bộ nhớ 72 file Python của app/tests/tools/scripts: không lỗi cú pháp.
- So route khai báo trong router với OpenAPI của repo: không có route router bị thiếu khỏi export.
- So một tập 10 endpoint cần cho bridge/runner hiện hành: cả 10 chưa có trong contract mới. Đây là tập được chọn để kiểm tra, không phải tổng mọi API còn thiếu.
- Dùng đúng hai helper thuần `canonical_bytes` và `signed_counter_message` đọc từ source mới; dùng codec V3 hiện hành dựng descriptor thử hợp lệ. Kiểm chữ ký ECC với khóa ngẫu nhiên tạm: V3 tự xác minh thành công, xác minh bằng thông điệp backend mới bị từ chối đúng như dự đoán; decoder V3 từ chối JSON.
- Không chạy lại bộ pytest/PostgreSQL của backend: checkout chưa có môi trường uv/dependency (SQLAlchemy, Alembic, Androguard, Pillow...) và database test riêng. Không dùng DB đang vận hành để chạy thử. Các kết quả pass ghi sẵn trong repo là báo cáo của bên phát triển, chưa được xác minh lại ở lần này.
- Không có kiểm thử live HTTP/PCSC/ADB trong lần rà soát này; không gọi đây là nghiệm thu E2E.

Công cụ chạy lại (từ thư mục repo đã clone, dùng Python đã có trên máy):

```powershell
& 'D:\JavaCard\.venv\Scripts\python.exe' -B -E scripts/review_oracle_v3_contract.py --card-root D:\JavaCard
```

Kết quả máy đọc được: [ORACLE_V3_CONTRACT_CHECK.json](ORACLE_V3_CONTRACT_CHECK.json). Không chứa khóa/PIN/token/dữ liệu thẻ thật. Cờ `compatible_without_integration_changes=false` là kết quả đối chiếu, không phải lỗi chương trình kiểm tra.

## Thứ tự xử lý đề nghị

1. Chốt contract thẻ V3 và phân công backend/bridge/runner; giữ nguyên codec/quy tắc mật mã thẻ hiện hành làm điểm chuẩn.
2. Nối enrollment → auth/session/grant → PIN proof/rollover trước. Nghiệm thu một thẻ riêng, không ghi lại NVM đang vận hành để thử.
3. Nối quota claim/receipt → quyết định release/rollback/revoke → archive; kiểm retry/mất phản hồi/mất nguồn/đối soát.
4. Nối bundle và runner ADB thật; chạy ký/cài v1 → v2 → rollback v1, chặn hash sai/hủy/expired/replay/freeze/quorum thiếu.
5. Chốt mã hóa field, migration DB và backup/restore; sau đó tích hợp UI/app theo OpenAPI đã xuất lại.

Không cần viết lại phần phân quyền và toàn bộ UI chỉ để sửa các khác biệt trên. Backend và DB hiện tại vẫn được giữ nguyên trong lần rà soát này.

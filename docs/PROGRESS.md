# Tiến độ ReleasePass

## Backend

- APDU/role (02/12/2026) — Bridge có monitor chỉ đọc dành cho Admin, ghi TX/RX/SW/thời gian tại transport PC/SC/SDK, 500 lượt RAM, che PIN/cá nhân hóa/hồ sơ/ảnh trước buffer. Có lọc/tạm dừng/tải log đã che; không có API gửi APDU tùy ý. Đã bắt 45 lượt PC/SC thật trên thẻ gốc, PIN không lọt buffer, khóa v8/quota 96/counter 6 giữ nguyên. Backend 55/55 test đạt, gồm ma trận API role và Oracle native; Ruff/mypy/export OpenAPI đạt. Xem `docs/APDU_MONITOR.md`.

- Đồng bộ nguồn (02/12/2026) — Đã chuyển 1.513 bản ghi/32 bảng sang DB riêng `releasepass_original`, ánh xạ 8 user/10 card/42 request/39 approval/28 deployment/6 APK, giữ chữ ký và quota thẻ v8 (96/sequence 1/counter 6). Bridge chuyển Windows PC/SC tới NVM gốc, không tái cấp thẻ. Có nâng hash mật khẩu cũ, mã hóa hồ sơ/lý do và khóa DPAPI. Backup 21h chuyển sang dump DB mới + NVM, mã hóa D/E và phục hồi DB thử. Xem `docs/ORIGINAL_SYNC.md`.

- Tích hợp Oracle V3 (01/12/2026) — Đã nối backend với applet native qua namespace `/oracle`, codec đúng source thẻ, migration 0013, authority riêng, auth/PIN generation/rollover, grant/receipt/ledger, archive ACK, raw signing và bundle runner. Đã chạy hồi quy PostgreSQL thật và Oracle VM/NVM riêng; báo cáo cuối `.runtime/final-integration-tests.xml`. Thẻ demo riêng `appr1` nhận 20 lượt bằng PIN/ECC. Docker Desktop không chạy được nên dùng hướng dẫn dev-db của repo với PostgreSQL 17.11 sẵn có, cổng 55433. Backend 8001/bridge 8766/web 5173 đang chạy. Chưa nghiệm thu ADB thật hoặc hai VM thẻ duyệt đôi đồng thời, chưa migrate dữ liệu hay backup demo cũ. Xem `docs/ORACLE_INTEGRATION.md`.

- B0 — Hoàn thành nền tảng FastAPI, migration PostgreSQL, định dạng lỗi, correlation ID, idempotency, audit AES-GCM, bảo trì và `GET /health`.
- Kiểm tra B0 — Ruff và mypy pass. Pytest 8/8 trên PostgreSQL 16.16 thật. Alembic upgrade/check, CLI bảo trì và xuất OpenAPI đều pass.
- Docker Compose đọc cấu hình thành công. Docker Desktop trả lỗi 500 khi khởi động dịch vụ, nên các kiểm tra database chạy trên PostgreSQL 16.16 tạm trên loopback.
- B1 — Đã triển khai tài khoản, phiên, dự án, membership, phân quyền và CLI. Ruff, mypy, 12 test PostgreSQL 16, Alembic và OpenAPI đều pass.
- B2 — Đã triển khai chính sách và kho APK, môi trường, thiết bị, runner và dữ liệu seed. Ruff, mypy, 13 test PostgreSQL 16, Alembic và OpenAPI đều pass.
- B3 — Đã triển khai bản nháp, gửi duyệt, rút, từ chối, gửi lại và tạo rollback. Ruff, mypy, 14 test PostgreSQL 16, Alembic và OpenAPI đều pass. Kiểm tra hiệu lực approval sẽ nối vào B5.

- B4 — Đã triển khai registry, enrollment P-256, hạn khóa/PIN, hồ sơ, biên nhận và card_sim. Ruff, mypy, 15 test PostgreSQL 16, Alembic và OpenAPI đều pass.

- B5 — Đã triển khai challenge theo phiên, chữ ký P-256, counter, approval effective, hủy và resubmit có kiểm tra hiệu lực. Ruff, mypy, 19 test PostgreSQL 16, Alembic và OpenAPI đều pass.
- B6 — Đã triển khai prepare, runner commit/report, timeout UNKNOWN, history, CSV và audit. Test HTTP xác minh quyền Operator/runner và tranh chấp commit. E2E qua hai simulator thành công.
- B7 — Đã triển khai API v2, snapshot chính sách, duyệt đôi, approval group và khóa phát hành. Test tranh chấp freeze/commit pass.
- B8 — Đã triển khai so sánh APK, xác nhận bản so sánh trong challenge và kiểm chứng độc lập. Test APK sửa, rollback và chênh lệch permission pass.
- B9 — Đã triển khai hồ sơ/ảnh mã hóa, claim ticket, ledger, receipt và đối soát. Test retry, grant sai chủ/thẻ, receipt đến muộn và quota đồng thời pass.
- B10 — Đã bổ sung kiểm tra xác thực toàn bộ route, chống dùng lại counter, giới hạn receipt, backup/restore và tài liệu Windows. Ruff, mypy, 30 test PostgreSQL 16, Alembic upgrade/check và export OpenAPI pass. Xem docs/ACCEPTANCE.md cho kết quả E2E và các ca còn mở.
- Sửa sau review — Disable runner không còn khóa vĩnh viễn thiết bị có job STARTED/UNKNOWN và hủy job PREPARED của runner. Upload lại APK trùng hash không ghi đè tệp đang mở. Ruff, mypy, 31 test PostgreSQL 16 và export OpenAPI pass.

## Web

- Sửa menu/role (02/12/2026) — Tách Quản trị/Nghiệp vụ theo vai trò/Theo dõi hệ thống. Admin thuần không có công cụ hoặc cảnh báo thẻ cá nhân; gõ đường dẫn thẻ/biên nhận/quota vẫn bị 403. Menu nghiệp vụ theo dự án; Admin thêm role nhận đúng quyền, không ngầm có role. Hồ sơ người không phải Approver không hiển thị thao tác thẻ. Lint/typecheck/build, 69 unit/component test và 40/40 E2E đạt, gồm menu/route với tám tài khoản mẫu và luồng nghiệp vụ toàn hệ thống. Không thêm gọi bridge hay PIN vào React. Vite mock trong Playwright chạy trực tiếp bằng Node để dừng sạch trên Windows, tránh giữ cổng 4173.

- Đồng bộ dữ liệu thật (02/12/2026) — React dùng backend 8001 và tài khoản/ID gốc. Không thêm form PIN hoặc gọi bridge từ web; ký handoff sang client cục bộ. Đã sinh lại type OpenAPI; lint/typecheck/build và 66 bài test đạt. Backend đạt 40 bài test gồm applet Oracle, Alembic check không có sai lệch. Xem `docs/ORIGINAL_SYNC.md`.

- Đồng bộ GitHub (02/12/2026) — Đã cập nhật main tới a26b452 (giao diện sidebar tối/vàng đồng, dashboard và font Be Vietnam Pro). Giữ nguyên các thay đổi tích hợp Oracle V3 và cấu hình proxy backend 8001; đã đối chiếu nội dung 39 file tích hợp với bản sao trước khi gộp. Lint/typecheck/build qua, 66/66 test web qua; đã kiểm tra trang đăng nhập mới trong trình duyệt và bật lại demo 5173, thẻ riêng vẫn còn 20 lượt. Bản sao Git stash trước cập nhật được giữ để phục hồi.

- Tích hợp Oracle (01/12/2026) — Giữ React/TypeScript và UI hiện có, thêm VITE_BACKEND_PROXY để nối backend 8001 khi giữ demo cũ, sinh lại type từ OpenAPI. Lint/typecheck/build qua; 66 test qua. Đã kiểm tra đăng nhập và GET /me qua Vite proxy tới backend thật, không dùng mock. Web vẫn không nhập PIN/gọi bridge.

- Phase 0 — Hoàn thành nền tảng React 18, TypeScript strict, Vite, Tailwind và shadcn/ui. Cấu hình router, TanStack Query, form, MSW, test và proxy `/api`.
- OpenAPI B0 chỉ có health và schema lỗi. Đã sinh type và ghi hợp đồng tạm cho các endpoint nghiệp vụ trong `web/docs/API_ASSUMPTIONS.md`. Mock Phase 0 có health.
- Đã áp dụng UI UX Pro Max 2.15.0 cho token nền và ghi hướng thiết kế trong `web/docs/DESIGN_SYSTEM.md`. `clsx`, `tailwind-merge` và `class-variance-authority` hỗ trợ quy ước component shadcn/ui.
- Kiểm tra — gen:api, lint, typecheck, build pass. Vitest 9/9. Playwright 1/1 với Microsoft Edge có sẵn.
- Phase 1 — Hoàn thành đăng nhập, đăng xuất, phiên bộ nhớ, điều hướng và phân quyền, dashboard theo dự án, lỗi có mã tra cứu và banner bảo trì. MSW có đủ tám tài khoản seed. Các màn hình nghiệp vụ sau Phase 1 có route và trang chờ.
- Giả định Phase 1 — Dashboard tổng hợp từ các API danh sách. Phiên và bộ đếm đăng nhập sai của MSW nằm trong bộ nhớ trang.
- Kiểm tra Phase 1 — lint, typecheck và build pass. Vitest 23/23, Playwright 12/12 trên Microsoft Edge.
- Phase 2 — Hoàn thành bảy màn hình chỉ đọc: kho APK, danh sách và chi tiết yêu cầu, triển khai, lịch sử và rollback, thẻ, biên nhận. Dùng API qua MSW, dữ liệu APK fixture trong repo và tải tệp qua Bearer.
- Giả định Phase 2 — Lịch sử chi tiết dùng các mốc thời gian từ API hiện có. Dữ liệu chuyển trạng thái từng bước cần hợp đồng request events. Triển khai poll mỗi 10 giây khi tab hiển thị.
- Kiểm tra Phase 2 — lint, typecheck và build pass. Vitest 50/50, có dữ liệu, trạng thái rỗng và 403 cho cả bảy màn hình. Playwright 13/13 trên Microsoft Edge, kiểm tra tải APK đúng SHA-256 và CSV có Bearer.
- Phase 3 — Hoàn thành upload APK có tiến trình, tạo/sửa bản nháp, gửi duyệt, rút, gửi lại và tạo rollback từ lượt triển khai cũ. Retry thủ công giữ key và body. Lỗi 422 gắn vào trường, conflict revision tải lại và mở dialog.
- Giả định Phase 3 — MSW chỉ nhận các APK fixture hợp lệ, dữ liệu ghi và bản ghi replay sống trong bộ nhớ trang. Rollback kiểm tra lượt đã cài hiện hành của cùng thiết bị. Xem web/docs/API_ASSUMPTIONS.md.
- Kiểm tra Phase 3 — lint, typecheck và build pass. Vitest 53/53. Playwright 17/17 trên Microsoft Edge, gồm upload và lỗi policy, tạo/gửi/rút, rollback, 422, revision cũ, chặn tự duyệt và replay.
- Phase 4 — Hoàn thành hàng chờ Approver, từ chối có lý do, handoff ký/hủy duyệt và triển khai, prepare có Idempotency-Key, polling theo phiên và trạng thái, hủy duyệt khẩn cấp và đánh dấu UNKNOWN. Job UNKNOWN khóa prepare và giữ đúng mã để đối soát.
- Giả định Phase 4 — Operator chọn runner đã gán cho thiết bị. Mô phỏng app chỉ có trong dev mock, dữ liệu được giữ trong tab khi đổi tài khoản. Hợp đồng ghi ở web/docs/API_ASSUMPTIONS.md.
- Kiểm tra Phase 4 — lint, typecheck và build pass. Vitest 54/54, Playwright 20/20 trên Microsoft Edge. Đã kiểm tra luồng từ Developer đến triển khai thành công có hash trong lịch sử và bản build thường không chứa simulator.
- Phase 5 — Hoàn thành quản trị người dùng, dự án và vai trò, APK policy, môi trường/thiết bị/runner, registry thẻ và audit. Token runner chỉ hiển thị trong dialog tạo mới. Trạng thái thu hồi hệ thống và đồng bộ thẻ hiển thị riêng.
- Giả định Phase 5 — Thành viên và runner dùng feature flag theo hợp đồng tạm. Mock audit ghi sự kiện quản trị và loại bỏ thông tin đăng nhập. Đổi mật khẩu, cấp is_admin và trạng thái sao lưu có ghi chú chưa hỗ trợ.
- Kiểm tra Phase 5 — lint, typecheck và build pass. Vitest 54/54, Playwright 24/24 trên Microsoft Edge. Test xác nhận chặn non-admin ở cả route và API, bảo vệ tài khoản hiện tại và xóa token khỏi dialog sau khi đóng.
- Phase 6 — Hoàn thành hồ sơ và ảnh qua API có kiểm quyền, hạn mức và ledger, cấp/hủy khoản cấp, so sánh APK, kiểm chứng độc lập, duyệt đôi và khóa phát hành theo dự án. Các màn hình mở rộng chạy MSW theo feature flag.
- Giả định Phase 6 — Duyệt đôi dùng /v2 và approval_group_id, luồng một người giữ hợp đồng hiện hành. Mock dùng bằng chứng ký giả lập và kiểm tra SHA-256 trên byte của APK mẫu. Hợp đồng tạm cập nhật tại web/docs/API_ASSUMPTIONS.md.
- Kiểm tra Phase 6 — lint, typecheck và build pass. Vitest 66/66, gồm đủ 11 lỗi mở rộng và ca tắt flag. Playwright 31/31 trên Edge, gồm ảnh blob, hạn mức, khoản cấp, kiểm chứng bản sao, 0/2 đến 2/2 và freeze/unfreeze.
- Phase 7 — Hoàn thành nghiệm thu web với MSW qua giao diện và HTTP trực tiếp. Đã kiểm tra quyền dự án, trạng thái duyệt, revision, retry giữ key/body sau khi mất phản hồi, sao lưu 503, hết phiên 401, freeze, duyệt đôi, kiểm chứng APK và hạn mức. Đã sửa cuộn ngang ở bảng APK tại 768px và thứ tự kiểm tra quyền, freeze, trạng thái khi mock app chạy lượt triển khai.
- Kiểm tra Phase 7 — Lint, typecheck và build thành công. Vitest 66/66, Playwright 40/40 trên Microsoft Edge. Kiểm tra nhãn, focus bàn phím, tương phản nút đăng nhập và bố cục ở 768px, 1280px. Rà soát mã web và bundle production về lưu token, bridge, ô nhập PIN và chuyển đổi số nguyên lớn.
- Phase 8 — Đã sinh lại type OpenAPI B10, chuyển endpoint đã công bố khỏi nhóm giả định, bật tính năng mở rộng với backend thật và polling trạng thái chờ duyệt qua API. Chế độ lab kiểm chứng APK bản sao có cờ VITE_VERIFICATION_LAB.
- Kiểm tra Phase 8 — gen:api, lint, typecheck, build pass. Vitest 66/66, Playwright mock 40/40 và Playwright thật 2/2 trên Microsoft Edge. Suite thật chạy FastAPI, PostgreSQL 16 và hai simulator trên schema riêng, xác minh SHA-256 trong lịch sử và chặn tự duyệt, Operator sai, freeze và duyệt đôi 1/2.
- Giao diện — Đổi theme sang sidebar tối, màu nhấn vàng đồng và nền kem theo mockup đã duyệt. Thêm font Be Vietnam Pro tự host qua @fontsource/be-vietnam-pro (OFL) để hiển thị đủ dấu tiếng Việt mà không gọi Google Fonts. Tổng quan có 4 chỉ số, biểu đồ lượt cài hoàn tất 7/30 ngày và donut trạng thái yêu cầu, tất cả tính từ API hiện có. Không thêm ô PIN hay ký trên web, bước ký vẫn là handoff sang app.
- Kiểm tra giao diện — lint, typecheck và build pass. Vitest 66/66, Playwright mock 40/40 trên Microsoft Edge.
- Việc còn mở — Nghiệm thu với applet, bridge, runner và Emulator thật, gồm archive trước lần ký 33, mất nguồn và đối soát sau restore.

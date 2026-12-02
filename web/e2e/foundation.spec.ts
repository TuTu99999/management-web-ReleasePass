import { expect, test, type Page } from '@playwright/test'

async function login(page: Page, username: string, password = 'releasepass-demo') {
  await page.getByLabel('Tên đăng nhập').fill(username)
  await page.getByLabel('Mật khẩu').fill(password)
  await page.getByRole('button', { name: 'Đăng nhập' }).click()
}

const users = [
  { name: 'admin', admin: true, approver: false, allProjects: true },
  { name: 'dev1', admin: false, approver: false, allProjects: false },
  { name: 'appr1', admin: false, approver: true, allProjects: false },
  { name: 'appr2', admin: false, approver: true, allProjects: false },
  { name: 'op1', admin: false, approver: false, allProjects: false },
  { name: 'aud1', admin: false, approver: false, allProjects: false },
  { name: 'multi1', admin: false, approver: true, allProjects: true },
  { name: 'admin_appr', admin: true, approver: true, allProjects: true },
]
const forbidden = '403 — Không có quyền truy cập'

test('starts in mock mode and intercepts the health request', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Đăng nhập' })).toBeVisible()
  const health = await page.evaluate(async () => {
    const response = await fetch('/api/health')
    return { status: response.status, body: await response.json(), id: response.headers.get('X-Correlation-ID') }
  })
  expect(health).toMatchObject({ status: 200, body: { status: 'ok' }, id: expect.any(String) })
})

for (const user of users) {
  test(`${user.name} sees authorized navigation and loses session on reload`, async ({ page }) => {
    await page.goto('/')
    await login(page, user.name)
    await expect(page.getByRole('heading', { name: 'Tổng quan' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Cảnh báo thẻ của tôi', exact: true })).toHaveCount(user.approver ? 1 : 0)
    const nav = page.getByRole('navigation', { name: 'Điều hướng chính' })
    await expect(nav.getByRole('link', { name: 'Người dùng' })).toHaveCount(user.admin ? 1 : 0)
    await expect(nav.getByRole('link', { name: 'Hàng chờ duyệt' })).toHaveCount(user.approver ? 1 : 0)
    for (const name of ['Thẻ của tôi', 'Biên nhận đã lưu', 'Hạn mức ký']) {
      await expect(nav.getByRole('link', { name, exact: true })).toHaveCount(user.approver ? 1 : 0)
    }
    if (user.name === 'admin' || user.name === 'aud1') {
      await expect(nav.getByText('Nghiệp vụ theo vai trò', { exact: true })).toHaveCount(0)
      await expect(nav.getByText('Theo dõi hệ thống', { exact: true })).toBeVisible()
    }
    await expect(page.getByLabel('Dự án').locator('option')).toHaveCount(user.allProjects ? 2 : 1)

    for (const [path, heading] of [['/my-card', 'Thẻ của tôi'], ['/my-receipts', 'Biên nhận đã lưu'], ['/my-quota', 'Hạn mức ký']]) {
      await page.evaluate(path => { history.pushState(null, '', path); dispatchEvent(new PopStateEvent('popstate')) }, path)
      await expect(page.getByRole('heading', { name: user.approver ? heading : forbidden, exact: true })).toBeVisible()
    }

    await page.evaluate(() => history.pushState(null, '', '/admin/users'))
    await page.evaluate(() => dispatchEvent(new PopStateEvent('popstate')))
    await expect(page.getByRole('heading', { name: user.admin ? 'Người dùng' : forbidden })).toBeVisible()

    await page.evaluate(() => {
      history.pushState(null, '', '/approvals/inbox')
      dispatchEvent(new PopStateEvent('popstate'))
    })
    await expect(page.getByRole('heading', { name: user.approver ? 'Hàng chờ duyệt' : forbidden })).toBeVisible()

    await page.reload()
    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByRole('heading', { name: 'Đăng nhập' })).toBeVisible()
  })
}

test('switches project and shows only the signed-in owner’s card notices', async ({ page }) => {
  await page.goto('/')
  await login(page, 'appr1')
  await expect(page.getByText('Khóa ký sắp hết hạn')).toBeVisible()
  await expect(page.getByText('Thành công')).toBeVisible()
  await page.getByRole('button', { name: 'Đăng xuất' }).click()
  await expect(page).toHaveURL(/\/login$/)

  await login(page, 'admin')
  await expect(page.getByRole('heading', { name: 'Cảnh báo thẻ của tôi', exact: true })).toHaveCount(0)
  await expect(page.getByRole('navigation', { name: 'Điều hướng chính' }).getByText('Quản trị', { exact: true })).toBeVisible()
  await page.getByLabel('Dự án').selectOption({ label: 'P2-Other' })
  await expect(page.getByText('Chưa có lượt triển khai')).toBeVisible()
  await expect(page.getByRole('region', { name: 'Yêu cầu phát hành' }).getByText('0', { exact: true })).toHaveCount(6)
})

test('blocks repeated login and displays correlation ID with a countdown', async ({ page }) => {
  await page.goto('/')
  for (let i = 0; i < 5; i++) {
    const response = page.waitForResponse((item) => item.url().endsWith('/api/auth/login'))
    await login(page, 'dev1', 'incorrect')
    expect((await response).status()).toBe(401)
    await expect(page.getByRole('button', { name: 'Đăng nhập' })).toBeEnabled()
  }
  await login(page, 'dev1')
  await expect(page.getByRole('timer')).toContainText('Thử lại sau')
  await expect(page.getByRole('button', { name: 'Đăng nhập' })).toBeDisabled()
  await expect(page.getByRole('alert').getByText('Mã tra cứu')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sao chép' })).toBeVisible()
})

test('returns to login with a trace when the active session is revoked', async ({ page }) => {
  await page.goto('/')
  const response = page.waitForResponse((item) => item.url().endsWith('/api/auth/login') && item.ok())
  await login(page, 'dev1')
  const { token } = await (await response).json() as { token: string }
  await expect(page.getByRole('heading', { name: 'Tổng quan' })).toBeVisible()
  const logoutStatus = await page.evaluate(async (sessionToken) => {
    const result = await fetch('/api/auth/logout', { method: 'POST', headers: { Authorization: 'Bearer ' + sessionToken } })
    return result.status
  }, token)
  expect(logoutStatus).toBe(204)
  await page.evaluate(() => {
    history.pushState(null, '', '/requests/00000000-0000-4000-8000-000000000501')
    dispatchEvent(new PopStateEvent('popstate'))
  })
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('alert')).toContainText('đã hết hạn')
  await expect(page.getByRole('alert').getByText('Mã tra cứu')).toBeVisible()
})

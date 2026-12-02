import { useQuery } from '@tanstack/react-query'
import { Activity, ClipboardCheck, FilePlus2, FileText, PackagePlus, ShieldAlert, Smartphone, type LucideIcon } from 'lucide-react'
import { useState } from 'react'
import { Link, useOutletContext } from 'react-router-dom'
import { cardsApi, projectsApi } from '@/api/endpoints/phase-one'
import { canCreateRequest, canUploadArtifact, canUseApproverTools, hasProjectRole } from '@/auth/permissions'
import { ErrorBanner } from '@/components/ErrorBanner'
import { StatusBadge } from '@/components/ReadUI'
import { formatEpochSeconds } from '@/lib/format'
import { requestLabels, type Job, type RequestStatus } from '@/types/phase-one'
import type { Workspace } from '@/components/WorkspaceLayout'
import { InstallChart, StatusDonut, type DonutSegment } from './charts'

async function loadJobs(projectId: string, signal: AbortSignal) {
  const environments = await projectsApi.environments(projectId, signal)
  const devices = (await Promise.all(environments.map((item) => projectsApi.devices(item.id, signal)))).flat()
  return Promise.all(devices.map(async (device) => {
    const deployments = await projectsApi.deployments(device.id, signal)
    const job = deployments.jobs.find((item) => ['STARTED', 'UNKNOWN', 'PREPARED'].includes(item.status))
      ?? deployments.jobs.find((item) => item.id === deployments.current_deployment_id)
    return { device, job, history: deployments.jobs }
  }))
}

const statusColors: Record<RequestStatus, string> = {
  DRAFT: '#cfc8bc',
  PENDING_APPROVAL: '#c4a27a',
  PARTIALLY_APPROVED: '#7c9cc8',
  APPROVED: '#17150f',
  REJECTED: '#c9675c',
  WITHDRAWN: '#8c877e',
}

const DAY = 86_400

export function DashboardPage() {
  const { user, project } = useOutletContext<Workspace>()
  const id = project?.id ?? ''
  const [range, setRange] = useState<7 | 30>(30)
  const showCardNotices = canUseApproverTools(user)
  const requests = useQuery({
    queryKey: ['release-requests', id],
    queryFn: ({ signal }) => projectsApi.requests(id, signal),
    enabled: !!id,
  })
  const jobs = useQuery({
    queryKey: ['dashboard-jobs', id],
    queryFn: ({ signal }) => loadJobs(id, signal),
    enabled: !!id,
  })
  const keys = useQuery({
    queryKey: ['card-notices', 'key'],
    queryFn: ({ signal }) => cardsApi.notices('key', signal),
    enabled: showCardNotices,
  })
  const pins = useQuery({
    queryKey: ['card-notices', 'pin'],
    queryFn: ({ signal }) => cardsApi.notices('pin', signal),
    enabled: showCardNotices,
  })
  const notices = (['key', 'pin'] as const).flatMap((kind) =>
    ((kind === 'key' ? keys.data : pins.data) ?? [])
      .filter((card) => card.owner_id === user.id)
      .map((card) => ({
        id: card.id, kind, status: kind === 'key' ? card.key_status : card.pin_status,
        expires: kind === 'key' ? card.key_expires_at : card.pin_expires_at,
      })))
  const counts = requests.data?.reduce<Partial<Record<RequestStatus, number>>>((result, item) => {
    result[item.status] = (result[item.status] ?? 0) + 1
    return result
  }, {})
  const count = (...statuses: RequestStatus[]) => statuses.reduce((sum, status) => sum + (counts?.[status] ?? 0), 0)
  const totalRequests = requests.data?.length ?? 0

  const allJobs: Job[] = jobs.data?.flatMap((item) => item.history) ?? []
  const daily = successByDay(allJobs, range)
  const succeeded = daily.reduce((sum, item) => sum + item.value, 0)
  const unknownJobs = jobs.data?.filter((item) => item.job?.status === 'UNKNOWN').length ?? 0

  const segments: DonutSegment[] = (Object.keys(requestLabels) as RequestStatus[])
    .map((status) => ({ key: status, value: counts?.[status] ?? 0, color: statusColors[status] }))

  const quick = project ? [
    ...(canUploadArtifact(user, id) ? [{ to: `/projects/${id}/artifacts`, label: 'Tải APK lên', icon: PackagePlus }] : []),
    ...(canCreateRequest(user, id) ? [{ to: `/projects/${id}/requests`, label: 'Tạo yêu cầu phát hành', icon: FilePlus2 }] : []),
    ...(hasProjectRole(user, id, 'APPROVER') ? [{ to: '/approvals/inbox', label: 'Mở hàng chờ duyệt', icon: ClipboardCheck }] : []),
    ...(hasProjectRole(user, id, 'OPERATOR') ? [{ to: '/deployments', label: 'Chuẩn bị triển khai', icon: Activity }] : []),
    { to: `/projects/${id}/history`, label: 'Xem lịch sử phát hành', icon: FileText },
  ] : []

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-extrabold tracking-tight sm:text-3xl">Tổng quan</h1>
          {project && <p className="mt-1 text-muted-foreground">{project.name}</p>}
        </div>
      </div>

      {project ? <>
        <section aria-label="Chỉ số chính" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <Kpi icon={FileText} label="Yêu cầu đang mở" value={requests.data ? count('DRAFT', 'PENDING_APPROVAL', 'PARTIALLY_APPROVED') : undefined}
            note="Bản nháp và đang chờ duyệt" />
          <Kpi icon={ClipboardCheck} label="Chờ ký duyệt" value={requests.data ? count('PENDING_APPROVAL', 'PARTIALLY_APPROVED') : undefined}
            note="Cần chữ ký bằng thẻ" />
          <Kpi icon={Activity} label="Lượt cài hoàn tất" value={jobs.data ? succeeded : undefined}
            note={`Trong ${range} ngày qua`} />
          <Kpi icon={Smartphone} label="Thiết bị" value={jobs.data?.length}
            note={unknownJobs > 0 ? `${unknownJobs} thiết bị cần đối soát` : 'Không có job cần đối soát'} warn={unknownJobs > 0} />
        </section>

        <div className="grid gap-5 xl:grid-cols-[minmax(0,1.7fr)_minmax(20rem,1fr)]">
          <section className="panel flex min-w-0 flex-col gap-4" aria-labelledby="installs-heading">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 id="installs-heading" className="section-title">Lượt cài đặt hoàn tất</h2>
                <p className="mt-2 text-3xl font-extrabold tracking-tight tabular-nums">{jobs.data ? `${succeeded} lượt` : '—'}</p>
                <p className="mt-1 text-xs text-muted-foreground">Theo ngày hoàn tất, giờ Việt Nam</p>
              </div>
              <div role="group" aria-label="Khoảng thời gian" className="flex gap-2">
                {([7, 30] as const).map((days) => <button key={days} type="button" aria-pressed={range === days}
                  onClick={() => setRange(days)}
                  className={`min-h-10 cursor-pointer rounded-full border px-4 text-sm font-semibold ${range === days
                    ? 'border-primary bg-primary text-primary-foreground' : 'border-input bg-white text-[#55504a] hover:bg-[#f7f4ef]'}`}>
                  {days} ngày
                </button>)}
              </div>
            </div>
            {jobs.isPending && <p role="status">Đang tải lượt triển khai…</p>}
            {jobs.isError && <ErrorBanner error={jobs.error} />}
            {jobs.data && <InstallChart data={daily} />}
          </section>

          <section className="panel flex flex-col gap-4" aria-labelledby="requests-heading">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 id="requests-heading" className="section-title">Yêu cầu phát hành</h2>
              <Link to={`/projects/${id}/requests`} className="text-sm font-semibold text-accent-strong underline underline-offset-4">Xem yêu cầu</Link>
            </div>
            {requests.isPending && <p role="status">Đang tải yêu cầu…</p>}
            {requests.isError && <ErrorBanner error={requests.error} />}
            {counts && <div className="flex flex-wrap items-center justify-center gap-6">
              <StatusDonut segments={segments} total={totalRequests} />
              <dl className="grid min-w-44 flex-1 gap-2.5">
                {(Object.entries(requestLabels) as [RequestStatus, string][]).map(([status, label]) => {
                  const value = counts[status] ?? 0
                  return <div key={status} className="flex items-center gap-2.5 text-sm">
                    <span aria-hidden="true" className="size-2.5 shrink-0 rounded-full" style={{ background: statusColors[status] }} />
                    <dt className="flex-1">{label}</dt>
                    <dd className="font-bold tabular-nums">{value}</dd>
                    <span aria-hidden="true" className="w-10 text-right text-muted-foreground tabular-nums">
                      {totalRequests ? `${Math.round((100 * value) / totalRequests)}%` : '–'}
                    </span>
                  </div>
                })}
              </dl>
            </div>}
          </section>
        </div>

        <div className={`grid gap-5 lg:grid-cols-2 ${showCardNotices ? '2xl:grid-cols-[minmax(15rem,0.8fr)_minmax(0,1.6fr)_minmax(17rem,1fr)]' : ''}`}>
          <section className="panel flex flex-col gap-3" aria-labelledby="quick-heading">
            <h2 id="quick-heading" className="section-title mb-1">Truy cập nhanh</h2>
            {quick.map(({ to, label, icon: Icon }) => <Link key={to + label} to={to}
              className="flex min-h-14 items-center gap-3 rounded-xl border border-border bg-white px-4 text-sm font-semibold hover:border-accent hover:bg-[#fcf9f4]">
              <span className="icon-chip size-9 rounded-xl"><Icon aria-hidden="true" size={18} /></span>
              {label}
            </Link>)}
          </section>

          <section className="panel min-w-0 lg:col-span-1" aria-labelledby="jobs-heading">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 id="jobs-heading" className="section-title">Triển khai hiện hành</h2>
              <Link to="/deployments" className="text-sm font-semibold text-accent-strong underline underline-offset-4">Xem lượt triển khai</Link>
            </div>
            {jobs.isPending && <p role="status" className="mt-4">Đang tải thiết bị…</p>}
            {jobs.isError && <div className="mt-4"><ErrorBanner error={jobs.error} /></div>}
            {jobs.data?.length === 0 && <p className="mt-4 text-muted-foreground">Dự án chưa có thiết bị.</p>}
            {jobs.data && jobs.data.length > 0 && <ul className="mt-3 divide-y divide-border">
              {jobs.data.map(({ device, job }) => <li key={device.id} className="flex flex-wrap items-center gap-4 py-3.5">
                <span aria-hidden="true" className="grid size-12 shrink-0 place-items-center rounded-xl bg-primary text-accent">
                  <Smartphone size={22} />
                </span>
                <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <strong className="font-bold">{device.name}</strong>
                  <span className="font-mono text-xs text-muted-foreground">{device.serial}</span>
                </span>
                <span className="flex flex-col items-end gap-1">
                  {job ? <StatusBadge status={job.status} /> : <span className="text-sm text-muted-foreground">Chưa có lượt triển khai</span>}
                  {job && <span className="text-xs text-muted-foreground">{formatEpochSeconds(job.finished_at ?? job.started_at ?? job.prepared_at)}</span>}
                </span>
              </li>)}
            </ul>}
          </section>

          {showCardNotices && <section className="panel lg:col-span-2 2xl:col-span-1" aria-labelledby="cards-heading">
            <h2 id="cards-heading" className="section-title"><ShieldAlert aria-hidden="true" size={20} /> Cảnh báo thẻ của tôi</h2>
            <CardNotices keysPending={keys.isPending || pins.isPending} keysError={keys.error} pinsError={pins.error}
              ready={keys.isSuccess && pins.isSuccess} notices={notices} />
          </section>}
        </div>
      </> : <>
        <p className="panel text-muted-foreground">Bạn chưa có dự án được phép truy cập.</p>
        {showCardNotices && <section className="panel" aria-labelledby="cards-heading">
          <h2 id="cards-heading" className="section-title"><ShieldAlert aria-hidden="true" size={20} /> Cảnh báo thẻ của tôi</h2>
          <CardNotices keysPending={keys.isPending || pins.isPending} keysError={keys.error} pinsError={pins.error}
            ready={keys.isSuccess && pins.isSuccess} notices={notices} />
        </section>}
      </>}
    </div>
  )
}

function Kpi({ icon: Icon, label, value, note, warn = false }: {
  icon: LucideIcon; label: string; value: number | undefined; note: string; warn?: boolean
}) {
  return <div className="panel flex items-start gap-4">
    <span className="icon-chip size-12"><Icon aria-hidden="true" size={22} /></span>
    <div className="min-w-0">
      <p className="text-sm font-semibold text-muted-foreground">{label}</p>
      <p className="mt-1 text-3xl font-extrabold tracking-tight tabular-nums">{value ?? '—'}</p>
      <p className={`mt-1 text-xs ${warn ? 'font-semibold text-[#7a5500]' : 'text-muted-foreground'}`}>{note}</p>
    </div>
  </div>
}

type Notice = { id: string; kind: 'key' | 'pin'; status: string; expires: number | null }

function CardNotices({ keysPending, keysError, pinsError, ready, notices }: {
  keysPending: boolean; keysError: Error | null; pinsError: Error | null; ready: boolean; notices: Notice[]
}) {
  return <>
    {keysPending && <p role="status" className="mt-4">Đang tải cảnh báo…</p>}
    {keysError && <div className="mt-4"><ErrorBanner error={keysError} /></div>}
    {pinsError && <div className="mt-4"><ErrorBanner error={pinsError} /></div>}
    {ready && notices.length === 0 && <p className="mt-4 text-muted-foreground">Hiện không có cảnh báo thẻ.</p>}
    {notices.length > 0 && <ul className="mt-3 divide-y divide-border">
      {notices.map((notice) => {
        const expired = notice.status === 'EXPIRED'
        return <li key={`${notice.kind}-${notice.id}`} className="flex items-center gap-3 py-3">
          <span aria-hidden="true" className={`grid size-10 shrink-0 place-items-center rounded-xl ${expired ? 'bg-[#fbe7e4] text-[#a1342a]' : 'bg-[#fbf1da] text-[#7a5500]'}`}>
            <ShieldAlert size={18} />
          </span>
          <span className="flex flex-1 flex-col">
            <span className="text-sm font-bold">{notice.kind === 'key' ? 'Khóa ký' : 'PIN'} {expired ? 'đã hết hạn' : 'sắp hết hạn'}</span>
            <span className="text-xs text-muted-foreground">{formatEpochSeconds(notice.expires)}</span>
          </span>
        </li>
      })}
    </ul>}
  </>
}

const dayKey = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Ho_Chi_Minh', year: 'numeric', month: '2-digit', day: '2-digit' })
const dayLabel = new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', day: '2-digit', month: '2-digit' })

function successByDay(jobs: Job[], days: number) {
  const now = Math.floor(Date.now() / 1000)
  const buckets = Array.from({ length: days }, (_, index) => {
    const seconds = now - (days - 1 - index) * DAY
    return { key: dayKey.format(seconds * 1000), label: dayLabel.format(seconds * 1000), value: 0 }
  })
  const byKey = new Map(buckets.map((bucket) => [bucket.key, bucket]))
  for (const job of jobs) {
    if (job.status !== 'SUCCEEDED' || job.finished_at === null) continue
    const bucket = byKey.get(dayKey.format(job.finished_at * 1000))
    if (bucket) bucket.value += 1
  }
  return buckets
}

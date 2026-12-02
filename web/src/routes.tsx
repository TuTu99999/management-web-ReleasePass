import { FrozenBanner } from '@/features/extended/FrozenBanner'
import { ControlPage } from '@/features/extended/ControlPage'
import { ComparisonPage, VerificationPage } from '@/features/extended/EvidencePages'
import { MyQuotaPage, QuotaGrantsPage } from '@/features/extended/QuotaPages'
import { ProfilePage } from '@/features/extended/ProfilePage'
import { UsersPage } from '@/features/admin/UsersPage'
import { ProjectsPage } from '@/features/admin/ProjectsPage'
import { EnvironmentsPage } from '@/features/admin/EnvironmentsPage'
import { CardsPage } from '@/features/admin/CardsPage'
import { AuditPage } from '@/features/admin/AuditPage'
import { InboxPage } from '@/features/handoff/InboxPage'
import type { ComponentType } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, Navigate, Route, Routes, useOutletContext, useParams } from 'react-router-dom'
import { ApiError } from '@/api/client'
import { projectsApi } from '@/api/endpoints/phase-one'
import { canManageUsers, canReadProject, canUseApproverTools, hasAnyProjectRole } from '@/auth/permissions'
import { useSession } from '@/auth/session-context'
import { useMe } from '@/auth/useMe'
import { ErrorBanner } from '@/components/ErrorBanner'
import { WorkspaceLayout, type Workspace } from '@/components/WorkspaceLayout'
import { features } from '@/config/features'
import { DashboardPage } from '@/features/dashboard/DashboardPage'
import { LoginPage } from '@/features/login/LoginPage'
import { LoadingSkeleton } from '@/components/ReadUI'
import { ArtifactsPage } from '@/features/read/ArtifactsPage'
import { RequestsPage } from '@/features/read/RequestsPage'
import { RequestPage } from '@/features/read/RequestPage'
import { DeploymentsPage } from '@/features/read/DeploymentsPage'
import { HistoryPage } from '@/features/read/HistoryPage'
import { MyCardPage } from '@/features/read/MyCardPage'
import { MyReceiptsPage } from '@/features/read/MyReceiptsPage'

function RequireSession() {
  const { signedIn, logout } = useSession()
  const me = useMe()
  if (!signedIn) return <Navigate to="/login" replace />
  if (me.isError) return <main className="mx-auto max-w-lg space-y-3 p-6">
    <ErrorBanner error={me.error} />
    <button type="button" className="min-h-11 rounded-lg border border-border px-3" onClick={() => void logout()}>Đăng xuất</button>
  </main>
  if (!me.data) return <main className="p-6" role="status">Đang tải tài khoản…</main>
  if (!me.data.active) return <Forbidden />
  return <WorkspaceLayout user={me.data} />
}

function Forbidden({ error }: { error?: ApiError } = {}) {
  return <section className="panel">
    <h1 className="text-2xl font-semibold">403 — Không có quyền truy cập</h1>
    <p className="mt-2 text-muted-foreground">Tài khoản của bạn không có quyền xem trang này.</p>
    {error && <div className="mt-4"><ErrorBanner error={error} /></div>}
    <Link className="read-link mt-4" to="/dashboard">Về tổng quan</Link>
  </section>
}

function AdminLanding() {
  const { user } = useOutletContext<Workspace>()
  return canManageUsers(user) ? <section className="panel space-y-2">
    <h1 className="text-2xl font-semibold">Quản trị</h1>
    <p className="text-muted-foreground">Chọn mục quản trị từ thanh điều hướng.</p>
  </section> : <Forbidden />
}

function ProjectPage({ page: Page }: { page: ComponentType<{ projectId: string; projectName?: string; user?: Workspace["user"] }> }) {
  const { id } = useParams()
  const { user, project } = useOutletContext<Workspace>()
  if (!id || !canReadProject(user, id)) return <Forbidden />
  return <Page key={id} projectId={id} projectName={project?.id === id ? project.name : id} user={user} />
}

function RequestRoute() {
  const { id } = useParams()
  const { user, project } = useOutletContext<Workspace>()
  const request = useQuery({
    queryKey: ['release-request', id],
    queryFn: ({ signal }) => projectsApi.request(id ?? '', signal),
    enabled: !!id,
  })
  if ((request.data && !canReadProject(user, request.data.project_id))
    || (request.error instanceof ApiError && request.error.status === 403)) {
    return <Forbidden error={request.error instanceof ApiError ? request.error : undefined} />
  }
  if (request.error) return <ErrorBanner error={request.error} />
  return request.data ? <RequestPage key={request.data.id} request={request.data} user={user} projectName={project?.id === request.data.project_id ? project.name : request.data.project_id} /> : <LoadingSkeleton />
}

function InboxRoute() {
  const { user } = useOutletContext<Workspace>()
  return hasAnyProjectRole(user, 'APPROVER') ? <InboxPage user={user} /> : <Forbidden />
}

function DeploymentRoute() {
  const { project, user } = useOutletContext<Workspace>()
  return <DeploymentsPage project={project} user={user} />
}

function CardRoute() {
  const { user } = useOutletContext<Workspace>()
  return canUseApproverTools(user) ? <MyCardPage userId={user.id} /> : <Forbidden />
}

function ReceiptsRoute() {
  const { user } = useOutletContext<Workspace>()
  return canUseApproverTools(user) ? <MyReceiptsPage /> : <Forbidden />
}

function ProfileRoute() {
  const { user } = useOutletContext<Workspace>()
  return <ProfilePage cardOwner={canUseApproverTools(user)} />
}

function ControlRoute() {
  const { id } = useParams()
  const { user, project } = useOutletContext<Workspace>()
  return id && canManageUsers(user) ? <ControlPage projectId={id} name={project?.id === id ? project.name : undefined} /> : <Forbidden />
}

function EvidenceRoute({ compare }: { compare?: boolean }) {
  const { id } = useParams()
  const enabled = compare ? features.apkCompare : features.verification
  const project = useQuery({ queryKey: ['release-request', id], enabled: enabled && features.releaseFreeze && !!id,
    queryFn: ({ signal }) => projectsApi.request(id!, signal) })
  if (!id) return <Forbidden />
  return <><FrozenBanner projectId={project.data?.project_id} />
    {compare ? <ComparisonPage requestId={id} /> : <VerificationPage requestId={id} />}</>
}

function QuotaRoute() {
  const { user } = useOutletContext<Workspace>()
  return canUseApproverTools(user) ? <MyQuotaPage user={user} /> : <Forbidden />
}

function AdminPage({ page: Page }: { page: ComponentType<Workspace> }) {
  const context = useOutletContext<Workspace>()
  return canManageUsers(context.user) ? <Page {...context} /> : <Forbidden />
}

export function AppRoutes() {
  return <Routes>
    <Route path="/login" element={<LoginPage />} />
    <Route element={<RequireSession />}>
      <Route index element={<Navigate to="/dashboard" replace />} />
      <Route path="/dashboard" element={<DashboardPage />} />
      <Route path="/projects/:id/artifacts" element={<ProjectPage page={ArtifactsPage} />} />
      <Route path="/projects/:id/requests" element={<ProjectPage page={RequestsPage} />} />
      <Route path="/projects/:id/history" element={<ProjectPage page={HistoryPage} />} />
      <Route path="/requests/:id" element={<RequestRoute />} />
      <Route path="/requests/:id/compare" element={<EvidenceRoute compare />} />
      <Route path="/requests/:id/verification" element={<EvidenceRoute />} />
      <Route path="/approvals/inbox" element={<InboxRoute />} />
      <Route path="/deployments" element={<DeploymentRoute />} />
      <Route path="/my-quota" element={<QuotaRoute />} />
      <Route path="/admin/quota-grants" element={<AdminPage page={QuotaGrantsPage} />} />
      <Route path="/my-profile" element={<ProfileRoute />} />
      <Route path="/my-card" element={<CardRoute />} />
      <Route path="/my-receipts" element={<ReceiptsRoute />} />
      <Route path="/admin/projects/:id/release-control" element={<ControlRoute />} />
      <Route path="/admin/users" element={<AdminPage page={UsersPage} />} />
      <Route path="/admin/projects" element={<AdminPage page={ProjectsPage} />} />
      <Route path="/admin/environments" element={<AdminPage page={EnvironmentsPage} />} />
      <Route path="/admin/cards" element={<AdminPage page={CardsPage} />} />
      <Route path="/admin/audit" element={<AdminPage page={AuditPage} />} />
      <Route path="/403" element={<Forbidden />} />
      <Route path="/admin/*" element={<AdminLanding />} />
      <Route path="*" element={<Navigate to="/dashboard" replace />} />
    </Route>
  </Routes>
}

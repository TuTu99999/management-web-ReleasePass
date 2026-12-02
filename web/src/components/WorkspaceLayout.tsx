import { FrozenBanner } from '@/features/extended/FrozenBanner'
import { useQuery } from '@tanstack/react-query'
import { Activity, Archive, ClipboardCheck, FileText, Folder, LayoutDashboard, LogOut, Package, ShieldCheck, User, Users } from 'lucide-react'
import { useState } from 'react'
import { NavLink, Outlet, useLocation, useMatch, useNavigate } from 'react-router-dom'
import { projectsApi } from '@/api/endpoints/phase-one'
import { canReadProject } from '@/auth/permissions'
import { workspaceNavigation, type NavigationLink } from '@/auth/navigation'
import { useSession } from '@/auth/session-context'
import { features } from '@/config/features'
import type { Me, Project, Role } from '@/types/phase-one'
import { ErrorBanner } from './ErrorBanner'
import { MaintenanceBanner } from './MaintenanceBanner'
import { ProjectSwitcher } from './ProjectSwitcher'

export type Workspace = { user: Me; project: Project | undefined }

export function WorkspaceLayout({ user }: { user: Me }) {
  const { logout } = useSession()
  const [signingOut, setSigningOut] = useState(false)
  const projects = useQuery({
    queryKey: ['projects'],
    queryFn: ({ signal }) => projectsApi.list(signal),
  })
  const navigate = useNavigate()
  const location = useLocation()
  const projectRoute = useMatch('/projects/:id/*')
  const adminProjectRoute = useMatch('/admin/projects/:id/*')
  const [selected, select] = useState<string>()
  const allowed = projects.data?.filter((item) => canReadProject(user, item.id))
  const routeProject = projectRoute?.params.id ?? adminProjectRoute?.params.id
  const project = allowed?.find((item) => item.id === routeProject)
    ?? allowed?.find((item) => item.id === selected) ?? allowed?.[0]

  function changeProject(id: string) {
    select(id)
    if (routeProject) navigate(location.pathname.replace(`/${routeProject}/`, `/${id}/`))
  }

  const navigation = workspaceNavigation(user, project?.id, features)

  const roleLabel = describeRole(user, project?.id)

  return (
    <div className="min-h-dvh md:grid md:grid-cols-[16.5rem_minmax(0,1fr)]">
      <a href="#main-content" className="sr-only focus:not-sr-only focus:fixed focus:z-10 focus:bg-white focus:p-3">Đến nội dung chính</a>
      <aside className="flex flex-col gap-6 bg-sidebar px-4 py-5 md:min-h-dvh md:py-6">
        <NavLink to="/dashboard" className="flex min-h-11 items-center gap-3 rounded-xl px-2">
          <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-accent text-accent-foreground">
            <ShieldCheck aria-hidden="true" size={22} />
          </span>
          <span className="flex flex-col gap-0.5">
            <span className="text-base font-extrabold tracking-[0.14em] text-[#f3efe8]">RELEASEPASS</span>
            <span className="text-[10px] font-semibold tracking-[0.2em] text-sidebar-muted">APK RELEASE CONTROL</span>
          </span>
        </NavLink>
        <nav aria-label="Điều hướng chính" className="space-y-5">
          {navigation.map(group => <NavGroup key={group.title} title={group.title} links={group.links} />)}
        </nav>
        <div className="mt-auto hidden rounded-2xl border border-[#2a2824] bg-[#1a1917] p-5 md:block">
          <div aria-hidden="true" className="flex h-20 flex-col justify-between rounded-xl border border-[#34312c] bg-[#23211e] p-3">
            <span className="h-6 w-8 rounded-md bg-accent/90" />
            <span className="flex items-end justify-between font-mono text-xs tracking-[0.12em] text-sidebar-foreground">
              •••• <span className="text-[10px] font-bold tracking-[0.14em] text-sidebar-muted">P-256</span>
            </span>
          </div>
          <p className="mt-4 text-sm font-bold tracking-wide text-[#f3efe8]">Ký bằng thẻ</p>
          <p className="mt-1 text-xs leading-relaxed text-[#9b968d]">Mỗi bản cài cần chữ ký của Approver và chỉ được dùng đúng một lần.</p>
        </div>
      </aside>
      <div className="flex min-w-0 flex-col">
        <header className="flex min-h-18 flex-wrap items-center justify-between gap-3 border-b border-border bg-white px-5 py-3 lg:px-8">
          <ProjectSwitcher projects={allowed} value={project?.id ?? ''} loading={projects.isPending} onChange={changeProject} />
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-3">
              <span aria-hidden="true" className="grid size-11 shrink-0 place-items-center rounded-full bg-primary text-sm font-extrabold text-accent">
                {initials(user.username)}
              </span>
              <span className="flex flex-col">
                <span className="text-sm font-bold">{user.username}</span>
                {roleLabel && <span className="text-xs text-muted-foreground">{roleLabel}</span>}
              </span>
            </div>
            <button type="button" disabled={signingOut} className="read-button"
              onClick={() => { setSigningOut(true); void logout() }}>
              <LogOut aria-hidden="true" size={16} /> Đăng xuất
            </button>
          </div>
        </header>
        <main id="main-content" tabIndex={-1} className="mx-auto w-full max-w-[90rem] flex-1 space-y-5 p-5 lg:px-8 lg:py-7">
          <MaintenanceBanner />
          {(projectRoute || adminProjectRoute || ['/dashboard', '/deployments', '/admin/environments', '/admin/projects'].includes(location.pathname)) && <FrozenBanner projectId={project?.id} />}
          {projects.isError ? <ErrorBanner error={projects.error} /> : projects.isPending
            ? <p role="status">Đang tải dự án…</p>
            : <Outlet context={{ user, project } satisfies Workspace} />}
        </main>
        <footer className="flex flex-wrap justify-between gap-2 px-5 pb-6 text-xs text-muted-foreground lg:px-8">
          <span>© {new Date().getFullYear()} ReleasePass. Hệ thống quản lý phát hành APK.</span>
          <span>Ký bằng thẻ. Cài đúng một lần.</span>
        </footer>
      </div>
    </div>
  )
}

const roleNames: Record<Role, string> = {
  DEVELOPER: 'Developer', APPROVER: 'Approver', OPERATOR: 'Operator', AUDITOR: 'Auditor',
}

function describeRole(user: Me, projectId: string | undefined) {
  const roles = user.memberships.filter((item) => item.project_id === projectId).map((item) => roleNames[item.role])
  return [...(user.is_admin ? ['Quản trị viên'] : []), ...roles].join(' · ')
}

function initials(username: string) {
  const parts = username.split(/[^a-zA-Z0-9]+/).filter(Boolean)
  const letters = parts.length > 1 ? parts[0][0] + parts[1][0] : username.slice(0, 2)
  return letters.toUpperCase()
}

const navigationIcons = { dashboard: LayoutDashboard, profile: User, users: Users, projects: Folder,
  cards: ShieldCheck, deployments: Activity, audit: FileText, quota: ClipboardCheck,
  artifacts: Package, requests: FileText, history: Archive, approvals: ClipboardCheck, receipts: Archive }

function NavGroup({ title, links }: { title: string; links: NavigationLink[] }) {
  return (
    <div>
      {title && <p className="px-3 pb-2 text-[11px] font-bold tracking-[0.08em] text-sidebar-muted uppercase">{title}</p>}
      <ul className="flex flex-wrap gap-1 md:flex-col">
        {links.map(({ to, label, icon }) => {
          const Icon = navigationIcons[icon]
          return <li key={to}>
          <NavLink to={to} end className={({ isActive }) =>
            `flex min-h-11 items-center gap-3 rounded-xl px-3 text-sm transition-colors ${isActive
              ? 'bg-accent font-bold text-accent-foreground'
              : 'font-medium text-sidebar-foreground hover:bg-sidebar-hover hover:text-[#f3efe8]'}`}>
            <Icon aria-hidden="true" size={18} className="shrink-0" /> {label}
          </NavLink>
        </li>})}
      </ul>
    </div>
  )
}

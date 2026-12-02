import type { Me } from '@/types/phase-one'
import { canManageUsers, canReadProject, canUseApproverTools, hasProjectRole } from './permissions'

export type NavigationLink = {
  to: string
  label: string
  icon: 'dashboard' | 'profile' | 'users' | 'projects' | 'cards' | 'deployments' | 'audit' | 'quota' | 'artifacts' | 'requests' | 'history' | 'approvals' | 'receipts'
}
export type NavigationGroup = { title: string; links: NavigationLink[] }

export function workspaceNavigation(user: Me, projectId: string | undefined, flags: { quota: boolean; quotaGrants: boolean }): NavigationGroup[] {
  if (!user.active) return []
  const business: NavigationLink[] = []
  const tracking: NavigationLink[] = []
  if (projectId && canReadProject(user, projectId)) {
    const projectLinks: NavigationLink[] = [
      { to: `/projects/${projectId}/artifacts`, label: 'Kho APK', icon: 'artifacts' },
      { to: `/projects/${projectId}/requests`, label: 'Yêu cầu phát hành', icon: 'requests' },
      { to: '/deployments', label: 'Triển khai', icon: 'deployments' },
      { to: `/projects/${projectId}/history`, label: 'Lịch sử và rollback', icon: 'history' },
    ]
    for (const link of projectLinks) {
      const developerAction = ['artifacts', 'requests', 'history'].includes(link.icon) && hasProjectRole(user, projectId, 'DEVELOPER')
      const operatorAction = link.icon === 'deployments' && hasProjectRole(user, projectId, 'OPERATOR')
      if (developerAction || operatorAction) business.push(link)
      else tracking.push(link)
    }
  }
  if (canUseApproverTools(user)) {
    business.push(
      { to: '/approvals/inbox', label: 'Hàng chờ duyệt', icon: 'approvals' },
      { to: '/my-card', label: 'Thẻ của tôi', icon: 'cards' },
      { to: '/my-receipts', label: 'Biên nhận đã lưu', icon: 'receipts' },
      ...(flags.quota ? [{ to: '/my-quota', label: 'Hạn mức ký', icon: 'quota' } as NavigationLink] : []),
    )
  }
  const admin: NavigationLink[] = canManageUsers(user) ? [
    { to: '/admin/users', label: 'Người dùng', icon: 'users' },
    { to: '/admin/projects', label: 'Dự án và phân quyền', icon: 'projects' },
    { to: '/admin/cards', label: 'Thẻ và chính sách', icon: 'cards' },
    { to: '/admin/environments', label: 'Môi trường và runner', icon: 'deployments' },
    { to: '/admin/audit', label: 'Audit', icon: 'audit' },
    ...(flags.quotaGrants ? [{ to: '/admin/quota-grants', label: 'Cấp hạn mức', icon: 'quota' } as NavigationLink] : []),
  ] : []
  return [
    { title: 'Cá nhân', links: [
      { to: '/dashboard', label: 'Tổng quan', icon: 'dashboard' },
      { to: '/my-profile', label: 'Hồ sơ', icon: 'profile' },
    ] },
    { title: 'Quản trị', links: admin },
    { title: 'Nghiệp vụ theo vai trò', links: business },
    { title: 'Theo dõi hệ thống', links: tracking },
  ].filter(group => group.links.length > 0) as NavigationGroup[]
}

import { describe, expect, it } from 'vitest'
import { accounts, projects } from '@/mocks/seed'
import { canUseApproverTools } from './permissions'
import { workspaceNavigation } from './navigation'

const flags = { quota: true, quotaGrants: true }
const [admin, developer, approver, , operator, auditor, multi, adminApprover] = accounts
const [project, other] = projects
const groups = (user: typeof admin, projectId = project.id) => workspaceNavigation(user, projectId, flags)
const paths = (user: typeof admin, title: string, projectId = project.id) => groups(user, projectId).find(group => group.title === title)?.links.map(link => link.to) ?? []

describe('navigation follows real project roles', () => {
  it('keeps a pure admin in administration and read-only tracking', () => {
    expect(paths(admin, 'Quản trị')).toContain('/admin/quota-grants')
    expect(paths(admin, 'Nghiệp vụ theo vai trò')).toEqual([])
    expect(paths(admin, 'Theo dõi hệ thống')).toContain(`/projects/${project.id}/requests`)
    expect(canUseApproverTools(admin)).toBe(false)
    expect(groups(admin).flatMap(group => group.links).some(link => link.to === '/my-card')).toBe(false)
  })
  it('gives each business role its own tools and keeps the others as tracking', () => {
    expect(paths(developer, 'Nghiệp vụ theo vai trò')).toContain(`/projects/${project.id}/artifacts`)
    expect(paths(developer, 'Theo dõi hệ thống')).toEqual(['/deployments'])
    expect(paths(operator, 'Nghiệp vụ theo vai trò')).toEqual(['/deployments'])
    expect(paths(approver, 'Nghiệp vụ theo vai trò')).toContain('/my-card')
    expect(paths(approver, 'Nghiệp vụ theo vai trò')).toContain('/my-quota')
    expect(paths(auditor, 'Nghiệp vụ theo vai trò')).toEqual([])
    expect(paths(auditor, 'Quản trị')).toEqual([])
    expect(paths(auditor, 'Theo dõi hệ thống')).toHaveLength(4)
  })
  it('honors admin additional roles, cross-project roles and inactive users', () => {
    expect(paths(adminApprover, 'Quản trị')).not.toEqual([])
    expect(paths(adminApprover, 'Nghiệp vụ theo vai trò')).toContain('/my-card')
    expect(paths(adminApprover, 'Nghiệp vụ theo vai trò')).not.toContain(`/projects/${project.id}/artifacts`)
    expect(paths(multi, 'Nghiệp vụ theo vai trò', other.id)).not.toContain(`/projects/${other.id}/artifacts`)
    expect(paths(multi, 'Theo dõi hệ thống', other.id)).toContain(`/projects/${other.id}/artifacts`)
    expect(workspaceNavigation({ ...adminApprover, active: false }, project.id, flags)).toEqual([])
    for (const user of accounts) {
      const all = groups(user).flatMap(group => group.links.map(link => link.to))
      expect(new Set(all).size).toBe(all.length)
    }
  })
})

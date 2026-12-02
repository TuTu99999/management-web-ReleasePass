import type { Approval, Job, Me, ReleaseRequest, Role } from '@/types/phase-one'

type RequestAccess = Pick<ReleaseRequest, 'project_id' | 'requester_id' | 'approver_id' | 'status' | 'approver_ids' | 'approval_round_invalidated'>

export function hasProjectRole(user: Me, projectId: string, role: Role): boolean {
  return user.active && user.memberships.some((item) => item.project_id === projectId && item.role === role)
}

export function hasAnyProjectRole(user: Me, role: Role): boolean {
  return user.active && user.memberships.some((item) => item.role === role)
}

export const canUseApproverTools = (user: Me) => hasAnyProjectRole(user, 'APPROVER')

export const canReadProject = (user: Me, projectId: string) =>
  user.active && (user.is_admin || user.memberships.some((item) => item.project_id === projectId))
export const canUploadArtifact = (user: Me, projectId: string) => hasProjectRole(user, projectId, 'DEVELOPER')
export const canCreateRequest = canUploadArtifact
export const canCreateRollback = canUploadArtifact
export const canExportHistory = canReadProject

const ownsDeveloperRequest = (user: Me, request: RequestAccess) =>
  request.requester_id === user.id && canCreateRequest(user, request.project_id)
export const canEditDraft = (user: Me, request: RequestAccess) =>
  ownsDeveloperRequest(user, request) && request.status === 'DRAFT'
export const canSubmit = canEditDraft
export const canWithdraw = (user: Me, request: RequestAccess) =>
  ownsDeveloperRequest(user, request) && ['DRAFT', 'PENDING_APPROVAL'].includes(request.status)
export const canResubmit = (user: Me, request: RequestAccess, hasEffectiveApproval: boolean) =>
  ownsDeveloperRequest(user, request) && (request.status === 'APPROVED' || request.approval_round_invalidated === true) && !hasEffectiveApproval

export const isEligibleApprover = (user: Me, request: RequestAccess) =>
  user.id !== request.requester_id && hasProjectRole(user, request.project_id, 'APPROVER')
export const isAssignedApprover = (user: Me, request: RequestAccess) =>
  request.approver_ids ? request.approver_ids.includes(user.id) : user.id === request.approver_id
export const canReject = (user: Me, request: RequestAccess) =>
  isEligibleApprover(user, request) && isAssignedApprover(user, request) && !request.approval_round_invalidated
  && ['PENDING_APPROVAL', 'PARTIALLY_APPROVED'].includes(request.status)
export const canSign = canReject
export const canCancelApproval = (
  user: Me, request: RequestAccess, approval: Pick<Approval, 'status'> & { approver_id: string },
) => isEligibleApprover(user, request) && isAssignedApprover(user, request)
  && approval.approver_id === user.id && approval.status === 'ISSUED'

export const canPrepare = (user: Me, projectId: string, approval: Pick<Approval, 'status' | 'effective'>) =>
  hasProjectRole(user, projectId, 'OPERATOR') && approval.status === 'ISSUED' && approval.effective
export const canRunDeployment = (user: Me, projectId: string, job: Pick<Job, 'status' | 'prepared_by'>) =>
  hasProjectRole(user, projectId, 'OPERATOR') && job.prepared_by === user.id
  && ['PREPARED', 'STARTED', 'UNKNOWN'].includes(job.status)

export const canManageUsers = (user: Me) => user.active && user.is_admin
export const canManageProjects = canManageUsers
export const canManageEnvironment = canManageUsers
export const canManageCards = canManageUsers
export const canReadAudit = canManageUsers
export const canManageAccountState = (user: Me, targetId: string, active: boolean) =>
  canManageUsers(user) && (active || targetId !== user.id)
export const canReadCard = (user: Me, ownerId: string) =>
  user.active && (user.id === ownerId || canManageCards(user))
export const canEmergencyRevoke = (user: Me, approval: Pick<Approval, 'status'>) =>
  canManageUsers(user) && approval.status === 'ISSUED'
export const canMarkUnknown = (user: Me, job: Pick<Job, 'status'>) =>
  canManageUsers(user) && ['STARTED', 'UNKNOWN'].includes(job.status)

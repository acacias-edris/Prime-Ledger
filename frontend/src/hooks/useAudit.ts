import { useQuery } from '@tanstack/react-query'
import {
  auditApi,
  type AuditActionType,
  type AuditEntityType,
} from '../lib/api'

export const AUDIT_KEYS = {
  all: ['audit-logs'] as const,
  list: (params?: {
    entity_type?: AuditEntityType
    action_type?: AuditActionType
    from_date?: string
    to_date?: string
    search?: string
    limit?: number
    offset?: number
  }) => [...AUDIT_KEYS.all, 'list', params ?? {}] as const,
  entity: (entityType: AuditEntityType | null, entityId: number | null) =>
    [...AUDIT_KEYS.all, 'entity', entityType, entityId] as const,
  verifyChain: () => [...AUDIT_KEYS.all, 'verify-chain'] as const,
}

export function useAuditLogs(params?: {
  entity_type?: AuditEntityType
  action_type?: AuditActionType
  from_date?: string
  to_date?: string
  search?: string
  limit?: number
  offset?: number
}) {
  return useQuery({
    queryKey: AUDIT_KEYS.list(params),
    queryFn: () => auditApi.listAuditLogs(params),
  })
}

export function useEntityEditLog(
  entityType: AuditEntityType | null,
  entityId: number | null,
  enabled = true,
) {
  return useQuery({
    queryKey: AUDIT_KEYS.entity(entityType, entityId),
    queryFn: () => auditApi.getEntityAuditLog(entityType!, entityId!),
    enabled: enabled && entityType !== null && entityId !== null,
  })
}

export function useVerifyAuditChain(enabled = true) {
  return useQuery({
    queryKey: AUDIT_KEYS.verifyChain(),
    queryFn: () => auditApi.verifyChain(),
    enabled,
  })
}

import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import type { components } from '../../api/schema'

export type MyOrg = components['schemas']['MyOrgOut']
export type Role = MyOrg['role']

/** Roles that may reserve, cancel, pick up and request returns (BR-ACCESS-01). */
export const CAN_BORROW: readonly Role[] = ['owner', 'admin', 'editor']

/** Every active org the user belongs to: personal first, then groups, then providers. */
export function useMyOrgs() {
  return useQuery({
    queryKey: ['orgs', 'mine'],
    queryFn: ({ signal }) => api.get<MyOrg[]>('/orgs/mine', { signal }),
    staleTime: 60_000,
  })
}

export function roleLabel(role: Role): string {
  return (
    {
      owner: 'Owner',
      admin: 'Admin',
      editor: 'Editor',
      viewer: 'Viewer (read only)',
      provider_admin: 'Provider Admin',
      provider_operator: 'Operator',
    } satisfies Record<Role, string>
  )[role]
}

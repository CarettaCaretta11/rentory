import { Link } from 'react-router'
import { useActiveOrg, useSelectedProvider } from './orgScope'
import { roleLabel } from './useMyOrgs'

/** "Provider: X" - which provider's catalog is being browsed. Chosen in the directory. */
export function ProviderSelector() {
  const { provider } = useSelectedProvider()
  return (
    <Link to="/providers" className="pill" title="Change provider">
      Provider: {provider ? provider.name : 'choose…'}
    </Link>
  )
}

/** "Acting as" - the active borrower org. A separate control from the provider (UI-GENERAL-04). */
export function ActiveOrgSelector() {
  const { activeOrg, borrowerOrgs, switchOrg, isPending } = useActiveOrg()
  if (isPending || !activeOrg) return <span className="pill">Acting as: …</span>

  const activeName = activeOrg.org.kind === 'personal' ? 'Myself (personal)' : activeOrg.org.name
  return (
    <label className="pill context-acting-as">
      Acting as{' '}
      <strong className="context-active-name" aria-hidden="true">
        {activeName} ({roleLabel(activeOrg.role)})
      </strong>
      <select
        className="pill-select"
        value={activeOrg.org.id}
        onChange={(e) => switchOrg(Number(e.target.value))}
      >
        {borrowerOrgs.map((m) => (
          <option key={m.org.id} value={m.org.id}>
            {m.org.kind === 'personal' ? 'Myself (personal)' : m.org.name} · {roleLabel(m.role)}
          </option>
        ))}
      </select>
    </label>
  )
}

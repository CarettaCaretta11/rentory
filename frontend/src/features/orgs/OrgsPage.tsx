import { ApplyForOrgForm, MyApplications } from './ApplicationsSection'
import { CloseGroupSection, InvitationsForMe, MembersSection } from './MembersSection'
import { OwnershipOffersForMe } from './OwnershipSection'
import { useActiveOrg } from './orgScope'
import { roleLabel, type MyOrg } from './useMyOrgs'

export default function OrgsPage() {
  const { activeOrg, borrowerOrgs, providerMemberships, switchOrg, isPending } = useActiveOrg()
  if (isPending) return <p>Loading…</p>

  const row = (m: MyOrg, switchable: boolean) => (
    <li key={m.org.id} className="card org-card">
      <strong>{m.org.kind === 'personal' ? 'Myself (personal)' : m.org.name}</strong>
      <span className="muted">as {roleLabel(m.role)}</span>
      {switchable &&
        (m.org.id === activeOrg?.org.id ? (
          <span className="badge badge-active">Active</span>
        ) : (
          <button className="link" onClick={() => switchOrg(m.org.id)}>
            Switch to this org
          </button>
        ))}
    </li>
  )

  return (
    <div>
      <h1>Organizations</h1>
      <InvitationsForMe />
      <OwnershipOffersForMe />
      <h2>Borrowing as</h2>
      <ul className="list org-cards">{borrowerOrgs.map((m) => row(m, true))}</ul>
      {providerMemberships.length > 0 && (
        <>
          <h2>Provider staff</h2>
          <ul className="list org-cards">{providerMemberships.map((m) => row(m, false))}</ul>
        </>
      )}
      <MembersSection />
      <CloseGroupSection />
      <MyApplications />
      <ApplyForOrgForm />
    </div>
  )
}

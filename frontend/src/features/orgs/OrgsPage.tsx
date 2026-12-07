import { ApplyForOrgForm, MyApplications } from './ApplicationsSection'
import { CloseGroupSection, InvitationsForMe, MembersSection } from './MembersSection'
import { OwnershipOffersForMe } from './OwnershipSection'
import { useActiveOrg } from './orgScope'
import { roleLabel, type MyOrg } from './useMyOrgs'

export default function OrgsPage() {
  const { activeOrg, borrowerOrgs, providerMemberships, switchOrg, isPending } = useActiveOrg()
  if (isPending) return <p>Loading…</p>

  const row = (m: MyOrg, switchable: boolean) => (
    <li key={m.org.id} className="card">
      <strong>{m.org.kind === 'personal' ? 'Myself (personal)' : m.org.name}</strong>
      <span className="badge">{roleLabel(m.role)}</span>
      {switchable &&
        (m.org.id === activeOrg?.org.id ? (
          <span className="badge">Active</span>
        ) : (
          <button className="link" style={{ marginLeft: 8 }} onClick={() => switchOrg(m.org.id)}>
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
      <ul className="list">{borrowerOrgs.map((m) => row(m, true))}</ul>
      {providerMemberships.length > 0 && (
        <>
          <h2>Provider staff</h2>
          <ul className="list">{providerMemberships.map((m) => row(m, false))}</ul>
        </>
      )}
      <MembersSection />
      <CloseGroupSection />
      <MyApplications />
      <ApplyForOrgForm />
    </div>
  )
}

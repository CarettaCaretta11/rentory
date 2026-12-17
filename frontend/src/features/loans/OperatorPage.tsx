import { Link, useSearchParams } from 'react-router'
import type { components } from '../../api/schema'
import { usePolling } from '../../api/usePolling'
import { useActiveOrg } from '../orgs'
import { formatKst } from '../orgs/applications'
import { isTwoFactorRequired } from '../orgs/providerSettings'
import { TwoFactorRequired } from '../orgs/TwoFactorRequired'
import ReservationImpactNotice from '../reservations/ReservationImpactNotice'
import ReservationStatusPill from '../reservations/ReservationStatusPill'
import '../reservations/BorrowerReservations.css'
import './OperatorImpactActions.css'

/**
 * M6: the operator task list (MAIL-EVENT-03, UI-OPERATOR-01). Polls every 30 s (INT-COMM-06);
 * every row opens that reservation's operator page. Owner: Minh.
 */

type Tasks = components['schemas']['OperatorTasks']

const SECTIONS: [Exclude<keyof Tasks, 'impacts'>, string, string][] = [
  ['reviews', 'Pending reviews', 'Decide by'],
  ['pickups', "Today's pickups", 'Starts'],
  ['online_returns', 'Awaiting online confirmation', 'Sent'],
  ['inspections', 'Awaiting inspection', 'Collected'],
  ['overdue', 'Overdue', 'Was due'],
  ['extensions', 'Extension requests', 'Decide by'],
]

const row = { display: 'block', color: 'inherit', textDecoration: 'none' } as const

function TaskList({ providerId }: { providerId: number }) {
  const tasks = usePolling<Tasks>(
    ['provider', providerId, 'tasks'],
    `/providers/${providerId}/tasks`,
  )
  if (tasks.isPending) return <p>Loading…</p>
  if (tasks.isError) {
    return isTwoFactorRequired(tasks.error) ? (
      <TwoFactorRequired />
    ) : (
      <p className="error">Couldn't load the tasks. Please refresh.</p>
    )
  }

  const impacts = tasks.data.impacts
  const sections = SECTIONS.map(([key, title, when]) => {
    const rows = tasks.data[key]
    return (
      <section key={key} className={`card operator-task${rows.length ? '' : ' is-empty'}`}>
        <h2>
          {title} <span className="operator-count">{rows.length}</span>
        </h2>
        {rows.length === 0 ? (
          <p className="muted">Nothing here.</p>
        ) : (
          <ul className="list">
            {rows.map((t) => (
              <li key={t.reservation_id}>
                <Link
                  className="card"
                  style={row}
                  to={`/operator/${providerId}/reservations/${t.reservation_id}`}
                >
                  <strong>{t.number}</strong> · {t.borrower}
                  <br />
                  {t.units} x {t.item_name}
                  <br />
                  <span className={t.late ? 'error' : 'muted'}>
                    {when} {formatKst(t.at)} KST
                    {t.late && key !== 'overdue' && ' · waiting over 24 h'}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>
    )
  })
  return (
    <>
      <section>
        <h2>Affected reservations ({impacts.length})</h2>
        {impacts.length === 0 ? (
          <p className="muted">No affected reservations.</p>
        ) : (
          <ul className="list">
            {impacts.map((task) => (
              <li key={task.reservation_id}>
                <Link
                  className="card operator-impact-card"
                  to={`/operator/${providerId}/reservations/${task.reservation_id}`}
                >
                  <div className="operator-impact-heading">
                    <strong>{task.reservation_number}</strong>
                    <ReservationStatusPill status={task.status} />
                  </div>
                  <p>
                    {task.item_name} · {task.quantity} {task.quantity === 1 ? 'unit' : 'units'}
                  </p>
                  <p className="muted">
                    Pickup deadline{' '}
                    <time dateTime={task.pickup_deadline}>
                      {formatKst(task.pickup_deadline)} KST
                    </time>
                  </p>
                  <ReservationImpactNotice
                    warning={task.warning}
                    startAt={task.start_at}
                    endAt={task.end_at}
                  />
                  <span className="operator-impact-link">
                    Review reservation <span aria-hidden="true">›</span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>
      {sections}
    </>
  )
}

export default function OperatorPage() {
  const { providerMemberships, isPending } = useActiveOrg()
  const [params, setParams] = useSearchParams()
  const requested = Number(params.get('provider'))
  const provider =
    providerMemberships.find((membership) => membership.org.id === requested) ??
    providerMemberships[0]

  if (isPending) return <div>Loading…</div>
  if (!provider) {
    return (
      <div>
        <h1>Operator tasks</h1>
        <p className="muted">You're not an operator of any provider.</p>
      </div>
    )
  }
  const providerId = provider.org.id
  return (
    <div className="operator-page">
      <header className="operator-heading">
        <div>
          <h1>Operator tasks</h1>
          <p className="operator-provider-name muted">{provider.org.name}</p>
        </div>
        <Link className="text-button" to={`/operator/${providerId}/history`}>
          All reservations
        </Link>
      </header>
      {providerMemberships.length > 1 && (
        <label>
          Provider{' '}
          <select value={providerId} onChange={(e) => setParams({ provider: e.target.value })}>
            {providerMemberships.map((m) => (
              <option key={m.org.id} value={m.org.id}>
                {m.org.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="operator-tasks">
        <TaskList key={providerId} providerId={providerId} />
      </div>
    </div>
  )
}

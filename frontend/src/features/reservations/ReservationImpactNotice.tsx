import type { components } from '../../api/schema'
import { formatKst } from '../orgs/applications'
import './ReservationImpactNotice.css'

type Warning = components['schemas']['ImpactWarning']

const titles: Record<Warning['kind'], string> = {
  delayed: 'Pickup delayed',
  non_fulfillment: 'Cannot fulfill as assigned',
  readiness_unconfirmed: 'Pickup readiness unconfirmed',
}

const explanations: Record<Warning['reasons'][number], string> = {
  pickup_closure: 'The counter is closed on the pickup date.',
  return_closure: 'The counter is closed on the return date.',
  asset_unavailable: 'One or more assigned units are unavailable.',
  overdue: 'One or more assigned units are overdue.',
  awaiting_inspection: 'One or more assigned units are awaiting inspection.',
  relending_buffer: 'One or more units will not be ready by the scheduled pickup.',
  assignment_conflict: 'The current assignments cannot cover the full booking.',
}

const kstDate = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul', dateStyle: 'short' })

export default function ReservationImpactNotice({
  warning,
  startAt,
  endAt,
  borrower = false,
}: {
  warning: Warning
  startAt: string
  endAt: string
  borrower?: boolean
}) {
  const sameClosure =
    warning.reasons.includes('pickup_closure') &&
    warning.reasons.includes('return_closure') &&
    kstDate.format(new Date(startAt)) === kstDate.format(new Date(endAt))
  return (
    <div className="reservation-impact-notice" data-kind={warning.kind}>
      <svg
        aria-hidden="true"
        viewBox="0 0 24 24"
        width="20"
        height="20"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
      >
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7.5v5m0 3h.01" />
      </svg>
      <div>
        <strong>{titles[warning.kind]}</strong>
        <ul>
          {sameClosure && <li>The counter is closed on the scheduled pickup and return date.</li>}
          {warning.reasons
            .filter(
              (reason) => !sameClosure || !['pickup_closure', 'return_closure'].includes(reason),
            )
            .map((reason) => (
              <li key={reason}>{explanations[reason]}</li>
            ))}
        </ul>
        {warning.earliest_handover_at && (
          <p>
            Earliest estimated pickup{' '}
            <time dateTime={warning.earliest_handover_at}>
              {formatKst(warning.earliest_handover_at)} KST
            </time>
          </p>
        )}
        {borrower && (
          <p>
            Your reservation remains in its current status. The provider may need to resolve this
            issue.
          </p>
        )}
      </div>
    </div>
  )
}

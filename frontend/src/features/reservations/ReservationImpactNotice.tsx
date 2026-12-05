import type { components } from '../../api/schema'
import { formatKst } from '../orgs/applications'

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

export default function ReservationImpactNotice({ warning }: { warning: Warning }) {
  return (
    <div>
      <strong>{titles[warning.kind]}</strong>
      <ul>
        {warning.reasons.map((reason) => (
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
    </div>
  )
}

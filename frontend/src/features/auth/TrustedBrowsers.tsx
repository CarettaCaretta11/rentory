import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { ReauthCancelled, withReauth } from './reauth'

/**
 * Browsers the user chose to remember at login (D7: AUTH-SESSION-08, SEC-POLICY-15).
 * Owner: Dat. Forgetting one asks for the password again and logs that browser out.
 */

// Mirrors TrustedDeviceOut in backend/app/auth/schemas.py. Kept here instead of regenerating
// schema.d.ts so this PR does not conflict with the other open frontend PRs.
type TrustedBrowser = { id: number; created_at: string; expires_at: string; current: boolean }

const DAY = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium' })
const day = (iso: string) => DAY.format(new Date(iso))

export default function TrustedBrowsers() {
  const qc = useQueryClient()
  const browsers = useQuery({
    queryKey: ['trusted-devices'],
    queryFn: () => api.get<TrustedBrowser[]>('/auth/trusted-devices'),
  })
  const forget = useMutation({
    mutationFn: (id: number) =>
      withReauth('auth.device.revoke', id, () => api.delete(`/auth/trusted-devices/${id}`)),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ['trusted-devices'] })
      void qc.invalidateQueries({ queryKey: ['sessions'] })
      void qc.invalidateQueries({ queryKey: ['me'] }) // forgetting this browser logs it out
    },
  })
  const failed = forget.isError && !(forget.error instanceof ReauthCancelled)

  return (
    <section className="card">
      <h2>Remembered browsers</h2>
      <p className="muted">
        A remembered browser logs in with your password alone, without the emailed code, for 90
        days.
      </p>
      {browsers.isPending && <p className="muted">Loading…</p>}
      {browsers.isError && (
        <p className="error" role="alert">
          Could not load your remembered browsers.
        </p>
      )}
      {failed && (
        <p className="error" role="alert">
          That browser could not be forgotten. Please try again.
        </p>
      )}
      {browsers.data?.length === 0 && (
        <p>
          None. To remember one, tick &quot;Remember this browser&quot; when you enter the emailed
          code at login.
        </p>
      )}
      <ul className="list">
        {browsers.data?.map((b) => (
          <li key={b.id}>
            <div>
              Remembered {day(b.created_at)}
              {b.current && <span className="badge">This browser</span>}
              <br />
              <span className="muted">Asks for a code again after {day(b.expires_at)}</span>
            </div>
            <div className="actions">
              <button onClick={() => forget.mutate(b.id)} disabled={forget.isPending}>
                Forget
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}

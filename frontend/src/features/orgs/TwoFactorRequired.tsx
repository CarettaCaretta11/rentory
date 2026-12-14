import { Link } from 'react-router'

/**
 * Shown instead of a provider page when the provider requires two-factor authentication for
 * its staff (S6) and this account has none: the backend answers 403 on every provider route.
 */

export function TwoFactorRequired() {
  return (
    <div className="card" role="alert">
      <h2>Two-factor authentication needed</h2>
      <p>
        This provider requires two-factor authentication for its staff. Turn it on in your{' '}
        <Link to="/profile">profile</Link>, then come back here.
      </p>
    </div>
  )
}

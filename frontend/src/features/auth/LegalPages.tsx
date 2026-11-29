import type { ReactNode } from 'react'
import { Link } from 'react-router'

/**
 * Terms of Service and Privacy Policy (DOC-04, client QA #5). Public: readable without login.
 * Owner: Dat for the pages, Kamran for the wording. The text below is a DRAFT until Kamran
 * confirms it. When the wording changes, also bump TERMS_VERSION in backend/app/auth/service.py.
 */
const VERSION = '2026-11-24'

function LegalPage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="page narrow legal">
      <h1>{title}</h1>
      <p className="muted">Version {VERSION} · Rentory is a KAIST CS350 course project.</p>
      {children}
      <p className="muted">
        <Link to="/terms">Terms of Service</Link> · <Link to="/privacy">Privacy Policy</Link> ·{' '}
        <Link to="/signup">Sign up</Link> · <Link to="/login">Log in</Link>
      </p>
    </div>
  )
}

export function TermsPage() {
  return (
    <LegalPage title="Terms of Service">
      <h2>Who can use Rentory</h2>
      <p>
        Rentory lets KAIST members reserve and borrow items from organizations on campus. You need a
        KAIST email address (@kaist.ac.kr) to sign up, and you are responsible for what happens
        under your account.
      </p>
      <h2>Borrowing and returning</h2>
      <p>
        Each organization sets its own lending rules. When you reserve an item you agree to pick it
        up, look after it and return it on time under those rules.
      </p>
      <h2>Return photos</h2>
      <p>
        When an item is returned, a photo of it is taken and stored with the loan record. By using
        Rentory you agree to this photo being collected and shown to the organization that lent the
        item.
      </p>
      <h2>What other students can see</h2>
      <p>
        By using Rentory you agree that your name, your organizations and the status of your
        reservations are visible to other students who use the service, for example the members of
        an organization you borrow from.
      </p>
      <h2>Course project</h2>
      <p>
        Rentory is built for a course and is provided as is. It will not be maintained after the
        course ends, and the service and its data may be removed at that time.
      </p>
    </LegalPage>
  )
}

export function PrivacyPage() {
  return (
    <LegalPage title="Privacy Policy">
      <h2>What we collect</h2>
      <ul>
        <li>Your KAIST email address, name and student ID, given at sign-up.</li>
        <li>Your password, stored only as a one-way hash. Nobody can read it.</li>
        <li>Your organizations, reservations and loans.</li>
        <li>Photos of items taken when they are returned.</li>
        <li>The date you accepted these terms, and which version.</li>
      </ul>
      <h2>Who can see it</h2>
      <p>
        Other students who use Rentory can see your name, your organizations and the status of your
        reservations. Return photos are shown to the organization that lent the item. Your email
        address is used to send you sign-in codes and notifications about your loans.
      </p>
      <h2>How long we keep it</h2>
      <p>
        Rentory is a course project and is not maintained after the course ends. Data is kept only
        for the duration of the course and its demo.
      </p>
      <h2>Contact</h2>
      <p>Questions about your data: ask the CS350 Team 5 members.</p>
    </LegalPage>
  )
}

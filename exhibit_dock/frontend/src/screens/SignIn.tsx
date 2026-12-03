import { LogIn, Scale } from 'lucide-react';

const REASONS: Record<string, string> = {
  no_access: 'This account does not have access to Exhibit Dock. Ask the person who runs it to add your address.',
  failed: 'Sign-in did not complete. Try again.',
};

/** One button to the platform sign-in. No password field: the sign-in page is the door's. */
export function SignIn({ reason, next }: { reason: string; next: string }) {
  const target = `/auth/door/start?next=${encodeURIComponent(next || '/')}`;
  return (
    <main id="main" className="ed-signin">
      <section className="ux-card ed-signin__card">
        <Scale aria-hidden="true" className="ed-signin__mark" />
        <h1>Exhibit Dock</h1>
        <p className="ed-muted">Collect mail evidence, review it, and build a Bates-ready folder for counsel.</p>
        {REASONS[reason] ? (
          <p role="alert" className="ed-alert">
            {REASONS[reason]}
          </p>
        ) : null}
        <a className="ux-btn ux-btn--primary" href={target}>
          <LogIn aria-hidden="true" />
          Sign in
        </a>
      </section>
    </main>
  );
}

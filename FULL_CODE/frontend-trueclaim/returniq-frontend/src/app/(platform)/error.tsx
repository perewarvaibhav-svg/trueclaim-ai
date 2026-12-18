"use client";

export default function WorkspaceError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <section className="workspace-error" role="alert">
      <span className="error-mark">!</span>
      <h1>This workspace couldn’t be displayed</h1>
      <p>No data has been changed. Try rendering the page again.</p>
      <button className="primary-button" type="button" onClick={reset}>Try again</button>
    </section>
  );
}

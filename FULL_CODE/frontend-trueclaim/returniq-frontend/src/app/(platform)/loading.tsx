export default function Loading() {
  return (
    <div className="workspace-loading" aria-label="Loading workspace">
      <div className="skeleton skeleton-title" />
      <div className="skeleton skeleton-copy" />
      <div className="skeleton-grid"><div className="skeleton" /><div className="skeleton" /><div className="skeleton" /></div>
      <div className="skeleton skeleton-panel" />
    </div>
  );
}

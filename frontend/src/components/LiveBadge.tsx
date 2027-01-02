export function LiveBadge({ live }: { live: boolean }) {
  return (
    <span className={`live-badge ${live ? 'on' : 'off'}`} title="Updates stream from the server (SSE)">
      {live ? 'Live' : 'Connecting…'}
    </span>
  )
}

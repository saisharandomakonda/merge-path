// Compact "2h ago" style timestamps for the mobile Pulse dashboard.

const MINUTE = 60;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** Short relative age, e.g. "just now", "4m ago", "2h ago", "3d ago". */
export function relativeTime(value: string | null | undefined, now: Date = new Date()): string {
  if (!value) return "—";
  const then = new Date(value);
  const stamp = then.getTime();
  if (Number.isNaN(stamp)) return "—";

  const seconds = Math.round((now.getTime() - stamp) / 1000);
  if (seconds < 0) return "just now";
  if (seconds < 45) return "just now";
  if (seconds < HOUR) return `${Math.round(seconds / MINUTE)}m ago`;
  if (seconds < DAY) return `${Math.round(seconds / HOUR)}h ago`;
  if (seconds < 7 * DAY) return `${Math.round(seconds / DAY)}d ago`;
  return then.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

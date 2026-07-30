export function formatRange(startMs: number | null, endMs: number | null): string {
  if (startMs === null && endMs === null) {
    return "section";
  }
  return `${formatMs(startMs)}-${formatMs(endMs)}`;
}

function formatMs(value: number | null): string {
  if (value === null || value < 0) {
    return "?";
  }
  const totalSeconds = Math.floor(value / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${seconds.toString().padStart(2, "0")}`;
}

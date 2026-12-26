/** Under a chart whose line steps down on the day that river barges were left out. */
export default function BargesHiddenNote({ from }: { from: string | null | undefined }) {
  if (!from) return null;
  const day = new Date(from).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  return (
    <p data-testid="barges-hidden-note" style={{ margin: "8px 0 0", fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>
      Dotted line, {day}: from here river barges are left out, so a step down is not news.
    </p>
  );
}

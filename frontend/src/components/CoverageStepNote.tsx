/** Under a chart with dotted lines on the days that our reception changed. */
export default function CoverageStepNote({ isShown }: { isShown: boolean }) {
  if (!isShown) return null;
  return (
    <p data-testid="coverage-step-note" style={{ margin: "8px 0 0", fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>
      Dotted line: on this day we heard far more or fewer ships than before, so a jump is not news.
    </p>
  );
}

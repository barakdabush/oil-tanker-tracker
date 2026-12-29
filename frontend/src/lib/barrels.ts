/** Barrels in millions or billions, such as "917M". Rounded the same way on every screen. */
export function formatBarrelsShort(barrels: number): string {
  if (barrels >= 1e9) return `${(barrels / 1e9).toFixed(2)}B`;
  return `${Math.round(barrels / 1e6).toLocaleString()}M`;
}

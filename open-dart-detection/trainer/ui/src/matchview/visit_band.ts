/**
 * One band for a visit. The same answer as `trainer/visit_band.py` `visit_band`.
 *
 * Counting stays "N or more". This is the moment: "180", "140", "100", or null.
 * `busted`, `checkout` and `points` are that function's keyword arguments.
 * The hosted overlay cannot import `trainer/ui/src/lib` (its tsc root is its own
 * `src/`, and the only open modules it compiles are copied from this directory).
*/
export function visitBand(
  total: unknown,
  darts: unknown,
  opts: { busted?: boolean; checkout?: boolean; points?: boolean } = {},
): "180" | "140" | "100" | null {
  const busted = opts.busted ?? false;
  const checkout = opts.checkout ?? false;
  const points = opts.points ?? true;
  if (!points || checkout || busted || darts !== 3) return null;
  if (typeof total !== "number" || !Number.isInteger(total)) return null;
  if (total === 180) return "180";
  if (total >= 140 && total < 180) return "140";
  if (total >= 100 && total < 140) return "100";
  return null;
}

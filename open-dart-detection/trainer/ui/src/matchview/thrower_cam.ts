/**
 * The thrower's own camera before their first dart — the ONE gate for every
 * page that shows it: the hosted board page, where the thrower is the opponent
 * (trainer `lib/online/opp_cam.ts`), and a hosted watch page, where it is whoever throws
 * ("front cam, dart 1, dart 2, dart 3; front cam player 2, dart 1, dart 2, dart 3").
 * Pure state: no DOM, no transport.
 *
 * Wanted iff a visit is standing whose camera this page shows (`visit` is not null — the host's key
 * for it, e.g. seat and leg), none of its darts is in yet — neither in the record nor as a
 * close-up that outran it — and the viewer has not tapped it away during this visit. A tap holds
 * until the NEXT visit (another key): a first dart taken back is the same visit, and stays away.
*/
export type ThrowerCam = {
  /** `visit`: the standing visit's key, null = no camera visit now (my own turn, the bull-off,
   *  no match). `darts`: its darts in the record.*/
  onVisit(visit: string | null, darts: number): void;
  /** `cropTiles`: the thrower's close-ups of this visit already shown (they beat the record).*/
  wanted(cropTiles?: number): boolean;
  /** The viewer tapped it away: the board until the next visit.*/
  dismiss(): void;
  /** The viewer tapped the board again: the camera back (the watch page's tap toggles).*/
  restore(): void;
  dismissed(): boolean;
};

export function createThrowerCam(): ThrowerCam {
  let visit: string | null = null;
  let darts = 0;
  let away = false;
  return {
    onVisit(v, n) {
      if (v !== visit) away = false;
      visit = v;
      darts = v === null ? 0 : Math.max(0, n | 0);
    },
    wanted: (cropTiles = 0) => visit !== null && darts === 0 && cropTiles === 0 && !away,
    dismiss() { if (visit !== null) away = true; },
    restore() { away = false; },
    dismissed: () => away,
  };
}

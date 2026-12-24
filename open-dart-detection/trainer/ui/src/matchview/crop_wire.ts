/**
 * The attributes of a `board.still/dart.crop` byte stream, parsed once for every page that
 * reads one (the trainer's relay boot, the hosted watch page). Pure: no DOM, no SDK.
 * Attributes arrive as strings from another device — nothing here trusts them.
*/

/** A byte-stream attribute as a number; NaN when absent ('' must not read as 0).*/
export function attrNum(v: unknown): number {
  return v === undefined || v === null || v === "" ? Number.NaN : Number(v);
}

export type CropAttrs = {
  /** `match_id:visit_no` of the throwing board ("" when absent).*/
  visit: string;
  /** Dart index within the visit; NaN when absent.*/
  idx: number;
  /** The throwing seat, or null when absent / not an integer.*/
  seat: number | null;
  tHoldMs?: number;
  tSentMs?: number;
  score?: string;
  /** Bull-off round this dart belongs to, or null when it is a leg dart. NaN-valued attributes
   *  are kept as NaN (present but unreadable) so a caller can still tell "bull stream".*/
  bull: number | null;
};

export function parseCropAttrs(a: Record<string, unknown> | null | undefined): CropAttrs {
  const r = a || {};
  const seat = attrNum(r.seat), tHold = attrNum(r.t_hold_ms), tSent = attrNum(r.t_sent_ms);
  return {
    visit: String(r.visit || ""),
    idx: attrNum(r.idx),
    seat: Number.isInteger(seat) ? seat : null,
    tHoldMs: Number.isFinite(tHold) ? tHold : undefined,
    tSentMs: Number.isFinite(tSent) ? tSent : undefined,
    score: typeof r.score === "string" ? r.score : undefined,
    bull: r.bull === undefined ? null : attrNum(r.bull),
  };
}

/** Split a `match_id:visit_no` key; null unless the number is a non-negative integer.*/
export function splitVisitKey(key: string): { matchId: string; visitNo: number } | null {
  const i = key.lastIndexOf(":");
  if (i <= 0) return null;
  const n = Number(key.slice(i + 1));
  if (!Number.isInteger(n) || n < 0 || key.slice(i + 1) === "") return null;
  return { matchId: key.slice(0, i), visitNo: n };
}

export function visitKey(matchId: string, visitNo: number): string {
  return `${matchId}:${visitNo}`;
}

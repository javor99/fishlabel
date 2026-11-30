/** Handle geometry shared by hit-testing and drawing. Values are fractions of the box size. */
export const HANDLES = { nw: [0, 0], n: [.5, 0], ne: [1, 0], e: [1, .5], se: [1, 1], s: [.5, 1], sw: [0, 1], w: [0, .5] };
export const HANDLE_CURSORS = { nw: "nwse-resize", se: "nwse-resize", ne: "nesw-resize", sw: "nesw-resize", n: "ns-resize", s: "ns-resize", e: "ew-resize", w: "ew-resize" };
export const HANDLE_PX = 7;

/** Tiny boxes (< 36 screen px) only get corner handles, sized down, so the box itself stays visible. */
export const TINY_PX = 36;
export const handlesFor = (wPx, hPx) => Math.min(wPx, hPx) < TINY_PX
  ? { entries: Object.entries(HANDLES).filter(([k]) => k.length === 2), size: 5, hit: 6 }
  : { entries: Object.entries(HANDLES), size: 8, hit: HANDLE_PX };

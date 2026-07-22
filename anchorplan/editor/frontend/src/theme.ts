// SiteVue AI brand tokens (Brand Kit v1.0, June 2026).
//
// Single source of truth for the editor's chrome and canvas colors.
// The Python side mirrors these in `anchorplan/app/theme.py` — keep in
// sync. Design concept: a drafting light-table in a dark control room —
// the canvas stays paper-light, everything around it is black/charcoal
// console chrome with gold instrument accents.

export const BRAND = {
  gold: "#FDAF07", // primary accent: active states, CTAs, selection
  goldDim: "#E69E00", // gold hover / pressed
  black: "#111111", // primary background
  charcoal: "#262626", // card / panel surfaces
  surface: "#1C1C1C", // mid surface between black and charcoal
  border: "#3A3A3A", // hairline borders on dark surfaces
  white: "#FFFFFF",
  grayMid: "#9A9A9A", // secondary text, captions
  grayDim: "#6E6E6E", // tertiary text, disabled
  sky: "#5A96F0", // data color (brand: app/data contexts only)
  offWhite: "#F2F1EF", // light-table canvas frame
  danger: "#E25B52", // destructive actions (warmed to sit on charcoal)
  success: "#0A8A3B", // committed/confirmed state (scale line, forced)
} as const;

export const FONT = {
  body: "'Inter', -apple-system, sans-serif",
  display: "'Inter Tight', 'Inter', sans-serif",
} as const;

// Brand overline: small caps, wide tracking, gold.
export const overline = {
  fontFamily: FONT.body,
  fontSize: 9,
  fontWeight: 700,
  letterSpacing: "0.18em",
  textTransform: "uppercase" as const,
  color: BRAND.gold,
};

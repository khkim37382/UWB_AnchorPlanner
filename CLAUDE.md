# anchorplan_mvp — Frontend Conventions

This file tells Claude how to build the UI for this project. Read it before writing or
editing any frontend code. The goal: ship interfaces that look intentionally designed, not
auto-generated. When in doubt, prefer restraint, hierarchy, and consistency over decoration.

---

## Stack

- React + TypeScript, Vite
- Tailwind CSS for styling (utility-first, no separate CSS files unless unavoidable)
- shadcn/ui for primitives (Button, Dialog, Input, etc.) — extend these, don't reinvent them
- lucide-react for icons
- Framer Motion for motion (only where it earns its place)

If a dependency isn't already in `package.json`, ask before adding it.

---

## The anti-slop rules (read these first)

These are the tells that make a UI look AI-generated. Avoid them:

1. **No purple/indigo-to-pink gradients** as the default accent. No `from-purple-500 to-pink-500`
   hero blobs. Pick a real brand color (see tokens) and use it deliberately.
2. **No emoji as UI icons.** Use lucide icons. Emoji are fine only in user-generated content.
3. **No center-everything layouts.** Most real apps are left-aligned with a clear grid. Center
   only genuinely standalone things (empty states, auth cards, 404s).
4. **No three-identical-feature-cards-in-a-row** with a generic icon, bold title, and one gray
   sentence. If you need to present features, vary the rhythm and write real copy.
5. **No `shadow-2xl` on everything.** Shadows are depth cues, not decoration. Use one or two
   subtle elevations, consistently.
6. **No oversized rounded corners** (`rounded-3xl`) on every element. Pick a radius scale and stick to it.
7. **No filler copy** — "Welcome to your dashboard", "Lorem ipsum", "Oops! Something went wrong".
   Write specific, human microcopy for every state.
8. **No rainbow of accent colors.** One accent, used sparingly. Color should mean something.
9. **Don't over-animate.** Fade/slide everything on load = slop. Motion guides attention; it is
   not ambient decoration.
10. **Respect density.** Generous whitespace is good; vast empty voids with one tiny centered card
    are not. Match information density to the task.

---

## Design tokens

Define these in `tailwind.config` / CSS variables and reference them — never hardcode hex values
or one-off pixel numbers in components.

### Color

Use a neutral-led palette with a single accent. Suggested starting point (adjust to brand):

- **Neutrals:** a true gray or slightly warm/cool gray ramp (`zinc` or `slate`), used for
  ~90% of the UI — text, borders, backgrounds, surfaces.
- **Accent:** one color for primary actions and active states. Avoid default Tailwind `blue-500`;
  shift it to feel chosen (e.g. a deeper teal, a confident blue, a muted green).
- **Semantic:** `success`, `warning`, `danger`, `info` — only for status, never for layout.
- **Surfaces:** `background`, `card`, `popover`, `muted` — define as tokens so dark mode is free.

Text colors: a strong foreground, a muted-foreground for secondary text. Two levels, occasionally
three. Don't scatter ten gray shades.

### Type scale

One font family for UI (a clean sans — Inter, Geist, or system). Optionally one for display.
Use a deliberate scale, not arbitrary sizes:

- `text-xs` (12) labels/captions · `text-sm` (14) body-dense/UI · `text-base` (16) body
- `text-lg`/`text-xl` subheads · `text-2xl`+ page titles

Weights: 400 body, 500–600 for emphasis/headings. Avoid `font-bold` everywhere — bold loses
meaning when it's the default. Set generous `leading` on body text (`leading-relaxed`) and tight
on large headings. Constrain measure: body text `max-w-prose` / ~65ch.

### Spacing

Use a consistent 4px-based scale (Tailwind's default `1,2,3,4,6,8,12,16,24`). Pick from it; don't
invent `p-[13px]`. Spacing inside a component should be tighter than spacing between components.
Establish vertical rhythm and keep it.

### Radius & elevation

- Radius: one base radius (e.g. `rounded-lg` for cards/inputs, `rounded-md` for small controls).
  Be consistent; don't mix `rounded-sm` and `rounded-3xl` arbitrarily.
- Elevation: define ~2 shadow levels (resting, raised). Borders + subtle shadow read more refined
  than heavy drop shadows.

### Borders

Hairline borders (`border` with a muted token) are often cleaner than shadows for separating
surfaces. Use them to define structure.

---

## Layout

- Build on a grid. Use a max content width and consistent gutters; don't let content sprawl edge to edge.
- Left-align text and forms. Establish a clear primary/secondary/tertiary hierarchy on every screen.
- Real apps have a persistent shell (sidebar or top nav) + content area. Design that first.
- Responsive by default, but design the desktop layout intentionally — don't just stack mobile cards.

---

## Components

- Compose from shadcn/ui primitives; theme them via tokens rather than overriding per-instance.
- Every interactive element needs all states designed: default, hover, focus-visible, active,
  disabled, loading. Focus rings must be visible (keyboard accessibility).
- Buttons: one primary per view. Secondary/ghost/outline for the rest. Don't make everything primary.
- Forms: label every field, show inline validation, design the error and success states.
- Tables/lists: design empty, loading (skeletons, not spinners where possible), and error states.

## States — never ship a component without these

- **Empty:** a real message + a clear next action. Not just "No data".
- **Loading:** skeletons that match final layout; avoid layout shift.
- **Error:** what happened + how to recover, in plain language.
- **Success/confirmation:** acknowledge actions; don't leave the user guessing.

## Motion

- Purposeful only. Transitions ~150–250ms, ease-out. Animate entrances of meaningful content,
  state changes, and focus — not every element on every render.
- Respect `prefers-reduced-motion`.

## Accessibility (non-negotiable)

- Semantic HTML first; ARIA only to fill gaps.
- Color contrast meets WCAG AA (4.5:1 text, 3:1 large text/UI).
- Full keyboard operability, visible focus, labelled controls, sensible tab order.
- Don't rely on color alone to convey meaning.

## Copy / UX writing

- Specific, concise, human. Sentence case for UI. No exclamation marks by default.
- Button labels are verbs describing the outcome ("Save changes", not "Submit").
- Write the empty/error states as carefully as the happy path.

---

## Working agreement for Claude

- Match the existing patterns in the codebase before introducing new ones. Grep for an existing
  component before building a new one.
- Reference tokens, not raw values. If you need a value that isn't a token, propose adding a token.
- When a screen is ambiguous, ask one sharp question rather than guessing into slop.
- After building UI, self-review against the "anti-slop rules" above and fix violations before
  declaring done.

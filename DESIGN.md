# Design

<!-- impeccable:design-doc 1 -->

Recorded from the built marketing surface in `site/`, not from intention. Where
this file and the code disagree, the code is right and this file is stale.

## Scope

The four-page marketing site (`site/index.html`, `services.html`, `about.html`,
`contact.html`) sharing one stylesheet, `site/assets/site.css`. The Python CLI has
no visual surface and is out of scope.

## The world: operations wallboard

The surface is built as a network-operations status board — the thing this
audience reads under pressure. Tiles ruled by hairlines, flat fields, indicator
lamps, values at display scale, labels in monospace.

Two named refusals, recorded because they constrain future work: the dark
gradient-and-neon AI landing page, and its predictable opposite, the cream
editorial page with a high-contrast serif. Neither may be reintroduced as a
"modernisation".

**Flat means flat.** No gradient, no glow, no blur, no shadow. Depth comes from
field changes (`--ground` → `--tile` → `--tile-high`) and 1px rules. A tile grid
is a `display: grid` with `gap: 1px` over a `--rule` background, so the rules are
the gaps rather than borders on each child.

**Zero radius.** Every box is square. One radius anywhere would read as a
different system.

## Color

Committed strategy: a graphite field with indicator amber owning whole regions,
not scattered as accents. The CTA band is a full-bleed amber field on every page;
the proof panel's header bar is another.

| Token | Value | Role |
| --- | --- | --- |
| `--ground` | `#14171a` | Page field. Graphite, deliberately not black. |
| `--tile` | `#1b1f23` | Tile field. |
| `--tile-high` | `#232a2f` | Raised tile (lead benefit), inline `code`. |
| `--rule` | `#303840` | Hairline rules and grid gaps. |
| `--rule-bright` | `#454f58` | Input borders, scrollbar thumb, idle lamp. |
| `--ink` | `#eef1f3` | Primary text. |
| `--ink-mid` | `#b3bdc5` | Body text on tiles. |
| `--ink-dim` | `#8b96a0` | Labels, units, captions. |
| `--signal` | `#ffb020` | Indicator amber. Carries actions and owns bands. |
| `--on-signal` | `#14171a` | Text on amber. |
| `--ok` | `#46d39a` | Semantic state: healthy. |
| `--alarm` | `#ff6b6b` | Semantic state: failed. Defined, not yet used. |

Green and red are **semantic only** — a state readout, never decoration. Amber
doubles as brand signal and the "warn" state, which is native to indicator panels.

**Text on amber is never ink-white** — that pairing is 1.6:1. Anything sitting on
`--signal` takes `--on-signal`. The generic link hover is scoped
`a:not(.btn):not(.skip):hover` for exactly this reason; a lower-specificity
override on `.skip` does not work and was a real bug during the build.

## Dark, and why

Picked from the use scene, not category habit: an on-call engineer at 02:40 in a
room lit by monitors. The wallboard world is dark by nature. There is no light
theme, and `color-scheme: dark` is declared so browser surfaces follow.

## Type

Three self-hosted OFL faces in `site/assets/fonts/`, served as TTF. No external
font requests — the page makes no network calls at all.

- **Big Shoulders** (700) — display. A condensed signage grotesque; the board's
  voice. All headings, tile values, format names. Uppercase, `letter-spacing:
  -0.01em`, `line-height: 0.92`.
- **Work Sans** (400/700) — running text.
- **JetBrains Mono** (400/700) — measurement only: data, labels, identifiers,
  buttons, citations. `font-variant-numeric: tabular-nums` throughout. It is not
  used to make prose look technical.

Scale is fluid via `clamp()`. Body measure is capped at `--measure: 68ch`.
`.tile__value--word` drops long word values to a smaller step so they cannot
break mid-word.

## Composition

- `.wrap` — 78rem max, fluid `--gutter`.
- `.section` — `padding-block: --rhythm`, fluid 4–7.5rem.
- Section heads carry more space above a heading than below it.
- **Tiles distribute**: `display: flex; flex-direction: column`, with the label
  taking `margin-bottom: auto` so labels sit at the top and values at the foot.
  This is what keeps a stretched row from opening a void under a short value.
- **The benefits row is deliberately unequal** — one wide lead panel spanning both
  columns with a diagram, two narrower supports beneath. A row of identical
  icon-heading-text cards is the category default and is not this system.

## Motion

One authored moment: the hero board latches on tile by tile, 0.04s → 0.34s,
`cubic-bezier(0.16, 1, 0.3, 1)`, translating 10px. Content is visible by default;
the animation only offsets it. Everything else is a 0.18s color or border
transition on interactive elements. Fully suppressed under
`prefers-reduced-motion: reduce`.

## Browser surfaces

Themed from the palette rather than left to the browser: `::selection`,
`:focus-visible` (2px amber, 3px offset), the scrollbar in both the standard and
`-webkit-` syntaxes, `caret-color` on inputs, and `text-underline-offset`.

## Accessibility

WCAG AA contrast on all text. Skip link on every page, held above the viewport by
transform rather than off-canvas positioning — the `-9999px` idiom created a
clipped positioned child and can interact badly with `position: sticky`. Footer
nav targets carry `min-height: 28px` to clear the 24px floor. FAQ is native
`<details>`/`<summary>`, so it works without JavaScript. The site ships zero
JavaScript.

## Known deviations from the detector

Recorded so a future run does not "fix" them by accident:

- **`cramped-padding` ×20** — false positive. The flagged elements are rule-grid
  wrappers whose children carry the inset. Measured: tiles 22–24px, benefits 44px.
- **`all-caps-body` ×4** — the committed signage world. Big Shoulders uppercase is
  the display voice, not a styling accident.
- **`numbered-section-labels` ×4** — the services pipeline is ordered (parse →
  chunk → embed → retrieve) and the order is information, which is the stated
  exception to the rule.
- **`tight-leading` ×1** — `.qa summary` at 1.05 is display-scale condensed type,
  where the 1.3 body floor does not apply.

## Content rules

Product claims are bound by `PRODUCT.md`. Two standing constraints:

1. Conversational answering is **in development** and must not be described as
   shipping while the CLI has no ask command.
2. Illustrative content ships behind a visible `.synthetic` marker. No invented
   customers, logos, testimonials, benchmarks, or pricing.

# 25 — Visual language, component recipes and layout audit

Required for every product screen. This document owns **how Saqr looks**: the visual idea, the component recipes with exact measurements, the screen recipes, and the rules that prevent small layout defects. Token values live in [16](16-design-tokens.md); the shared shell and grid live in [24](24-ui-layout-standards.md); behaviour lives in [03](03-frontend-and-experience.md). The approved visual reference is [`design/saqr-ui-reference.html`](design/saqr-ui-reference.html) (open it in a phone-width browser; it passes the audit in §9). When this document and the reference disagree, this document wins; record the deviation in the task plan.

## 1. The idea

Saqr is a playful character app with a serious job. Every screen combines two things:

- **The character layer** — Saqr the golden falcon on a soft teal blob, a dashed white "flight path", tilted verdict stickers. Used on Welcome, empty states, the risk tile and the camera sheet. One character moment per screen, never more.
- **The work layer** — calm white cards on sand, large tabular numbers, explicit status pills. Everything the user must read or tap lives here.

Principles, in priority order:

1. **One idea per screen.** One hero element (headline + character, or the risk tile) and one primary action.
2. **Big type carries hierarchy**, not boxes or colour. Few sizes, strong weight contrast.
3. **Framed, soft, flat.** White cards with a 1px warm hairline and generous radii; shadow only on things that float.
4. **Status is always words + colour + shape** (pill text, stamp glyph). Never colour alone.
5. **Nothing touches, clips or wraps by accident.** See §8 and §9.

## 2. Frame and grid (summary — full contract in 24)

| Item | Value |
|---|---|
| App column | max 430px, centred; desktop surround `desktop-background` |
| Inline gutter | **20px**; 16px below 360px. Every block's outer edge sits on the gutter. |
| Top / bottom padding | 16px above the top bar; 24px below the last block (plus safe area) |
| Vertical rhythm | 4 · 8 · 12 · 16 · 20 · 24 · 32 only (§7 lists which gap goes where) |
| Inner padding | cards 16px (rows) or 18–20px (tiles, panels) |

Exceptions to the gutter: the filter-chip row may scroll edge-to-edge (it keeps the gutter as inner padding); the camera viewfinder is immersive. Nothing else bleeds.

## 3. Type roles

Plus Jakarta Sans for Latin; system fallback for Arabic until RTL typography is evaluated. Use the role tokens (`text-hero`, `text-page`, …); do not invent sizes.

| Role / token | Size | Line height | Weight | Tracking | Use |
|---|---|---|---|---|---|
| `hero` | clamp(36px, 12.5cqi, 50px) | 0.98 | 800 | −0.045em | Welcome headline only |
| `metric` | clamp(34px, 10.5cqi, 44px) | 1.0 | 800 | −0.04em | The one big money figure on a screen |
| `page` | 28px | 1.1 | 800 | −0.03em | Page title (one per screen) |
| `title` | 18px | 1.3 | 800 | −0.02em | Top-bar title, section header |
| `number` | 24px | 1.1 | 800 | −0.02em | Stat tile numbers |
| `body` | 16px | 1.5 | 500 | 0 | Paragraphs, inputs (never below 16px in inputs) |
| `row` | 15px | 1.3 | 700 | 0 | Card/list row titles |
| `support` | 13–14px | 1.45 | 500–600 | 0 | Row subtitles, helper copy, captions under titles |
| `label` | 12px | 1.35 | 700–800 | 0 | Pills, chips, eyebrow above a title (sentence case, no tracking caps) |
| `wordmark` | 22px | 1.2 | 800 | −0.03em | "Saqr." as one text node (assistive tech and tests read it whole) |

Rules: all money and counts use `font-variant-numeric: tabular-nums`; currency code is set smaller (`0.38em`, muted teal) before the figure; wrap AED amounts in `<bdi>` in RTL. Headlines use `text-wrap: balance`. Highlight one key word in the hero with the gold highlighter stroke (§6.2); never colour the word itself.

## 4. Colour roles

| Role | Token | Use |
|---|---|---|
| Ground | `background` #F7EEDF | Page |
| Ink | `foreground` #123B3A | Text, primary fills, risk tile |
| Deep ink | `ink-deep` #0E2B2A | Floating dock |
| Muted | `muted` #49635F | Secondary text (5.64:1 on sand, 6.39:1 on card) |
| Card | `surface` #FFFDF8 + `divider` #EADFCB hairline | All cards, rows, chips |
| Teal | `surface-accent` #BFE3DC, `accent-soft` #A9D7CF | Character blob, metric labels on ink, count bubbles |
| Gold | `gold` #F2C14E | Highlighter, CTA go-circle, dock primary, "in progress" segment. Never text on sand. |
| High / medium / clear | `risk-*` pairs (16) | Status pills, stamps, need-a-fix tile |
| Review | `review` #39434B on `review-surface` #E4E8EA | Needs review — neutral, not a risk colour |
| WhatsApp | `whatsapp` #25D366 with `whatsapp-foreground` #0B3B24 | WhatsApp actions only |

At most one saturated accent per component (gold *or* a risk colour). Interactive boundaries use `muted` or `foreground` (≥3:1); `divider` is decorative only.

## 5. Shape, depth and motion

| Element | Radius |
|---|---|
| Pills, CTAs, chips, dock | `pill` (999px) |
| Icon buttons (square) | 14px; back button is a 44px circle |
| Rows / invoice cards | 22px |
| Tiles, panels, sheets | 26px (`radius-tile`); hero blob is organic |
| Fields | 16px |
| Thumbnails, small icon tiles | 10–14px |

Depth: flat by default. `shadow-float` (0 14px 30px ink/32%) only on the dock and bottom sheets; `shadow-sticker` (0 8px 18px ink/14%) on stickers and the character; `shadow-cta` on the primary CTA. Cards never have shadow.

Motion: `motion-fast` 120ms (press), `motion-base` 200ms (mood cross-fade, filters), `motion-slow` 320ms (sheet). Press = `scale(.98)`. Character idle: 3s bob of 6px; flight path dash drift 2.4s. All decorative motion stops under `prefers-reduced-motion`; status never depends on motion.

## 6. Component recipes

Each recipe lists anatomy, measurements and the rule most often broken.

### 6.1 Top bar
- **Brand variant:** wordmark at start, one 44px icon button at end (language). Height 44.
- **Back variant:** 44px circular back button (`surface`, no border) · 12px · title block (eyebrow `label` muted above `title`) · flexible space · optional 44px icon button. The title block takes `flex:1` and may wrap to two lines; buttons never shrink.

### 6.2 Hero headline
`hero` role, starts on the gutter, max two sentences. Highlighter: pseudo-element behind one word, gold at 80%, height 0.2em, 0.06em above the baseline, radius 6px, extends 2px/4px beyond the word. The highlighted word is `white-space: nowrap`.

### 6.3 Character stage
- Container: `flex: 1 0 auto`, min-height 300px, `isolation: isolate`, 8px below the headline.
- Blob: inset 8% 2% 6% 10%, `surface-accent`, organic radius; stays inside the gutter.
- Flight path: one SVG path, white, 2.5px, dash `2 9`, behind the character.
- Character: ≤ 66% of stage width (max 250px), centred, `shadow-sticker` as drop-shadow.
- Stickers (max 3): white, radius 12, padding 7/11/7/7, 22px glyph tile (radius 8, risk colour, white glyph), `label` 12.5px/800, rotated −6° to +6°. Place them on the stage edges so they **never cover the character's face (central 50% × top 60%)**; positions are percentages of the stage, verified by the audit.
- Caption below: `support` muted, centred, 4px below the stage.

### 6.4 Buttons
| Type | Height | Recipe |
|---|---|---|
| Primary CTA | 60 | Ink pill, label 17/700 at start (24px inset), 44px gold "go" circle at end (8px inset) with arrow icon; `shadow-cta`. One per screen. |
| Secondary | 52 | `surface` pill, 2px `foreground` border, label centred 16/700 |
| Text action | 44 | No background, 16/700, centred |
| Dock | 52 inside a 68px dock | See 6.5 |
| Small inline (Retry) | 34 (row-contained) | Ink pill, 12/800, 12px inline padding; its row gives it ≥44px hit height |
| WhatsApp | 60 | WhatsApp pill + chat icon at start, dark green label |

Use identical primary CTA colours and styling across pages for the same interaction state. Disabled controls retain the shared reduced-opacity treatment; this is not a selected or pressed state. Never add visible temporary development messages such as “coming next” or “coming soon” solely because a feature is unfinished; keep progress in the task plan and PR. Preserve real validation, recovery, safety and essential usage copy. Use final product wording or realistic synthetic fixtures/neutral placeholders in the final component layout. No visible mock-mode banners, debug labels or implementation annotations on product preview screens. See 24's production-like preview copy rule; retain necessary safeguards for synthetic reports and external actions.

All button labels: `white-space: nowrap`, icon + label centred with 8–10px gap, `line-height: 1.2`. If a label cannot fit at 320px, shorten the copy — never let it wrap.

### 6.5 Floating action dock
Sticky at `bottom: 16px` inside the gutter, `ink-deep` pill, 8px padding, 8px gap, two equal buttons: quiet (transparent, white text) then primary (gold, ink text, leading icon). `shadow-float`. The scroll content above it must end with ≥ 88px bottom padding so the last row can scroll clear of the dock.

### 6.6 Risk tile (dark)
Full width, `foreground` background, radius 26, padding 20, min-height 168. Content column: label (`label` 13/700, `accent-soft`) · 8 · `metric` figure with small currency · 14 · status pill (translucent white, gold dot, `label`). Character sits bottom-end at 80px width, bottom −6px, thinking dots above its head. The figure's longest expected value must clear the character at 320px — the audit checks it. No floating speech bubbles inside tiles.

### 6.7 Stat tiles (bento)
Two-column grid, 12px gap, below the risk tile at 20px. Each tile: radius 26, padding 18, same structure — `number` · 2 · `label` · 12 · visual (8-segment mini progress, avatars, or nothing). Alert variant uses `risk-high-surface` with `risk-high` text and no border. Never place a ring/graphic beside text inside a half-width tile.

### 6.8 Filter chips
Row 24px below the bento, scrolls horizontally, keeps gutter as inner padding, 8px gap. Chip: 40px, pill, `surface` + divider border, 13/700, count bubble (11px, pill, 8% ink). Selected: ink fill, white text, white 18% bubble. Uses `aria-pressed`.

### 6.9 Invoice card (list row)
Stacked cards with 10px gap (not a divided list). Card: radius 22, padding 12/14/12/12, `surface`, divider border, 12px gap. Leading thumbnail 46×52 (radius 10, white, three grey lines) with a 20px status stamp at bottom-end (white 2px ring, glyph ✓ ! ? ↻). Middle: `row` title + `support` subtitle, `flex:1`, may wrap. Trailing: one status pill **or** one small action — never both. Whole card is the link to invoice detail.

### 6.10 Status pill
`label` 11.5–12px/800, padding 4/9, pill, `white-space: nowrap`, `flex: none`. Text is the state name ("High", "Needs review", "Clear", "Checking", "Failed").

### 6.11 Section header
`title` 18/800 with optional count bubble (12px, `surface-accent`) at start; optional 44px text action at end. Sits 4px inside the gutter; 12–14px above its content.

### 6.12 Text field
Label `support` 14/600 · 6 · field 52px, radius 16, `surface`, 1.5px `muted` border, 16px text, 16px inline padding; focus 2px `focus` ring offset 2. Help/error 13px below at 6.

### 6.13 Saqr callout
For a checked Saqr line inside content: accent panel (radius 26, padding 16/16/16 then character 72–96px at start), line in 15/700, voice buttons as 36px white pills. Max one per screen.

### 6.14 Empty, loading, error
- Empty: character stage at 220px min-height, `title` invitation, `support` line, one CTA.
- Loading: skeleton cards matching the final card sizes (no spinners alone); status text visible.
- Error: inline card with high-risk stamp, plain cause, one retry action.

## 7. Screen recipes (block order and gaps)

Gaps are between blocks, top to bottom. "Shell" = 16px top padding, 20px gutter, 24px bottom padding.

| Screen | Blocks and gaps |
|---|---|
| 1 Welcome | top bar (brand) · 20 · hero headline · 8 · character stage (flex) · 4 · caption · 20 · primary CTA · 8 · text action "Try demo batch" |
| 2 Choose client | top bar (back) · 20 · page title + support (8) · 24 · field · 24 · section header · 12 · recent client cards (10) · flex · primary CTA |
| 3 Scan | immersive camera; controls float on 20px inset; bottom sheet radius 28 top with callout + primary CTA |
| 3b Camera blocked | top bar (back) · 20 · character stage (220 min) · 20 · page title + support · 20 · steps card · flex · primary CTA · 8 · secondary |
| 4 Batch in progress | top bar (back) · 20 · risk tile · 12 · stat tiles · 24 · filter chips · 14 · invoice cards (10) · dock |
| 5 Invoice detail | top bar (back) · 20 · invoice image card with overlays · 20 · Saqr callout · 24 · section header "Findings" · 12 · finding cards (10) · dock or CTA |
| 5b Needs review | top bar (back) · 20 · page title + support · 20 · image card · 20 · facts card (rows with divider) · 16 · note · flex · primary CTA · 8 · secondary |
| 6 Batch results | top bar (back) · 20 · risk tile (final) · 24 · filter chips · 14 · invoice cards · dock (Report to client) |
| 7 Report to client | top bar (back) · 20 · page title (no subtitle) · 20 · white contact card · 20 · dark ink action-required count tile · 24 · section header · 12 · supplier cards · flex · primary CTA |
| 8 WhatsApp to client | top bar (back + language segmented control) · 20 · page title (no subtitle) · 20 · mint chat preview panel with white message card · 16 · supplier note cards with individual copy icons · 16 · WhatsApp CTA; report-level Copy/Email only as conditional fallback |

Report UI refinement approved Dec 4: preserve the original page/card/CTA recipe; emphasize count tile numerals and verified summary/supplier names, remove decorative subtitles and standalone duplicate footnote (retain duplicate exclusion in verified message). Do not hide essential validation/recovery or missing-contact messages. See [03](03-frontend-and-experience.md#approved-client-report-ui-refinement-dec-4) for behavior.

## 8. Rules that prevent small defects

Do:
- Put every block's outer edge on the gutter; check with the edge guides.
- Give flexible space to **one** element per screen (the character stage or a spacer before the CTA).
- Make every single-line label `nowrap` and size its container to fit at 320px; shorten copy if needed.
- Reserve space for absolutely positioned art (`padding-inline-end` or a measured max width) instead of hoping text is short.
- Use `minmax(0,1fr)` columns and `min-width: 0` on flex children that hold text.
- Add bottom padding equal to dock height + 20px under scrolling content when a dock is present.
- Test the longest realistic values: 12-digit AED amounts, two-line supplier names, Arabic.
- Keep text that is read as one unit (wordmark, amounts, labels) in one text node; style parts with tokens, not by splitting words into spans.

Don't:
- Don't add a floating bubble, badge or sticker inside a tile next to text — move the information into the tile's own text.
- Don't place a graphic beside text inside a half-width tile; stack it.
- Don't use `justify-content: space-between` on a page column, fixed page heights, negative margins (except the chip row) or `overflow: hidden` to mask overflow.
- Don't use border + shadow + tint on the same card; don't put a card inside a card.
- Don't add new colours, radii or font sizes in components; extend tokens first.

## 9. Audit (required before a screen is called done)

1. **Automated:** run the Playwright layout audit (`web/tests/e2e/support/layout-audit.ts`, spec `layout-audit.spec.ts`) for every new route at 320, 360, 390 and 430px. It fails on: overlapping text/artwork, a sticker over the character's face, clipped boxes, wrapped single-line labels (buttons, pills, chips, stickers) and horizontal page overflow. Add the route to the spec in the same PR.
2. **Screenshots:** attach 390×844 and 320px screenshots to the PR.
3. **Manual:** edges on the gutter, one primary action, status has words, focus visible, 44px targets, text zoom 200% scrolls without overlap, RTL mirrored arrows.
4. Record results in the task plan. Green CI is not visual approval; the human owner approves the look.

Phase 7 implementation: separate 80px risk tile character column and 72px checked-line callout, with reduced-motion-safe provisional SVG poses. See [task plan](plans/tasks/7.02-7.05-saqr-character.md).

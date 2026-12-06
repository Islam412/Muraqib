# Design system

Source of truth: Apple Human Interface guidance as published on <https://getdesign.md/apple/design-md>
(via the `getdesign` MCP server configured in `opencode.json`). `app/static/styles.css`
implements the tokens below; keep this file and the CSS in sync.

## Foundations

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| canvas | `#ffffff` | `#000000` | cards, sheets |
| parchment | `#f5f5f7` | `#1d1d1f` | page canvas, wells |
| ink | `#1d1d1f` | `#f5f5f7` | primary text |
| muted | `#7a7a7a` | `#a1a1a6` | secondary text |
| hairline | `#e0e0e0` | `#3a3a3c` | 1px borders |
| primary | `#0066cc` | `#2997ff` | actions, links, focus |
| focus ring | `#0071e3` | `#4aa8ff` | keyboard focus |
| danger / warn / ok | `#b42318` / `#9a6700` / `#1a7f37` | `#ff6961` / `#ffd60a` / `#30d158` | status |

- Type: **Amiri only** (Arabic + Latin), with system-ui fallback. Body 17px/1.47,
  display headings 600 weight with tight tracking (-0.02em).
- Shape: pills (`9999px`) for buttons/tabs, 18px radius for cards, 11px for
  sheets/inputs, 8px for thumbnails.
- Surfaces are flat: 1px hairlines, no drop shadows, no decorative gradients.
- Motion is functional only (fade/slide under 200ms) and respects
  `prefers-reduced-motion`.

## Components

- Global bar: black rounded rail, white product name, muted tabs, single filled
  pill for the active page.
- Buttons: one filled primary per view; everything else is a hairline ghost
  pill. Press state scales to 0.95.
- Tables: sticky header on parchment, hairline row dividers, hover uses
  parchment, no zebra striping.
- Status is always colour **plus text** (`OK`, `Fix`, `Needs review`,
  `Not checked`); never colour alone.
- Progress: live bar + status/percent/findings/message metrics on the progress
  page, driven by SSE with polling fallback.
- Empty/loading: skeleton blocks, explicit empty row text, toast for errors.

## Direction and language

- Arabic is the default (`dir="rtl"`, `lang="ar"`); English switches to
  `dir="ltr"` and every string is keyed in `app/static/i18n.js`.
- Use logical CSS properties (`margin-inline-start`, `border-inline-start`) so
  both directions mirror correctly. Numerals and SKUs stay monospace/LTR.
- Theme follows the stored user choice; system preference is the initial
  default.

## Accessibility

- Visible focus rings on all interactive elements, skip link, labelled inputs,
  `aria-live` regions for job status/toasts, and reduced-motion support.
- Contrast targets AA for text and status badges in both themes.

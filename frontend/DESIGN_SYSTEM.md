# BidTrust AI design system

Minimal soft neo-brutalism: neutral canvas, white surfaces, thin dark borders on main panels, soft pastel fills used sparingly, no gradients, no glassmorphism, almost no shadows. About 80% of every screen stays neutral.

Source of truth:

- Tokens: `tailwind.config.js` (colours, radii, font) and `src/index.css` (`bt-*` component classes).
- React components: `src/components/ui/` (import from `../ui` or `../../components/ui`).

## Colour tokens

| Tailwind class | Hex | Use |
|---|---|---|
| `bg-canvas` | #F6F7F2 | Application background |
| `bg-surface` | #FFFFFF | Cards, panels, inputs |
| `bg-subtle` | #F0F2EC | Secondary surfaces, table headers, wells |
| `text-ink` | #192820 | Primary text |
| `text-muted` | #727A73 | Secondary text |
| `border-line` | #26372D | 1.5px borders on main panels and buttons |
| `border-hairline` | #DADED6 | Dividers and quiet card borders (default border colour) |
| `bg-accent` | #C8F2B5 | Primary brand accent: primary buttons, active states, current step |
| `bg-mint` | #E5F4DE | Eligible, success, sidebar rail |
| `bg-butter` / `text-butter-ink` | #F5F2C5 | Pending decisions, warnings, clarification |
| `bg-lilac` / `text-lilac-ink` | #EAE4F4 | AI-specific elements only (model output, evaluation in progress) |
| `bg-danger-surface` / `text-danger` | #F9E2DF / #A73737 | Genuine errors and compliance violations only |

Rules: never give every card a different colour. Highlight one thing per region. Provider (model) outages are neutral (`Notice tone="provider"`), never red, because they are not supplier problems.

## Typography

Manrope (Google Fonts), loaded in `index.css`.

| Role | Class | Size / weight |
|---|---|---|
| Page heading | `bt-h1` | 30–32px / 750 |
| Section heading | `bt-h2` | 18–20px / 700 |
| Card heading | `bt-h3` | 15px / 700 |
| Body | default | 14px |
| Secondary | `text-[13px] text-muted`, `text-xs` | 12–13px |
| Figures | `bt-num` | tabular numerals |

Avoid uppercase labels and oversized numbers.

## Shape, spacing, borders

- Cards `rounded-card` (16px). Buttons and inputs `rounded-btn` (10px).
- Main panels: `bt-panel` (1.5px `border-line`). Secondary cards: `bt-card` (1px hairline).
- 8px spacing grid. Standard card padding `p-5` or `p-6` (20–24px).
- Shadows only on floating layers (`shadow-pop` for menus and modals).
- Icons: `lucide-react` outline icons at 16–18px. Version 0.344 is installed: use `AlertCircle`, `HelpCircle`, `CheckCircle2` (not `CircleAlert` or `CircleHelp`).

## Components (`src/components/ui`)

| Component | Purpose |
|---|---|
| `Page` | Page container with standard margins. `wide` for workspaces. |
| `PageHeader` | Title, description, meta row, page actions. |
| `Card`, `CardHeader` | Surfaces. `strong` adds the dark 1.5px border. |
| `Button`, `ButtonLink`, `IconButton`, `buttonClass()` | Variants `primary` (accent green), `dark`, `secondary`, `ghost`, `danger`; sizes `sm`, `md`. `loading` shows a spinner, never fake progress. |
| `Field`, `Input`, `Select`, `Textarea` | Labelled inputs with hint and error text. |
| `Switch`, `SettingRow` | Settings rows. |
| `Badge`, `StatusBadge` | Compact status labels. `StatusBadge status="eligible"` maps procurement states to tones. |
| `Notice` | Inline message: `info`, `success`, `warning`, `error`, `provider`, `ai`. |
| `LoadingState`, `EmptyState`, `ErrorState`, `Spinner` | Shared states. |
| `Disclosure` | Expandable section for technical detail (traces, raw JSON, calculations). |
| `Tabs`, `Segmented` | View switches. Rendered as pressed buttons so `getByRole('button', { name })` selectors keep working. |
| `Modal` | Dialog, or a side drawer with `side`. |
| `Stepper` | Horizontal procurement progress. Display only. |
| `Metric` | Compact summary number. At most three per screen. |
| `KeyValue`, `TableFrame` | Definition rows and horizontally scrolling tables. |
| `formatRupees`, `formatDay`, `daysUntil`, `tenderStageLabel` | Formatters. Unknown values render as `—`, never invented. |

Tables use the `bt-table` class (subtle header, hairline rows, `bt-row-link` for clickable rows) inside `TableFrame`.

## Shared state language

| State | Badge | Tone |
|---|---|---|
| Eligible | `eligible` | mint |
| Awarded | `awarded` | accent |
| Held (not eligible) | `held` | red |
| Evaluation failed | `failed` | red |
| Awaiting supplier clarification | `clarification` | butter |
| Evaluation in progress | `pending`, `queued`, `running` | lilac |
| Provider temporarily unavailable | `provider_pending` | neutral, dashed notice |
| Superseded | `superseded` | outline |

Success messages appear only after the backend confirms the action.

## Layout

- Shell (`LayoutNew.tsx`): floating mint navigation rail (244px expanded, 84px collapsed with tooltips, drawer below `md`), a minimal sticky header with breadcrumb, tour and profile menu.
- Content: `Page` (max 1240px) for most pages, `Page wide` (max 1680px) for workspaces such as Tender Detail and ConsultOS.
- Tables scroll horizontally on small screens; grids collapse to one column below `lg`.

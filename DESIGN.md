# Design System: ULADIM

## 1. Visual Theme & Atmosphere

ULADIM is a calm workspace for planning, finances, notes, and family. On Today, the date and open tasks anchor the screen. Upcoming plans and recent activity are easy to scan. The B12 reference informs the persistent workspace navigation, summary cards, and independent columns. The Emergent reference informs the public and sign-in pages, where a dark, matte image can accompany one clearly labeled form. Keep that treatment in the public and sign-in surfaces and use the same type, spacing, and controls throughout the product.

This design brief uses the existing ULADIM web UI and the recorded reference review. The first Stitch project and screen IDs will be recorded after the authenticated request succeeds. [Reference review](docs/superpowers/plans/2026-11-12-reference-video-pass.md) · [Approved home direction](docs/reference/approved-home.jpg)

## 2. Color Palette & Roles

Use the default violet palette at 50% intensity for the first two Stitch screens. The shell already resolves this setting into surface colors. Retain the existing palette, intensity, and system-theme preferences in the implementation. [Clarity reference styles](backend/webassets/app/reference.css) · [Appearance colors](backend/webassets/app/appearance-boot.js)

| Role | Light | Dark | Use |
| --- | --- | --- | --- |
| Canvas | `#E6E4F0` | `#26252C` | Background around panels |
| Surface | `#F6F5FB` | `#2F2E33` | Cards, navigation, dialogs |
| Field | `#FAF9FD` | `#2F2E32` | Editable fields |
| Text | `#25242D` | `#F2F0F8` | Headings, amounts, and content |
| Muted text | `#5B5866` | `#C9C5D1` | Dates, field hints, and status |
| Border | `#E9E8ED` | `#353240` | Panel edges and row separators |
| Primary fill | `#6956BD` | `#7460C8` | Main action with white label |
| Soft accent surface | `#EAE9EE` | `#3F3D45` | Current destination and quiet emphasis |

Treat income and expenses as distinct semantic roles. Include a label, sign, or both in each row. Keep currency amounts and codes aligned, with each currency on its own line. Check contrast in the resolved themes, including focused controls and muted labels.

## 3. Typography Rules

Use Inter with the existing system sans-serif stack as fallback. Give Today a 28–32 px bold heading, section titles 16–21 px semibold type, and body text 14–16 px with comfortable line height. Use 12–13 px for secondary metadata. Use tabular digits for dates and money where aligned figures improve scanning. Keep visible labels in the selected language and allow lengthy titles to wrap at word boundaries. Keep the workspace name clear of the sync status and disclosure chevron.

## 4. Component Stylings

- **Buttons.** Reuse the primary, secondary, and icon controls. Use 10 px corners, consistent alignment, a visible focus outline, and at least 44 px touch targets. Make the primary action apparent in each section and pair ambiguous symbols with a label. An icon-only control has an accessible name.
- **Cards and rows.** Use matte surfaces with 12 px corners and a thin border. Align headings, numbers, and card actions across adjacent columns. Reserve elevation for menus and dialogs. Keep pending, empty, and populated states in the same layout. Use one plain empty message and a relevant action where appropriate.
- **Forms and filters.** Put field labels above their controls and show relevant feedback close to the field. Let date fields, selects, and buttons shrink within their grid tracks. Show option lists on explicit interaction, anchored to the input when space allows. Keep the save and cancel controls available with the keyboard open.
- **Motion.** Favor short opacity and color transitions in the existing motion system. Reserve small translation for menus and dialogs, preserve input focus, and honor `prefers-reduced-motion`.

## 5. Layout Principles

Use consistent 8, 12, 16, 20, 24, and 32 px spacing. Align the top of the content to the product header and let sections flow when data grows. Render the actual workspace label, dates, task progress, event names, balances, and currencies through the existing data paths.

**Desktop · 1440 × 1000.** Keep the existing grouped sidebar and workspace header. Place the date, Today heading, and «Добавить задачу» above the summary. Align tasks, monthly expenses, the next event, and the current workspace in one summary row at this width. Below it, use independent columns. Put open tasks and recent transactions on the left, and finance and the agenda on the right. Recent notes follow in the existing content flow. Keep finance readable with multiple currencies and with sparse data.

**Mobile · 390 × 844.** Keep a compact workspace header and labeled bottom navigation with safe-area spacing. Put the date, title, and an add action first. Show the compact monthly expenses summary just above open tasks so that a populated task list leaves the summary visible. Keep quick task capture in the initial view. Follow with the agenda, notes, and full finance detail. Keep workspace selection on one line and show the full name in the list. Separate long currency totals into rows and make the layout usable down to 320 px. Tablet widths can keep two columns when labels, dates, and controls fit.

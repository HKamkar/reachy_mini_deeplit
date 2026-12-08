---
name: deeplit® Robotics for Reachy Mini
description: The robot's own web app, on deeplit.ai's design system, in a dark midnight world and a cool mist light theme.
colors:
  midnight: "#000220"
  ink: "#0e0f2b"
  lavender: "#aeb9e1"
  mist: "#e5ebfd"
  tomato: "#f46d6b"
  purple: "#732cff"
  peach: "#fbad7c"
  blush: "#ffd0cf"
  slate: "#606283"
  steel: "#535e82"
  line: "#85859e"
  dark-surface: "#080a29"
  dark-surface-raised: "#10123a"
  dark-surface-sunken: "#04061f"
  dark-field: "rgb(255 255 255 / 0.05)"
  dark-field-hover: "rgb(255 255 255 / 0.08)"
  dark-border: "rgb(133 133 158 / 0.3)"
  dark-border-strong: "rgb(133 133 158 / 0.62)"
  dark-text: "#ffffff"
  dark-text-muted: "#8a93bb"
  dark-accent-soft: "rgb(244 109 107 / 0.16)"
  dark-accent-line: "rgb(244 109 107 / 0.7)"
  dark-purple-text: "#a780ff"
  dark-purple-soft: "rgb(115 44 255 / 0.18)"
  dark-success: "#4fd1a5"
  dark-danger: "#ff6b86"
  dark-focus: "#8fb4ff"
  light-bg: "#f3f5fd"
  light-surface: "#ffffff"
  light-surface-sunken: "#e9edfb"
  light-border: "rgb(83 94 130 / 0.2)"
  light-border-strong: "rgb(83 94 130 / 0.42)"
  light-text-body: "#2c3358"
  light-accent-text: "#c33c3a"
  light-accent-soft: "rgb(244 109 107 / 0.14)"
  light-purple-text: "#5a17e6"
  light-purple-soft: "rgb(115 44 255 / 0.1)"
  light-success: "#0f8a62"
  light-warning: "#b35a14"
  light-danger: "#c42550"
  light-focus: "#3b5bdb"
typography:
  display:
    fontFamily: "Inter Tight, ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.875rem"
    fontWeight: 500
    lineHeight: 1.2
    letterSpacing: "-0.012em"
  state:
    fontFamily: "Inter Tight, ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.875rem"
    fontWeight: 500
    lineHeight: 1.1
    letterSpacing: "-0.02em"
  headline:
    fontFamily: "Inter Tight, ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 500
    lineHeight: 1.2
    letterSpacing: "-0.012em"
  title:
    fontFamily: "DM Sans, ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.0625rem"
    fontWeight: 500
    lineHeight: 1.2
    letterSpacing: "0em"
  body:
    fontFamily: "DM Sans, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.6
    letterSpacing: "-0.003em"
  label:
    fontFamily: "DM Sans, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.8438rem"
    fontWeight: 500
    lineHeight: 1
  caption:
    fontFamily: "DM Sans, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 500
    lineHeight: 1.3
  measure:
    fontFamily: "Chivo Mono, ui-monospace, SF Mono, Menlo, monospace"
    fontSize: "0.92em"
    fontWeight: 400
    letterSpacing: "0em"
    fontFeature: "tnum"
rounded:
  card: "20px"
  small: "15px"
  control: "12px"
  pill: "999px"
spacing:
  "1": "4px"
  "2": "8px"
  "3": "12px"
  "4": "16px"
  "5": "20px"
  "6": "24px"
  "8": "32px"
  "10": "40px"
  "12": "48px"
  "16": "64px"
components:
  button-primary:
    backgroundColor: "{colors.purple}"
    textColor: "{colors.dark-text}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "0 20px"
    height: "44px"
  button-secondary:
    backgroundColor: "transparent"
    textColor: "{colors.dark-text}"
    rounded: "{rounded.pill}"
    padding: "0 20px"
    height: "44px"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.lavender}"
    rounded: "{rounded.pill}"
    padding: "0 20px"
    height: "44px"
  button-ghost-hover:
    backgroundColor: "{colors.dark-field-hover}"
    textColor: "{colors.dark-text}"
  button-danger:
    backgroundColor: "transparent"
    textColor: "{colors.dark-danger}"
    rounded: "{rounded.pill}"
    height: "44px"
  button-sm:
    padding: "0 16px"
    height: "36px"
  icon-button:
    backgroundColor: "transparent"
    textColor: "{colors.dark-text}"
    rounded: "{rounded.pill}"
    size: "44px"
  icon-button-hover:
    backgroundColor: "{colors.dark-accent-soft}"
    textColor: "{colors.tomato}"
  input:
    backgroundColor: "{colors.dark-field}"
    textColor: "{colors.dark-text}"
    rounded: "{rounded.pill}"
    padding: "0 16px"
    height: "44px"
  textarea:
    backgroundColor: "{colors.dark-field}"
    textColor: "{colors.dark-text}"
    rounded: "{rounded.small}"
    padding: "12px 16px"
  switch-on:
    backgroundColor: "{colors.purple}"
    rounded: "{rounded.pill}"
    width: "48px"
    height: "28px"
  segmented-option-selected:
    backgroundColor: "{colors.dark-accent-soft}"
    textColor: "{colors.dark-text}"
    rounded: "{rounded.pill}"
    height: "36px"
  nav-link-current:
    backgroundColor: "{colors.dark-accent-soft}"
    textColor: "{colors.dark-text}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    height: "36px"
  section:
    backgroundColor: "{colors.dark-surface}"
    rounded: "{rounded.card}"
    padding: "24px"
  chip-accent:
    backgroundColor: "{colors.dark-accent-soft}"
    textColor: "{colors.tomato}"
    typography: "{typography.caption}"
    rounded: "{rounded.pill}"
    padding: "3px 10px"
  chip-purple:
    backgroundColor: "{colors.dark-purple-soft}"
    textColor: "{colors.dark-purple-text}"
    typography: "{typography.caption}"
    rounded: "{rounded.pill}"
    padding: "3px 10px"
  sheet:
    backgroundColor: "{colors.dark-surface-raised}"
    rounded: "{rounded.card}"
---

# Design System: deeplit® Robotics for Reachy Mini

## Overview

**Creative North Star: "The Living Instrument in a Quiet Control Room"**

deeplit® Robotics' app is deeplit.ai's own design system carried onto the robot: a midnight field, ink panels drawn with hairline borders, white Inter Tight headings over lavender DM Sans body copy, pill controls and 20 px cards. Talk is the one place that moves on its own: a presence of concentric rings, a halo and an orbit that breathe at rest and respond to the real voice level of the person and the robot. Every other page is a calm, exact control room in the same vocabulary, built from one set of components and reached from one menu.

Two accents carry all meaning. Tomato marks where you are and what is live. Purple marks what is switched on and what the robot itself perceives. The purple-to-tomato brand gradient joins them and is spent on two things only: the presence while the robot speaks, and the one primary action on a screen. The dark theme is deeplit.ai's own. The light theme is this app's addition: a cool mist ground with ink text and the same two accents, deepened where they sit on white so they stay legible.

Density is product-calm: a fixed rem scale (ratio about 1.17), a 4 px spacing unit, 44 px touch targets, content no wider than 68rem. Motion is short and functional (140 to 200 ms, one ease-out curve), and all of it turns off under reduced motion.

**Key Characteristics:**
- deeplit.ai's palette, fonts, radii and pill controls, pinned by the owner; dark is the default, light follows the device or `?theme=`.
- Tomato for current and live, purple for on and for the robot's perception, the gradient for presence and the one primary action.
- Three faces with fixed jobs: Inter Tight for display at 20 px and up, DM Sans for body and every control, Chivo Mono for measurements.
- Flat hairline cards; shadows only on things that float (sheets, toasts, the presence core, the primary button's glow).
- One menu everywhere: a menu button and full-screen sheet below 992 px, a pill navigation from 992 px.
- One continuous ambient motion, on Talk only.

## Colors

deeplit.ai's named palette, resolved into two themes through semantic tokens; components read only the semantic layer.

### Primary
- **Tomato** (`tomato`): the accent of place and liveness. The current page in the menu, the selected segment, icon-button hover and pressed, the listening rings and core, the speaking rings, a person on the Vision field, the conversation badge, the text caret. On light it renders as text in a deeper tomato (`light-accent-text`) for contrast; the fill stays the brand tomato.
- **Brand Purple** (`purple`): the accent of on-states and of the robot's own perception. Switches when on, the thinking orbit, the robot and the things it tracks on the Vision field, the presence rings at rest (mixed with the border), empty-state and row icon wells. As text it uses `dark-purple-text` / `light-purple-text`.

### Secondary
- **Brand Gradient** (`linear-gradient(153deg, purple 35%, tomato)`): not a color but the meeting of the two accents. Used only on the presence core while the robot speaks and on the one primary button per screen.

### Neutral
- **Midnight** (`midnight`): the dark page ground and the light theme's heading ink; also `theme-color`.
- **Ink surfaces** (`dark-surface`, `dark-surface-raised`, `dark-surface-sunken`): cards, sheets and toasts, and the Vision field's well, a step apart from midnight.
- **Lavender** (`lavender`): dark-theme body text. Headings and values are white (`dark-text`); hints and meta are `dark-text-muted`.
- **Line** (`line`): deeplit.ai's border grey, used at 30% for hairlines and 62% for strong borders.
- **Cool Mist** (`light-bg`, `light-surface`, `light-surface-sunken`): the light theme's ground, white cards and sunken wells. Light body text is `light-text-body`, muted is `steel`, borders are steel at 20% and 42%.
- **Field** (`dark-field`, `dark-field-hover`): the faint fill inside inputs, the nav track and segmented controls, and hover on rows and ghost buttons.

### Status
- **Success / Warning / Danger** (`dark-success` `#4fd1a5`, `peach`, `dark-danger`; light: `light-success`, `light-warning`, `light-danger`): notices, chips, status dots, the connection dot and the offline banner, each with a soft 9 to 16% fill. Focus is its own blue (`dark-focus` / `light-focus`), never an accent.

### Named Rules
**The Two Accents Rule.** Tomato means "here" or "live right now"; purple means "on" or "the robot sees this". A switch that is on is purple, never tomato; the page you are on is tomato, never purple.

**The Spent Gradient Rule.** The brand gradient appears on the presence while the robot speaks and on at most one primary button per screen. Never on text, borders, cards or backgrounds.

**The Semantic Layer Rule.** Components use `--bg`, `--surface`, `--text`, `--accent-text`, `--purple-text` and their kin, never a palette value or a literal, so both themes hold.

## Typography

**Display Font:** Inter Tight 500 to 600 (with ui-sans-serif, system-ui)
**Body Font:** DM Sans 400 to 500 (with ui-sans-serif, system-ui)
**Label/Mono Font:** Chivo Mono 400 (with ui-monospace, SF Mono, Menlo)

**Character:** deeplit.ai's pairing: a tight, confident grotesque for what you read first, a soft geometric sans for everything you read and touch, and a monospace that appears only where a number is being measured. All self-hosted, latin and latin-ext subsets.

### Hierarchy
- **Display** (500, 30 px, 1.2, -0.012em, Inter Tight): page titles (h1) and the sign-in heading.
- **State** (500, 30 px, 1.1, -0.02em, Inter Tight): the single word under the presence on Talk (ready, listening, thinking, speaking).
- **Headline** (500, 20 px, 1.2, Inter Tight): section titles (h2), the conversation log title, sheet titles at 24 px.
- **Title** (500, 17 px, DM Sans): h3 and h4, the personality name, menu labels, empty-state titles, page ledes.
- **Body** (400, 15 px, 1.6, DM Sans): running text; section descriptions cap at 60ch, empty text at 52ch.
- **Label** (500, 13.5 px, DM Sans): buttons, nav links, segmented options, field labels, hints, notices, toasts.
- **Caption** (500, 12 px, DM Sans): chips, the connection text, the "Reachy Mini" subtitle, log speaker names.
- **Measure** (400, 0.92em, Chivo Mono, tabular): levels, milliseconds, angles, counts, the conversation badge, numbered steps.

### Named Rules
**The Twenty Pixel Rule.** Inter Tight appears only at 20 px and up. Below that, headings and every control are DM Sans, where Inter Tight's tight spacing runs words together.

**The Controls Speak DM Sans Rule.** Buttons, inputs, nav, segmented options, chips and toggles are DM Sans 500, never the display face.

**The Measurement Rule.** Chivo Mono is for measured values only, always with tabular numerals and zero tracking. It is not a style for labels or decoration.

## Layout

A single-column page frame centered at 68rem (Talk widens to 80rem), side gutters of 16 px or the safe-area inset, 32 px top padding (48 px from 992 px) and 64 px plus the safe area at the bottom. Sections stack with 20 px between them; side-by-side sections use an auto-fit grid of columns at least 22rem wide, collapsing to one column on a phone. Inside a section: 24 px padding, 16 px between parts; rows run edge to edge in flush sections at a 60 px minimum height. Spacing comes from a 4 px unit (4, 8, 12, 16, 20, 24, 32, 40, 48, 64).

The header is 64 px, sticky, glassy (background at 72% with an 18 px blur), and gains a hairline only once the page scrolls. Breakpoints: 560 px (connection text appears), 640 px (sheets become centered panels), 992 px (pill navigation replaces the menu button; Vision goes two-column), 1200 px (nav items show words, icon-only from 992 to 1199 px).

Talk fills the first viewport: personality chip, the presence at about 76vw (capped at 22rem and 46dvh), the state word, the last lines of the conversation fading upward, and a bottom bar with language and the log.

## Elevation & Depth

Flat by default. Cards and rows sit on the ground with a hairline border and a one-step surface change; depth comes from tone, not shadow. A soft purple glow (`--bg-glow`) lies behind the top of every page. Shadows are reserved for things that float above the page, and the frosted header and menu sheet use backdrop blur instead.

### Shadow Vocabulary
- **Raised** (`0 12px 32px -12px rgb(0 0 0 / 0.6), 0 2px 6px -2px rgb(0 0 0 / 0.4)`; light: midnight at 18% and 8%): toasts and the presence core.
- **Overlay** (`0 24px 64px -16px rgb(0 0 0 / 0.75)`; light: midnight at 30%): sheets and dialogs.
- **Primary Glow** (`0 8px 24px -10px` purple at 65%, tomato on hover): the primary button only.
- **Focus Halo** (`0 0 0 3px` focus at 28%): inputs on focus.

### Named Rules
**The Floating-Only Rule.** A shadow means the thing is above the page: a sheet, a toast, the presence core. Cards never carry one.

## Shapes

deeplit.ai's three radii and nothing between: 20 px for cards, sections and sheets; 15 px for small cards, the menu list, text areas and chat bubbles; pill for every control (buttons, inputs, selects, segmented, nav, chips, toasts). Icon wells are 12 px rounded squares; icon buttons, avatars, status dots and the presence are circles. Borders are 1 px hairlines; the presence rings are 1.5 px. Icons are a single line set on a 24 grid with a 1.6 stroke and round caps, in currentColor.

## Components

One component library; pages compose these and do not invent another button, field or container.

### Buttons
- **Shape:** pill (999px), 44 px tall (36 px small), 20 px side padding, DM Sans 500.
- **Primary:** the brand gradient at 140% size with white text and the primary glow; on hover the gradient slides toward tomato and the glow turns tomato. One per screen at most.
- **Secondary:** transparent with a strong border; hover brightens the border to text color over a field fill.
- **Ghost:** lavender text, no border; hover fills with field-hover and whitens the text.
- **Danger:** danger text and a 55% danger border; hover fills danger-soft.
- **States:** press scales to 0.98 in 140 ms; disabled at 50% opacity; busy replaces the icon with a 16 px spinner at 80% opacity.

### Icon Buttons
- **Style:** 44 px circle with a hairline border (ghost variant borderless). Hover and pressed/expanded turn the ring tomato over tomato-soft with tomato icon.

### Chips and Status
- **Chips:** pill, 12 px DM Sans 500, hairline border; tones accent (tomato), purple, success, warning, danger, each a soft fill with a matching line.
- **Status dot:** an 8 px dot with a 3 px soft halo; warning pulses.

### Cards / Containers
- **Corner Style:** 20 px.
- **Background:** surface (ink on dark, white on light) on a hairline border; danger sections tint the border.
- **Shadow Strategy:** none (see Elevation).
- **Internal Padding:** 24 px; flush sections hold rows that run edge to edge.
- **Rows:** 60 px minimum, a 40 px icon well, title and meta, hairline dividers; the current row's title turns tomato.

### Inputs / Fields
- **Style:** pill, 44 px, field fill, hairline border, at least 16 px text (no zoom on iOS); textareas use the 15 px radius. Labels above in DM Sans 500 13.5 px, hints muted below.
- **Focus:** border turns focus blue with a 3 px focus halo.
- **Error / Disabled:** danger border and danger message; disabled at 55% opacity.

### Switches and Segmented Choices
- **Switch rows:** the whole row toggles. The switch is 48 x 28 with a 20 px thumb; on is solid purple with a white thumb sliding 20 px in 200 ms.
- **Segmented:** a pill track with 36 px options; the chosen option is tomato-soft with a tomato inset line, for 2 to 5 choices.

### Navigation
- **One menu, two forms.** From 992 px, a centered pill navigation in the header: 36 px links in DM Sans 500 13.5 px at 75% text; hover fills field-hover; the current page is tomato-soft with a tomato inset line and a tomato icon. Icons only between 992 and 1199 px.
- **Below 992 px:** a menu button opens a full-screen sheet over a frosted, 20 px blurred backdrop: a 15 px rounded list of rows, each a 42 px icon well, a 17 px label and a hint, rising 14 px with a 40 ms stagger. The current page's row is tomato-soft with tomato icon and label.
- **Header:** the deeplit® logo, a hairline, "Robotics" over "Reachy Mini", and a quiet connection dot (success; warning and pulsing when connecting or offline).

### Sheets and Toasts
- **Sheets:** native dialogs. A bottom sheet on a phone (20 px top corners, rising over 400 ms), a centered 34rem panel from 640 px (48rem large), entering with a 0.97 scale and 8 px lift in 200 ms; closing in 160 ms. Scrim of midnight with a 6 px blur.
- **Toasts:** pill, raised surface and shadow, bottom-centered, rising 12 px.

### Empty States and Skeletons
- **Empty:** a 44 px purple-soft icon well, a 17 px title, muted text up to 52ch, and the next action. Every empty state says what to do next.
- **Skeleton:** pill lines shimmering between field and field-hover.

### The Presence (signature)
Concentric rings, a halo, a thinking orbit and a core that is the mute button, driven by `conversation.level` per role.
- **Ready:** purple-tinted rings breathe on a 6 s cycle, staggered.
- **Listening:** rings turn tomato and draw inward with the person's voice; halo tomato; core border tomato.
- **Thinking:** rings purple; a purple-to-tomato conic orbit turns every 1.6 s.
- **Speaking:** rings tomato to purple from inside out and swell outward with the robot's voice; the core fills with the brand gradient.
- **Muted:** dashed rings at 22%, the core on field with a mic-off icon. **Connecting:** rings pulse. **Error:** the inner ring turns danger.
- **Reduced motion:** no scaling, breathing or turning; state shows by color and opacity only.

### Vision Field (signature)
A top-down field around the robot: the robot and its view in purple (its own perception), a person as a tomato dot with a soft halo, a thing as a purple ring; out-of-view tracks fade to 42% and dash.

## Do's and Don'ts

### Do:
- **Do** take every color, size, radius and duration from `tokens.css` and check both themes.
- **Do** use tomato for the current page, the selected option and what is live; purple for switches that are on and for what the robot perceives.
- **Do** keep the brand gradient to the speaking presence and one primary button per screen.
- **Do** set Inter Tight only at 20 px and up; DM Sans for body and every control; Chivo Mono with tabular numerals for measurements.
- **Do** time state changes at 140 to 200 ms on `--ease-out` (`cubic-bezier(0.16, 1, 0.3, 1)`), entrances at 400 ms, and keep the only continuous ambient motion on Talk.
- **Do** keep 44 px touch targets and visible focus outlines (2 px focus blue, 2 px offset).
- **Do** give every empty state a next action and every failed call a notice in its own part, leaving the rest of the page working.

### Don't:
- **Don't** add a second menu, a second button style or a new container; use the shared components.
- **Don't** put the gradient on text, borders or cards, or use more than one primary button on a screen.
- **Don't** set Inter Tight below 20 px or use it on controls.
- **Don't** use Chivo Mono for labels, names or decoration.
- **Don't** put shadows on cards, nest cards, or use side-stripe borders.
- **Don't** add eyebrow labels above headings or decorative motion; nothing moves on its own outside Talk.
- **Don't** use a modal where an inline control works.

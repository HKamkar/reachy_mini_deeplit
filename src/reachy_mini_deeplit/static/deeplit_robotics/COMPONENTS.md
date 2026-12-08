# deeplit® Robotics app: how pages are built

The robot's web app. Plain ES modules, no framework, no build step; served by the robot's Raspberry Pi. deeplit.ai's
design system (dark, the website's) plus a light theme. Everything here is ours; Pollen's page (`../js`, `../index.html`)
is not used by it.

## Files

- `index.html`, `app.js`: boot; the route table (each page loads when first opened).
- `core/`: `dom.js` (`h()`, `useStyle()`, `on()`), `rpc.js` (`call()`, `listen()`, `describeError()`, `connection`),
  `router.js`, `store.js` (`observable()`), `robot.js` (`personality`, `accessory`), `theme.js`, `format.js`,
  `icons.js` (`icon(name)`; the only icon set).
- `ui/`: the shared components. `controls.js`, `layout.js`, `overlay.js`, `shell.js` (header and the one menu).
- `styles/`: `tokens.css` (every colour, size, radius, duration), `base.css`, `components.css`, `shell.css`;
  `styles/pages/<page>.css`, one per page, loaded by the page itself.
- `pages/<page>.js`: one module per page.

## A page

```js
import { h, useStyle } from "../core/dom.js";
import { call, describeError, listen } from "../core/rpc.js";
import { pageHeader, section } from "../ui/layout.js";

export async function mount({ root, signal, params, navigate }) {
  await useStyle("/static/deeplit_robotics/styles/pages/example.css"); // only if the page needs its own CSS
  root.append(pageHeader("Example", { lede: "One sentence on what this page is for." }), section("Part", {}, ...));
  // fetch with call(); everything listening ends with `signal` (listen(method, fn, signal), on(el, type, fn, signal)).
}
```

- `call(method, params)` waits for the robot connection (the page may open before the app is up) and rejects with an
  RpcError; show `describeError(error)` to people. Never fail a whole page on one failed call: show the part's error
  in a `notice()` and keep the rest working.
- Show a `skeleton()` while a part loads, an `empty()` state that says what to do next when there is nothing.

## Components (use these; do not invent another button, field or container)

- `button(label, {variant: primary|secondary|ghost|danger, size: md|sm, icon, onClick})` with `.setBusy(bool, label)`.
  One `primary` per screen at most.
- `iconButton(icon, label, {onClick, variant: ring|ghost})`.
- `field(label, control, {hint})` with `.setError(msg)`; controls: `input({type, value, placeholder})`,
  `textarea({...})`, `select(options, {value})` (the element is `.control`).
- `toggle(title, {description, checked, onChange})`: a switch row; `onChange` may return a promise (reverts if it
  throws). `.set(bool)`, `.setDisabled(bool)`, `.setDescription(text)`.
- `segmented([{value, label, icon}], {value, onChange, label})` for 2-5 choices.
- `pageHeader(title, {lede, actions})`, `section(title, {description, actions, flush, id, tone: "danger"}, ...children)`,
  `grid(...sections)`, `rows(...row({lead, title, meta, trailing, onClick, href, current}))` (use `flush: true` on the
  section holding rows), `facts([[label, value]])`, `notice(text, tone)` with `.show(text, tone)` / `.clear()`
  (tones: info, success, warning, danger, busy), `chip(text, {tone, icon})`, `statusDot(text, tone)`,
  `empty({icon, title, text, action})`, `skeleton(lines)`, `avatar(src, {size})`, `actions(...buttons)`.
- `openSheet({title, description, content, footer, size})` returns `{close, closed}`; `confirm({title, message,
  confirmLabel, danger})` resolves true/false; `toast(message, {tone})`.
- Icons: `icon(name, {size})`, names in `core/icons.js`. Add a missing one there, same 24 grid and 1.6 stroke.

## Rules

- Colours, sizes, radii, durations only from `tokens.css` variables. Both themes must work.
- Fonts: headings Inter Tight (`--font-display`), body DM Sans, Chivo Mono (`.mono`) only for measurements.
- Copy: US English, sentence case, no emoji, no exclamation marks. The brand is written `deeplit®`; the product
  "deeplit® Robotics"; the robot "Reachy Mini". Say what a control does; errors say what failed and what to do.
- No eyebrow labels above headings, no gradient text, no side-stripe borders, no nested cards, no modals where an
  inline control works.
- Touch targets 44 px; everything keyboard reachable; never remove focus outlines.
- Motion: 140-200 ms, `--ease-out`; nothing decorative. Respect reduced motion (tokens do it for durations).
- Keep it light: no libraries, no images unless they carry content.

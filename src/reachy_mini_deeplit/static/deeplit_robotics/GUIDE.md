# deeplit® Robotics web app: how to develop and optimize it

The robot's own web app, served at `/` by the Reachy Mini Deeplit app on the robot's Raspberry Pi CM4 and opened on
phones, tablets and desktops (also inside Pollen's desktop app, which passes `?theme=dark|light`). Plain ES modules:
no framework, no build step, no npm packages at run time. deeplit.ai's design system with a light theme added.
Everything in this folder is ours; Pollen's page (`../js/`, `../index.html`) is not used and must not be edited.

Read this before changing anything here. `DESIGN.md` and `PRODUCT.md` at the repo root hold the design and product
record; this file is the working guide.

## 1. The ground rules

- **The robot is the server.** A Raspberry Pi CM4 that also runs speech, motion and vision. Every request, every
  poll and every byte costs it CPU. The phone is a mid-range one on home Wi-Fi.
- **Pollen's files change only by hooks** (repo `AGENTS.md`). The web app needs one: `console.py` serves this
  folder's `index.html` at `/`. Everything else lives here, in `deeplit_robotics/` (Python) and in
  `tests/deeplit_robotics/`.
- **One way to do each thing.** Use the shared components and layouts (section 4); a page never re-creates a
  button, a field, a card or a layout, and never reaches into a component's insides from its own CSS.
- **Both themes, every size.** Check dark and light, a 320 px phone and a wide desktop, and Safari (WebKit), before
  calling anything done.

## 2. Run it and look at it

On the build VM (see `agents.local.md`: port 8000 belongs to the website project, so the simulator uses 8700):

```bash
cd /home/kamkar/projects/reachy-mini && REACHY_MINI_PORT=8700 scripts/sim.sh            # the simulator, in background
```

```bash
cd apps/reachy_mini_deeplit && REACHY_MINI_INSTANCE_PATH=/tmp/rm-instance \
  HF_REALTIME_CONNECTION_MODE=deployed .venv/bin/python run_app.py                         # the app, at :7860
```

where `run_app.py` (keep it outside the repo) is:

```python
import sys
sys.argv = [sys.argv[0]]
from reachy_mini_deeplit.main import ReachyMiniDeeplit
app = ReachyMiniDeeplit()
app.daemon_on_localhost = True
app.wrapped_run(host="localhost", port=8700)
```

- The page answers at once; the app's own routes (the RPC methods, the file delivery in section 7) arrive a few
  seconds later, when the console has started. Check headers after that.
- The simulator has no camera, microphone or NFC reader: Live vision says "not installed", the reader check is slow
  (about 1 s), and voices never arrive. Fake what a page needs by intercepting the WebSocket in the test browser.
- Files are served from the source tree: edit, reload (no build, no restart for static files; restart the app for
  Python changes).
- **The component library**, `/static/deeplit_robotics/library.html` (`?theme=light|dark`), draws every shared
  component and layout with the real code in every variant, size and state. Look at a change there first. A test
  fails when an export of `ui/` is missing from `pages/library.js`.
- Screenshots and checks: Playwright with the browsers on this VM
  (`/home/kamkar/projects/website/node_modules/playwright-core`; Chromium and WebKit are installed). Use WebKit for
  Safari: the owner uses Safari on a MacBook and iPhone, and Safari bugs were found that Chromium does not have.

## 3. Files

- `index.html`: the shell's markup, the theme set before first paint, `modulepreload` for the boot graph.
- `app.js`: boot (connection, robot state, shell, router) and the route table. Old addresses redirect through the
  router's `redirects` (`#/speakers`, `#/tools` -> Settings).
- `core/`: `dom.js` (`h()`, `s()`, `on()`, `useStyle()`, `uid()`, `scrollToEl()`, `WIDE_SCREEN`), `rpc.js`
  (`call()`, `listen()`, `whenQuiet()`, `describeError()`, `connection`), `router.js`, `store.js` (`observable()`),
  `robot.js` (`personality`, `accessory`), `theme.js`, `format.js`, `icons.js` (`icon(name)`: the only icon set),
  `install.js`.
- `ui/`: the shared components: `controls.js`, `layout.js` (containers, page layouts, `brandMark()`), `overlay.js`
  (sheets, confirm, toasts), `shell.js` (header and the one menu).
- `styles/`: `tokens.css` (every colour, size, radius, duration, both themes), `base.css` (elements),
  `components.css` (the components and layouts), `shell.css` (header and menu). All in `@layer tokens, base,
  components, pages`.
- `pages/<page>.js` and `pages/<page>.css`: one module per page, its CSS beside it, loaded by the page itself.
  `settings-speakers.js` and `settings-tools.js` are Settings sections in their own modules.
- `sw.js`: the service worker (served at `/sw.js` by `deeplit_robotics/app_routes.py` with the version filled in).
- `fonts/`, `img/`, `av/`: see `fonts/LICENSE.md` and `img/SOURCES.md` for where each came from and how it was cut.
- `library.html`, `sign-in.html`: standalone pages (the library; the sign-in designed ahead of need, not wired).

Wheel paths must stay within **71 characters** (Pollen's Windows limit, `tests/test_profile_paths.py`): that is why
avatars live in `av/` and fonts have short names.

## 4. Build a page

```js
import { h, useStyle } from "../core/dom.js";
import { call, describeError, listen } from "../core/rpc.js";
import { notice, pageHeader, section, skeleton, split } from "../ui/layout.js";

export async function mount({ root, signal, params, navigate }) {
  await useStyle("/static/deeplit_robotics/pages/example.css"); // only if the page needs its own CSS
  const body = h("div", {}, skeleton(3));
  root.append(
    pageHeader("Example", { lede: "One sentence on what this page is for." }),
    split({ side: [section("Controls", {}, body)], main: [section("The view", {}, skeleton(6))] })
  );
  try {
    const data = await call("example.get");
    if (signal.aborted) return;
    body.replaceChildren(/* ... */);
  } catch (error) {
    body.replaceChildren(notice(`Could not load this: ${describeError(error)}`, "danger"));
  }
  listen("example.changed", (payload) => {/* ... */}, signal); // everything that listens ends with `signal`
}
```

- `call(method, params)` waits for the connection (a page may open before the app is up) and rejects with an
  RpcError; show `describeError(error)` to people. One failed call never fails the page: show that part's error in
  a `notice()` and keep the rest working.
- A `skeleton()` while a part loads; an `empty()` that says what to do next when there is nothing.
- Add the route to `ROUTES` in `app.js` and the menu item to `MENU` in `ui/shell.js` (a test checks they match).

### Page layouts (every page body is one of these)

- `stack(...sections)`: sections one under another.
- `grid(...sections)`: cards side by side, stacking on a phone (Accessory).
- `split({ lead, side, main, className })`: a narrow column of controls beside a wide view (Vision). `lead` opens
  the main column on a wide screen and comes first of all on a phone; without it the side column comes first.
- `indexed(sectionIndex(entries, { label, signal }), stack(...))`: a long page with a sticky index on a wide screen
  (Settings). Entry ids are the sections' element ids; call `.refresh()` when sections arrive, `.drop(id)` to remove
  one. On a phone the index is hidden and does no work.

Talk and Personalities have bespoke layouts of their own (the presence instrument, the card gallery).

### Components (use these; do not invent another)

- `button(label, {variant: primary|secondary|ghost|danger, size: md|sm, icon, onClick})`, `.setBusy(bool, label)`.
  One `primary` per screen at most. `iconButton(icon, label, {onClick, variant: ring|ghost, pressed})`.
- `field(label, control, {hint, aside})`, `.setError(msg)`. `aside` sits beside the control (below it on a phone).
  Controls: `input({type, value, placeholder})`, `textarea({...})`, `select(options, {value})` (element `.control`).
- `toggle(title, {description, checked, onChange})`: a switch row; `onChange` may return a promise (reverts if it
  throws). `.set(bool)`, `.setDisabled(bool)`, `.setDescription(text)`.
- `segmented([{value, label, icon}], {value, onChange, label})` for 2-5 choices.
- `pageHeader(title, {lede, actions})`, `section(title, {description, actions, flush, id, tone: "danger"}, ...)`,
  `rows(...row({lead, title, meta, trailing, onClick, href, current}))` (in a `flush: true` section), `facts([[label,
  value]])`, `notice(text, tone)` with `.show()` / `.clear()` (info, success, warning, danger, busy),
  `chip(text, {tone, icon})`, `statusDot(text, tone)`, `empty({icon, title, text, action})`, `skeleton(lines)`,
  `avatar(src, {size})`, `actions(...buttons)`, `brandMark({robot})` (the logo lockup, in a `.brand` container).
- `openSheet({title, description, content, footer, size})` returns `{close, closed}`; `confirm({title, message,
  confirmLabel, danger})` resolves true or false; `toast(message, {tone})`.
- `icon(name, {size})`, names in `core/icons.js`. Add a missing icon there: same 24 grid, 1.6 stroke.
- Need something new? Add it to `ui/` and `components.css`, draw it in `pages/library.js`, then use it.

## 5. Styling rules

- Colours, sizes, radii, durations only from `tokens.css` variables (a test checks every `var()` is defined).
- **Page CSS styles only its own page.** A page's stylesheet stays loaded after you leave the page, so a page rule
  that names a shared class (Vision once called its map `.field`, and every text box in the app broke after a visit
  to Vision) changes the whole app. Every page rule starts from a class or id of its own page; shared classes appear
  only inside it. A test checks. Need a component to look different? Give the component an option.
- Fonts: Inter Tight (`--font-display`) for headings from 20 px, DM Sans (`--font-body`) below, Chivo Mono (`.mono`)
  only for measurements. The font files are cut to the weights used, **400 and 500** (a test checks): another weight
  needs the font cut again (section 7).
- The one breakpoint is **992 px** (menu bar and columns from there). CSS media queries repeat `992px`; in
  JavaScript use `WIDE_SCREEN` from `core/dom.js`. Smaller tweaks use 640 px.
- The logo: `brandMark()` and `.brand__logo` (`--logo-height`, `--logo-aspect`). Its box is cropped so the purple
  square is exactly centred; "Robotics" takes the wordmark's colour (`--brand-ink`). Owner-supplied files: never
  redraw or recolour them.
- Copy: US English, sentence case, no emoji, no exclamation marks. The brand is written `deeplit®`; the product
  "deeplit® Robotics"; the robot "Reachy Mini". Controls say what they do; errors say what failed and what to do.
- No eyebrow labels above headings, no gradient text, no side-stripe borders, no nested cards, no modals where an
  inline control works.
- Touch targets 44 px; everything keyboard reachable; never remove focus outlines (Safari shows a ring for
  programmatic focus after a click: focus a container instead, as the phone menu does).
- Motion: 140-200 ms, `--ease-out`, nothing decorative; respect reduced motion (durations drop to 0 in tokens;
  infinite animations need their own `prefers-reduced-motion` rule).

## 6. Performance rules

The numbers to keep (section 8 says how to measure): a phone's first visit at most about 180 kB per page, a repeat
visit under 10 kB, first paint under 0.6 s and largest paint under about 1.2 s with the CPU slowed 4x, blocking time
under 150 ms, idle CPU under 1%.

- **Load only what the page needs.** Pages and their CSS load on first open (the router's `import()`); heavy
  sections in their own modules (Settings' speakers and tools). Start a module's `import()` and its `useStyle()`
  together, before awaiting anything, so they do not wait on each other.
- **The robot answers one connection's calls strictly in turn** (Pollen's `JsonRpcServer`). One slow call delays
  every call behind it. So: no slow calls at page start; background checks wait for `whenQuiet()` (the NFC reader
  check, about 1 s without a reader, made every page wait a second before it did); share one request between
  sections (Settings' `getStatus()`); never call the same method twice for one view.
- **Poll slowly and only when seen.** 2 s while something is running, 5 s otherwise; stop when the tab is hidden
  (`visibilitychange`) and when the page closes (`signal`). Prefer the robot's pushed events (`listen()`).
- **Hot paths do the least.** Talk gets a voice level 15 times a second: it writes the level once per animation frame,
  only when it changes visibly, onto the four elements that move, never onto a container (a custom property on a
  container restyles everything inside it). Scroll handlers go through `requestAnimationFrame` and skip work that
  cannot be seen (the section index on a phone).
- **Animate only `transform` / `translate` / `scale` / `rotate` and `opacity`.** Anything else repaints every frame
  on the phone (the loading shimmer used `background-position`: now a sliding band). Infinite animations only while
  something is really happening.
- **Every listener, timer and observer ends with the page**: pass `signal` (`on()`, `listen()`, `sectionIndex`), or
  clear it on `signal`'s abort.
- **Images:** only when they carry content; WebP (avatars 4-6 kB each); `loading="lazy"` (a hidden list's images
  never download, which is right); exact sizes in `width`/`height`.
- **Fonts:** self-hosted woff2, cut to Latin subsets and the weights used; `unicode-range` splits the extended set
  into a file that loads only when such characters appear.
- **No libraries, no build.** A dependency must earn its bytes on the robot.

## 7. How the robot delivers the files

- **Caching and compression** (`deeplit_robotics/static_delivery.py`). Pollen's SDK marks every answer
  `Cache-Control: no-store`, so a phone used to download the whole app on every visit. For `/` and
  `/static/deeplit_robotics/` the middleware answers `no-cache` with the file's ETag instead: the browser keeps the
  files and asks each time whether they changed ("304 not modified", a few hundred bytes), so a release is picked up
  at once. Text files (js, css, svg, html, json, manifest) go gzip-compressed, each compressed once and kept in
  memory. Fonts and images are already compressed. Pollen's own files keep `no-store`.
- **No version in file names.** There is no build step to add hashes, so files are checked, not cached forever. If
  that ever matters, put the version in the URL of `app.js` and the stylesheets in `index.html`.
- **The service worker** (`sw.js`) runs only on https or localhost, so not on `http://reachy-mini.local:7860`.
  When it runs it caches the shell per app version (new release, new cache). On the robot today, HTTP caching
  (above) does the work.
- Check from the shell:

```bash
curl -s -o /dev/null -D - -H "Accept-Encoding: gzip" localhost:7860/static/deeplit_robotics/styles/components.css | grep -i "cache-control\|content-encoding\|etag"
```

- **Re-cut a font** after a new weight is needed (from the original Google Fonts file, kept outside the repo):

```bash
uv run --no-project --with fonttools --with brotli python -c "from fontTools.ttLib import TTFont; from fontTools.varLib import instancer; f=instancer.instantiateVariableFont(TTFont('InterTight-latin.woff2'), {'wght': 500}); f.flavor='woff2'; f.save('inter.woff2')"
```

  Then check the glyphs match at the weights used (draw the same text with the old and new font on a canvas and
  compare pixels) and update `fonts/LICENSE.md`.
- **Convert an image** to WebP: draw it on a canvas in headless Chromium and `toDataURL("image/webp", 0.9)`;
  compare old and new side by side at display size before switching.

## 8. Measure

```bash
PLAYWRIGHT=/home/kamkar/projects/website/node_modules/playwright-core node scripts/ui_perf.cjs
```

`scripts/ui_perf.cjs` opens each page like a phone meets the robot (390 px, plain http, no service worker, CPU
slowed 4x) and reports: bytes and requests of the first visit, first paint, largest paint, blocking time, CPU while
idle for 10 s, memory, DOM size, and a repeat visit's bytes and "not modified" answers; then the CPU Talk uses while
someone speaks. Read it with care:

- Runs vary by 20-50% on this VM: run twice and compare like with like.
- A repeat visit's extra requests on Memory and Vision are avatars the first visit never asked for (they sit in a
  hidden list), not cache misses.
- The VM's headless browsers have no GPU: painting lands on the CPU, so "while someone speaks" overstates a phone.
- On the robot itself: `UI_URL=http://reachy-mini.local:7860` (from a machine on its network).

Measured 2026-12-09 on the simulator (4x slower CPU):

| Page | First visit | Repeat visit | First paint | Largest paint | Blocking |
|---|---|---|---|---|---|
| Talk | 101 kB | 5 kB | 0.32 s | 0.92 s | 12 ms |
| Personalities | 180 kB | 8 kB | 0.38 s | 1.01 s | 4 ms |
| Memory | 99 kB | 5 kB* | 0.44 s | 1.16 s | 16 ms |
| Vision (1.8.2: gaze, trails) | 121 kB | 6 kB* | 0.34 s | 1.00 s | 76 ms |
| Settings | 132 kB | 6 kB | 0.30 s | 0.76 s | 51 ms |
| Accessory | 111 kB | 5 kB | 0.57 s | 0.88 s | 17 ms |
| Sign-in | 87 kB | 3 kB | 0.45 s | 0.45 s | 36 ms |

\* not counting the hidden list's avatars. Before the 2026-12-09 work: 181-434 kB on every visit, first and repeat.

Tried and not kept (no measurable gain): `content-visibility: auto` on Settings' sections; `will-change` on Talk's
rings. Not done yet: Settings could load its Tools sections only when they come near the screen; the reader check
could answer from the robot's last reading instead of asking the reader each time (that is Pollen's code); one
shimmer layer per skeleton instead of one per line.

## 9. Before calling it done

1. `.venv/bin/pytest -q` (runs our tests and the few of Pollen's we depend on; `testpaths` in `pyproject.toml`).
2. The library page in both themes; every changed page at 390 px and 1440 px in WebKit and Chromium; no console
   errors, no horizontal scroll.
3. `scripts/ui_perf.cjs` for the pages you touched: no number in section 8 worse than before without a reason.
4. Release only on the owner's word (`scripts/release.py`); the robot gets the change only through a release.

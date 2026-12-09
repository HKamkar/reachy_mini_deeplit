# Images

- `logo-on-dark.svg`: deeplit's dark-mode logo (white wordmark, purple symbol with a white star), given by the owner
  2026-12-09; its viewBox cropped to the drawing.
- `logo-on-light.svg`: deeplit's light-mode logo (purple #732cff wordmark, white symbol star), given by the owner
  2026-12-09; its viewBox cropped to the drawing.
- `symbol.svg`: deeplit.ai's purple symbol (`public/images/brand/deeplit-symbol-purple.svg`), the star alone: on the
  sign-in page's white disc.
- `mark.svg`: the symbol from the owner's logo (purple rounded square, white star), cut out of `logo-on-light.svg`:
  the browser-tab icon and the manifest's vector icon.
- `icon-192.png`, `icon-512.png` (that rounded square on transparent), `icon-180.png` (iOS, full-bleed purple: iOS
  rounds the corners) and `icon-maskable-512.png` (full-bleed, the star inside the 80% safe circle): rendered from
  `mark.svg` with headless Chromium, 2026-12-09.
- `../av/*.webp` (the avatars, in `static/deeplit_robotics/av/` to stay inside Pollen's 71-character wheel path
  limit): Pollen Robotics' personality drawings (`static/avatars/*.svg`), rendered to 128 px with headless Chromium
  (2026-12-08) and encoded as WebP at quality 0.9 (2026-12-09); 67 kB for all 15 (PNG 161 kB, the SVGs 1.7 MB).

# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Plain JavaScript, native ES modules, no framework and no build step; a shared component library of our own (custom
elements and plain functions) on design tokens in CSS (owner, 2026-12-08: "Yes, plain JS"). Served as static files by
the app on the robot's Raspberry Pi CM4; rendered in the visitor's phone or laptop browser. The page talks to the
robot only through the app's JSON-RPC websocket (`/rpc`).

## Users

Other Reachy Mini owners who install deeplit® Robotics' app on their robot (owner, 2026-12-08: "Product for
buyers"), and the people in their home. They open the page on a phone or laptop on the same network as the robot,
first to set the robot up, then to talk to it and to look after what it remembers, hears and sees.

## Product Purpose

deeplit® Robotics' conversation app for the Reachy Mini robot: the robot talks, moves, remembers each personality's
conversations and household facts, tells 2-3 voices apart, and sees people and objects with its own processor. The
web app is where the owner starts and watches conversations, chooses personalities, manages memory, voices, vision,
tools and settings. Success: a new owner gets the robot talking without help, and the page makes the robot feel like
a finished product.

## Positioning

Built on Pollen Robotics' open conversation app, extended by deeplit® Robotics: memory per personality, telling voices
apart, live vision on the robot's own board (no picture leaves the robot), and its own speech services. The web app is
to become fully deeplit® Robotics' own, separate from Pollen's page (owner, 2026-12-08: "we want to seprate our app
from pollen app in future").

## Operating Context

- The robot (Reachy Mini Wireless) runs the app on a Raspberry Pi CM4: little CPU and memory; the page must be light
  to serve. It is reached at `http://reachy-mini.local:7860` (plain http on the home network), can be added to a
  phone's home screen, and is also embedded in Pollen's desktop Reachy Mini app (which passes `?theme=dark|light`).
- Pages: Talk (live state of the conversation, microphone, conversation log, personality, language), Personalities,
  Memory, Vision, Settings (connection, deeplit® Robotics services, voices in the room, speech, movement, tools and
  tool sources, start with the robot), Accessory (only with an NFC reader).
- About 50 JSON-RPC methods and three pushed events (`conversation.activity`, `conversation.personality`, `rfid.tag`).

## Capabilities and Constraints

- One menu with the same items on every page; on a phone a menu button opening a full-screen sheet, from 992 px a
  pill navigation (owner, 2026-12-08).
- Dark and light themes: dark from deeplit.ai, light designed from deeplit.ai's colours, following the device setting
  and `?theme=` (owner, 2026-12-08).
- Header: deeplit® logo with "Robotics", "Reachy Mini" as subtitle; tab title "Reachy Mini · deeplit® Robotics";
  home-screen name "deeplit® Robotics" (owner, 2026-12-08).
- Code lives only in the extension folders (`static/deeplit_robotics/`); Pollen's files change only by one-line hooks.
- Optimized and efficient: small JS and CSS, self-hosted fonts, no runtime dependencies, nothing heavy on the Pi.

## Brand Commitments

- deeplit.ai's design system (source: `~/projects/website`, `src/app/globals.css`, `STANDARD.md`): its tokens, fonts
  (Inter Tight, DM Sans, Chivo Mono), components and motion rules (owner, 2026-12-08: "read deeplit.ai, use same
  design system").
- The brand is written `deeplit®` (lowercase, ®) per deeplit.ai's `content/VOICE.md`; the product is "deeplit®
  Robotics". US English, sentence case, no emoji or exclamation marks.
- Logo: `~/projects/website/public/images/brand/logo.svg`; symbol `deeplit-symbol-purple.svg`.
- Pollen's personality avatars (`static/avatars/*.svg`) are Pollen's art for Pollen's personalities.

## Evidence on Hand

No testimonials, customer names, prices or benchmarks exist for the app; none may be invented.

## Product Principles

1. The robot is the star: the page shows its state clearly and gets out of the way.
2. A first-time owner can set it up alone; every empty state says what to do next.
3. Light on the robot: every byte served by the Pi earns its place.
4. Same place, same thing: one menu, one set of components, everywhere.
5. Ours, not Pollen's: built so Pollen's page can be dropped entirely.

## Accessibility & Inclusion

Keyboard reachable, visible focus (never outline:none), reduced motion respected, readable contrast in both themes,
touch targets of 44 px on phones.

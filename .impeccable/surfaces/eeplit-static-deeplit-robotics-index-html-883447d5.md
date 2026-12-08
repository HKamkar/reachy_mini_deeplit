---
version: 1
slug: "eeplit-static-deeplit-robotics-index-html-883447d5"
primary_target: "src/reachy_mini_deeplit/static/deeplit_robotics/index.html"
related_targets: []
---

# Surface: Reachy Mini web app (deeplit® Robotics)

Scope: the whole app served at `/` by the robot (Talk, Personalities, Memory, Speakers, Vision, Tools, Settings,
Accessory). Mode: Operate. Audience: owners of a Reachy Mini who bought deeplit® Robotics' app, and their household,
on a phone or laptop on the home network. Constraints: plain ES modules, no build, served by a Raspberry Pi CM4;
deeplit.ai's design system pinned by the owner, light theme added; one menu on every page (menu button + sheet on a
phone, pill nav from 992 px).

## Direction contract

THESIS: The robot's presence is the product. Talk is one living instrument, not a dashboard of cards: concentric
orbits that breathe with the robot's and the person's real voice level (conversation.level), the words arriving
underneath. Every other page is a calm, exact control room in the same vocabulary. Refuses the category default of a
header, a grid of equal cards and a centred mic button.

OWN-WORLD: deeplit.ai's midnight #000220 field, ink #0e0f2b panels on hairline line/69 borders, radius 20/15/pill;
white Inter Tight headings, lavender DM Sans body, Chivo Mono only for measurements (levels, ms, angles, counts).
Tomato marks where you are and what is live; the purple-to-tomato gradient is reserved for the presence and the one
primary action per screen. Light theme: a cool mist ground with ink text, same accents. Lucide-weight 1.6 line icons.

STORY: The owner sees at a glance whether the robot is ready, listening, thinking or speaking, talks, reads what was
said, and reaches any page from the same menu; a new owner is led from an empty state to a working robot.

FIRST VIEWPORT (Talk, phone 390x844): 64 px header (deeplit® logo + Robotics, "Reachy Mini" beneath, menu button
right); personality chip below; the presence instrument centred at about 78% of the width, its core is the mute
button; the state word under it in Inter Tight 28 px; the last two lines of the conversation fading upward under
that; a bottom bar with language and the conversation log. Primary action: the instrument core (mute/unmute).

FORM: Operate app shell with one navigation component; position 1 of 1. Signature interaction: the presence reacts in
real time to conversation.level per role (user rings tighten in tomato while listening, a purple orbit turns while
thinking, rings swell with the robot's voice while speaking); motion grammar: 200 ms ease-out state changes, one
continuous ambient motion only on Talk, all motion off under prefers-reduced-motion. Vision: a top-down field around
the robot placing each tracked person or thing at its angle. seed: none (pinned) for the world and shell: "read deeplit.ai, use same design system"; "Menu button +
sheet"; "Add a light theme too"; "deeplit® logo + Robotics". Talk's presence composition was not rolled: the owner
left the composition to the build ("make a modern web app that shows what an incredible web designer you are ...
go all out"); shown to the owner in screenshots, then pinned by the owner's answer "Keep it" (2026-12-08) to "Keep this design for
Talk?".

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

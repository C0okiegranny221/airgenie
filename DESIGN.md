---
name: AirGenie
description: A bilingual station name board you can talk to.
colors:
  board-yellow: "#F2C200"
  board-yellow-deep: "#D9AE00"
  ink: "#111111"
  paper: "#FFFFFF"
  signal-go: "#1F7A3D"
  signal-go-deep: "#17602F"
  signal-live: "#D7261E"
  signal-live-deep: "#B01E17"
  ink-soft: "#3B3B3B"
  on-yellow-soft: "#4A3C00"
  on-black-soft: "#C9C3B0"
  old-row-yellow: "#D9C26A"
typography:
  board-deva:
    fontFamily: "Anek, system-ui, sans-serif"
    fontSize: "clamp(3rem, 10.5vw, 6rem)"
    fontWeight: 750
    lineHeight: 1.12
    letterSpacing: "0em"
  board-latin:
    fontFamily: "Anek, system-ui, sans-serif"
    fontSize: "clamp(2.6rem, 10vw, 6rem)"
    fontWeight: 800
    lineHeight: 0.92
    letterSpacing: "0.04em"
  section-title:
    fontFamily: "Anek, system-ui, sans-serif"
    fontSize: "clamp(2rem, 4.2vw, 3.25rem)"
    fontWeight: 800
    lineHeight: 1.05
    letterSpacing: "-0.01em"
  figure:
    fontFamily: "Anek, system-ui, sans-serif"
    fontSize: "clamp(2rem, 4.4vw, 3.5rem)"
    fontWeight: 800
    lineHeight: 1
    letterSpacing: "-0.01em"
  body:
    fontFamily: "Anek, system-ui, sans-serif"
    fontSize: "1.0625rem"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0em"
  label:
    fontFamily: "Anek, system-ui, sans-serif"
    fontSize: "0.78rem"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "0.06em"
rounded:
  tag: "4px"
  ticket: "8px"
  plate: "10px"
  pill: "999px"
spacing:
  "1": "4px"
  "2": "8px"
  "3": "12px"
  "4": "16px"
  "5": "24px"
  "6": "32px"
  "7": "48px"
  "8": "72px"
components:
  plate-go:
    backgroundColor: "{colors.signal-go}"
    textColor: "{colors.paper}"
    rounded: "{rounded.plate}"
    padding: "24px"
  plate-go-hover:
    backgroundColor: "{colors.signal-go-deep}"
  plate-talk:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.board-yellow}"
    rounded: "{rounded.plate}"
    padding: "24px"
  plate-recording:
    backgroundColor: "{colors.signal-live}"
    textColor: "{colors.paper}"
    rounded: "{rounded.plate}"
  plate-stop:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.signal-live-deep}"
    rounded: "{rounded.plate}"
    padding: "12px 24px"
  ticket:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.ticket}"
    padding: "12px 16px 12px 26px"
  ticket-hover:
    backgroundColor: "{colors.board-yellow}"
  pin:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.pill}"
    padding: "2px 9px"
  pin-key:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.board-yellow}"
    rounded: "{rounded.pill}"
  tag-ok:
    backgroundColor: "{colors.signal-go}"
    textColor: "{colors.paper}"
    rounded: "{rounded.tag}"
  tag-bad:
    backgroundColor: "{colors.signal-live}"
    textColor: "{colors.paper}"
    rounded: "{rounded.tag}"
---

# Design System: AirGenie

## Overview

AirGenie's site is an Indian railway or airport name board you can talk to. Chrome-yellow enamel boards carry black lettering. Every important label is set twice, Devanagari above Latin, because speaking Hinglish is the product. The page has one board at the top (the name), a working call console bolted directly under it, and then alternating board panels: a black timetable of demo bookings, a white railway line diagram of the pipeline, and a yellow distance board of measured results.

The world is signage, not decoration: plates are buttons, tickets are sample questions, pins carry measurements, and state is shown with a sign glyph as well as a colour.

## Colors

Three inks carry the page: board yellow, ink black and paper white. Two signal colours have one job each: green means go (start, your turn, local), red means live or stop (recording, hang up, cloud, cancelled). No other hues.

- Yellow owns whole regions (the name board, the results board, the agent's reply rows), never small accents scattered on white.
- Secondary text on yellow uses `on-yellow-soft` (a dark olive tinted from the yellow), and on black `on-black-soft`. Never use plain grey on a coloured ground.
- Older conversation rows step down to `old-row-yellow` with soft text, so the newest row is always the brightest and boldest.

## Typography

One family, Anek (Devanagari and Latin), self-hosted as variable fonts with width and weight axes. Width is the expressive axis: signage lines run wide (112–125%), and body text stays at 100%.

- The board name sets the Devanagari line at 750 weight with 112% width, and the Latin line in uppercase at 800 weight with 125% width and +0.04em tracking. Display text is capped at 6rem.
- Section titles are two-line headings, Devanagari then Latin, both large. They are one heading, not a label plus a heading.
- Small uppercase tracked labels appear only as table headers and ticket language tags, never above a heading.
- Figures use tabular numerals.

## Layout

- A full-bleed name board, then the console in a 2-column grid (controls 280–360px, conversation board fills the rest), max width 1320px. It collapses to one column below 860px.
- Sections alternate grounds (white, black, white, yellow, black) with 6px black rules where boards meet.
- The pipeline is a horizontal railway line with stops at 6 across. It becomes 3 across without the line below 1080px, and a single column below 640px.
- Below 860px the bookings table becomes stacked rows.
- Spacing scale: 4, 8, 12, 16, 24, 32, 48, 72px. Sections use 72px vertical padding.

## Elevation & Depth

The page is almost flat, like enamel on a wall. Only the push plates lift, with a soft offset shadow (`0 10px 22px -12px rgba(17,17,17,.55)`) that compresses when pressed. Borders do the separating: 4px for plates, inputs and panels, 6px for boards, 2px for tickets and pins.

## Shapes

- Plates have 10px radius, tickets 8px, tags 4px, and timing pins and stop times are full pills.
- Board corners carry flat bolt marks (a black disc with a yellow ring), never shaded metal.
- Tickets carry a dashed perforation line inside the left edge.
- Railway stops are 30px rings on a yellow track; the one cloud stop uses a double ring.

## Components

- **Plate** (`.plate`): the primary action, an enamel push button with an icon and two-line bilingual label. Modes: go (green, start call), talk (black with yellow text), recording (red), busy (white, muted). Stop plates are white with a red border and turn red on hover.
- **Signal** (`.signal`): the status sign above the plate. It shows the state with a glyph (phone, mic, dots, speaker) plus colour: idle green, recording red with a pulsing glyph, working yellow with a blinking glyph, speaking black.
- **Conversation board** (`.turns`): a black panel; caller rows are white, agent rows yellow. A new row flips down into place, and earlier rows fade to old-row yellow.
- **Timing pins** (`.pin`): measurements pinned under each reply. The key pin (inverted) is "Voice back in"; dashed pins list the tools checked.
- **Ticket** (`.ticket`): a sample question that sends itself when tapped.
- **Timetable** (`.tt`): a black board of demo bookings with yellow PNRs, status tags and outline Ask buttons.
- **Distance board** (`.plates`): results as rows with the label on the left and a big tabular figure on the right, plus a one-line basis under each.

Motion: one authored moment, the flip-down of new conversation rows (clip-path plus rotateX, 0.5s, ease-out `cubic-bezier(.16,1,.3,1)`), plus state pulses on the signal glyph. All of it is off under `prefers-reduced-motion`.

## Do's and Don'ts

- Do set every key label twice, Devanagari over Latin.
- Do let yellow own whole boards.
- Do show measured numbers with their basis next to them.
- Do keep green for go/local and red for live/stop/cloud only.
- Don't add new hues, gradients, glass or glowing waveforms.
- Don't add small tracked labels above headings.
- Don't fake material with shading (bevelled rivets, embossed enamel). Keep the board flat and the bolts geometric.
- Don't use IndiGo's logo, colours or type, or anything that reads as an official IndiGo property.

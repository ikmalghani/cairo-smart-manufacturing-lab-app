---
name: UTM station
description: Dark graphite workstation for the sorting-station camera, stacklight, and NOREAD responder.
colors:
  sidebar: "#0f0f10"
  page: "#141415"
  card: "#19191b"
  raised: "#232325"
  raised-hover: "#2a2a2d"
  ink: "#ededed"
  ink-hover: "#ffffff"
  secondary: "#a1a1a6"
  muted: "#85858b"
  hairline: "rgba(237, 237, 237, 0.08)"
  accent: "#3b82f6"
  signal: "#38bdf8"
  lamp-green: "#4cc38a"
  lamp-amber: "#e5a93c"
  lamp-red: "#e5484d"
  scrim: "rgba(0, 0, 0, 0.45)"
  selection: "rgba(59, 130, 246, 0.35)"
typography:
  wordmark:
    fontFamily: "IBM Plex Sans, Geist, ui-sans-serif, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 500
    lineHeight: 1.45
  title:
    fontFamily: "IBM Plex Sans, Geist, ui-sans-serif, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 500
    lineHeight: 1.45
  body:
    fontFamily: "IBM Plex Sans, Geist, ui-sans-serif, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.45
  label:
    fontFamily: "IBM Plex Sans, Geist, ui-sans-serif, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.45
  meta:
    fontFamily: "IBM Plex Sans, Geist, ui-sans-serif, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.45
  display:
    fontFamily: "IBM Plex Mono, ui-monospace, monospace"
    fontSize: "32px"
    fontWeight: 500
    lineHeight: 1
    fontFeature: "tabular-nums"
  telemetry:
    fontFamily: "IBM Plex Mono, ui-monospace, monospace"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "tabular-nums"
  telemetry-meta:
    fontFamily: "IBM Plex Mono, ui-monospace, monospace"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "tabular-nums"
rounded:
  sm: "4px"
  md: "8px"
  inset: "12px"
  panel: "16px"
spacing:
  "4": "4px"
  "8": "8px"
  "12": "12px"
  "16": "16px"
  "20": "20px"
  "24": "24px"
  "32": "32px"
components:
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.page}"
    typography: "{typography.title}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "36px"
  button-primary-hover:
    backgroundColor: "{colors.ink-hover}"
    textColor: "{colors.page}"
    rounded: "{rounded.md}"
    height: "36px"
  button-quiet:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.ink}"
    typography: "{typography.title}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "36px"
  button-quiet-hover:
    backgroundColor: "{colors.raised-hover}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    height: "36px"
  button-text:
    textColor: "{colors.secondary}"
    typography: "{typography.label}"
    padding: "0 8px"
  button-text-hover:
    textColor: "{colors.ink}"
  input:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "36px"
  nav-item:
    textColor: "{colors.secondary}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "36px"
  nav-item-active:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "36px"
  segment-selected:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.page}"
    rounded: "{rounded.sm}"
    padding: "0 16px"
    height: "32px"
  segment-quiet:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    height: "32px"
  switch-off:
    backgroundColor: "{colors.raised}"
    rounded: "{rounded.md}"
    height: "20px"
    width: "36px"
  switch-on:
    backgroundColor: "{colors.ink}"
    rounded: "{rounded.md}"
    height: "20px"
    width: "36px"
  chip:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.secondary}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "4px 10px"
  panel:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "16px"
---

# Design System: UTM station

## Overview

**Creative North Star: "The Benchtop Console"**

The UTM station workstation is a benchtop console: a dark graphite instrument for one operator, quiet and exact. Density comes from hairline panels and a short type ramp, not from decoration. The shell is a rail, a status bar, and a page. Colour is scarce, and when it appears it is a lamp, a live state, a focus ring, or a reading.

IBM Plex Sans carries the interface at one reading size. IBM Plex Mono carries telemetry with tabular numerals, including the large sensor figures. Motion is a short ease on colour and fill. The live status dot is the only element that pulses at rest. Depth is a tonal step from the rail through the page and the card to a raised control, edged by one hairline.

**Key Characteristics:**

- Graphite tonal stack with hairline borders and no drop shadows
- Instrument-white primary actions; blue only for focus, selection, and data strokes
- IBM Plex Sans for the interface, IBM Plex Mono for tabular telemetry
- 16px panels, 8px controls, 4px inner segments
- A live status dot beside monospace readings

## Colors

The palette is a near-neutral graphite stack. Chromatic colour is limited to hardware state, focus, and two data strokes.

### Primary

- **Instrument white** (`{colors.ink}`): Primary text, the primary button fill, the on-state of a switch and of the camera mode segment, and the training progress fill.
- **Action hover white** (`{colors.ink-hover}`): Primary button hover. It is the only pure white in the interface.

### Secondary

- **Focus blue** (`{colors.accent}`): The keyboard focus ring, the text selection wash, the radio and checkbox accent, and the focused field border.
- **Signal cyan** (`{colors.signal}`): Detection rectangles on the camera, and the temperature series on the DHT11 chart. It is a stroke, not a fill.

### Tertiary

- **Hardware green** (`{colors.lamp-green}`): Armed live dot, the green lamp when it is on, a successful notice dot, and a ready model.
- **Hardware amber** (`{colors.lamp-amber}`): UI-mode live dot, the amber lamp when it is on, and a model that is training.
- **Hardware red** (`{colors.lamp-red}`): Live dot when the Pi agent is not found, the red lamp when it is on, an error notice dot, and a failed model.

### Neutral

- **Rail graphite** (`{colors.sidebar}`): The sidebar, the camera well behind the frame, and the stacklight housing.
- **Page graphite** (`{colors.page}`): The page background, primary-button text, and the on-state switch thumb.
- **Card graphite** (`{colors.card}`): Panels, the sticky table header, the chart tooltip, and the product drawer.
- **Raised graphite** (`{colors.raised}`): Inputs, the active nav item, quiet buttons, segmented tracks, inset readouts, and table-row hover.
- **Raised hover** (`{colors.raised-hover}`): Quiet button hover only.
- **Secondary text** (`{colors.secondary}`): Supporting sentences, field labels, inactive nav, placeholders, and the humidity series.
- **Muted text** (`{colors.muted}`): Hints, the rail address, timestamps, and an untrained model dot.
- **Hairline** (`{colors.hairline}`): The 1px border and divider on rails, panels, rows, and controls.
- **Drawer scrim** (`{colors.scrim}`): The full-screen wash behind the product drawer.
- **Text selection** (`{colors.selection}`): The `::selection` wash.

### Named Rules

**The Hardware Colour Rule.** Green, amber, and red are the stacklight, the live dot, notice dots, and model status. Untrained status uses muted text. Focus blue is the focus ring, text selection, and the radio accent. Signal cyan is the detection stroke and the temperature series. The rest of the chrome stays graphite or instrument white.

**The Off-White Action Rule.** A primary button is instrument white with page-graphite text. Quiet buttons are raised graphite with a hairline. Lamp colours and the blues are never button fills.

## Typography

**Display Font:** IBM Plex Mono (with ui-monospace, then monospace)
**Body Font:** IBM Plex Sans (with Geist, then ui-sans-serif, system-ui, and sans-serif)
**Label/Mono Font:** IBM Plex Mono for telemetry; IBM Plex Sans for labels

**Character:** One sans for the interface and one mono for anything measured. The loaded weights are 400 and 500. Titles do not grow. Readings do.

### Hierarchy

- **Wordmark** (weight 500, 15px, line-height 1.45): The "UTM station" name in the rail.
- **Title** (weight 500, 14px, line-height 1.45): Page titles, section titles, table headers, and button labels. Same size as body.
- **Body** (weight 400, 14px, line-height 1.45): Sentences, nav labels, and field values. Set on `body`.
- **Label** (weight 400, 13px, line-height 1.45): Field labels, mode-segment labels, and secondary actions.
- **Meta** (weight 400, 12px, line-height 1.45): Hints and empty-state warnings such as a missing camera or DHT11.
- **Display** (IBM Plex Mono, weight 500, 32px, line-height 1, tabular numerals): The temperature and humidity pair.
- **Telemetry** (IBM Plex Mono, weight 400, 14px, tabular numerals): Readings in the status bar, tables, and definition lists.
- **Telemetry meta** (IBM Plex Mono, weight 400, 12px, tabular numerals): The rail address, the camera format line, detection labels, and log dumps.

### Named Rules

**The Tabular Telemetry Rule.** Hosts, ports, sensor readings, latencies, counts, timestamps, barcodes, addresses, and logs use IBM Plex Mono with tabular numerals. Sentences and control labels stay in IBM Plex Sans.

**The Flat Title Rule.** Page and section titles are the body size at weight 500. The rail wordmark is 15px at the same weight. Larger type is for readings, not headings.

**The Sentence Case Rule.** Headings, buttons, and labels are sentence case, without a trailing period, italic, or uppercase styling.

## Layout

The shell is a column below 768px and a row from 768px up. The rail is full width when stacked and 240px when docked, in rail graphite, with a hairline along its inner edge. Navigation is a wrapping row on narrow widths and a vertical list from 768px up. The status bar is 48px tall. Its temperature and humidity readings hide below 640px. Page padding is 16px below 768px and 24px from 768px up.

Workspace grids use a 16px gap and stay one column until 1280px. Station then gives the camera the wide column (`minmax(0, 1.7fr)`) and the stacklight plus DHT11 chart a column at least 300px (`minmax(300px, 0.78fr)`). Capture uses 280px, a flexible frame, and 300px. Inference uses a wide form beside a column at least 280px. Connect splits about 1.15 to 0.95. Catalog, inference, and connect pages hold a 640px minimum height so the drawer and the benchmark column have a floor.

The spacing rhythm is a 4px grid. The steps in use are 4, 8, 12, 16, 20, 24, and 32. 32px is the empty-state block padding.

### Named Rules

**The Rail Rule.** From 768px up the shell is a 240px rail and a page column. Below that, the rail stacks full width. The status bar is 48px. Page padding is 16px below 768px and 24px from 768px up. Workspace columns stack until 1280px, then sit on a 16px gap.

## Elevation & Depth

Depth is tonal. No stylesheet or component sets a box-shadow. A surface steps from rail graphite to page graphite to card graphite to raised graphite, and a 1px hairline separates neighbours. The quiet button hovers one step lighter than raised. The scrollbar thumb is raised graphite with an 8px radius on a transparent track. The product drawer is the only overlay: a 45% black scrim and a card panel with a left hairline.

### Named Rules

**The Tonal Stack Rule.** Depth is four graphite steps, rail then page then card then raised, separated by a 1px hairline at 8% instrument white. There is no drop shadow. The quiet-button hover steps to raised hover. The product drawer is the only overlay, on a 45% black scrim.

## Shapes

Corners are small and consistent. Panels are 16px. Inset readouts and the sync payload are 12px. Controls, fields, nav items, chips, switches, and segmented tracks are 8px. The selected segment inside a track, the switch thumb, the progress track, and sample thumbnails are 4px. Lamps and the live dot are circles. Panel headers and table rows use the hairline as a full-width rule rather than a gap.

### Named Rules

**The Radius Steps Rule.** Panels are 16px. Inset readouts are 12px. Controls, fields, nav items, chips, and segmented tracks are 8px. Segments, switch thumbs, progress tracks, and thumbnails inside them are 4px. Lamps and the live dot are circles.

## Components

Controls feel like machined keys: flat, hairline-edged, and quick. State changes colour. It does not lift or grow.

### Buttons

- **Shape:** 8px radius, 36px tall, 16px of horizontal padding, weight 500 at the body size.
- **Primary:** Instrument white fill, page-graphite text, transparent border. Hover fills action hover white. Used for the committing action on a surface (create, train, save a product, push, test).
- **Quiet:** Raised graphite fill, instrument-white text, hairline border. Hover fills raised hover. Used beside the primary action and for blink, export, and snap.
- **Text:** Secondary text, no fill. Hover shifts to instrument white. Edit, Close, Delete, and "Clear saved token" use it. Delete on a sample is 13px; table Edit inherits the body size.
- **Disabled:** A `.btn` at rest drops to 40% opacity and `not-allowed`. The fade is on the button class, not on every control.
- **Focus:** A 1px focus-blue outline, 2px outside the control, on `:focus-visible`.

### Empty states

- **Style:** 13px secondary text, left aligned in a panel and centered in an empty camera viewport. No chip, no icon, no second colour.
- **Copy:** The sentence names the missing thing and, when it is known, the reason. Examples: `Pi agent not found at http://10.20.21.18:8090`, `Stacklight not found: RP1 gpiochip not found`, `DHT11 not found`, `Camera not found: /dev/video0`, `MQTT broker not reachable`, `Inference worker not found`.
- **Controls:** Switches and buttons for that device are disabled at 40% opacity.

### Cards / Containers

- **Corner Style:** 16px.
- **Background:** Card graphite. The frame behind a camera or a captured still is rail graphite.
- **Shadow Strategy:** None. See Elevation & Depth.
- **Border:** 1px hairline. A header band inside a camera or frame panel repeats the hairline under 16px by 12px of padding.
- **Internal Padding:** 16px on station and capture panels. 20px on connect and inference panels. Inset readouts inside a panel are raised graphite, 12px radius, 16px padding.

### Inputs / Fields

- **Style:** 36px tall, 8px radius, raised graphite, hairline, 12px of horizontal padding. The label above is 13px secondary with 8px of space. A hint below is 12px muted with 8px of space. Placeholder text is secondary, not muted.
- **Focus:** The field border becomes focus blue, and the global focus ring still draws.
- **Error / Disabled:** Errors are a notice, not a red field stroke. Numeric fields hide the spinner.
- **Telemetry values:** Hosts, ports, barcodes, topics, and model paths add the mono face on the same field.

### Navigation

- **Style:** A 36px row, 8px radius, 12px of horizontal padding, and 14px type. Inactive text is secondary and shifts to instrument white on hover, with no fill. Active is raised graphite and instrument white.

### Segmented controls

- **Camera mode:** A raised track, 8px radius, 4px padding. Each segment is 32px tall, 4px radius, 13px medium. The selected segment is instrument white with page-graphite text. This is the UI mode / Responder mode switch. Both segments are disabled while the Pi agent is not found.

### Switch

- **Shape:** 36px by 20px, 8px radius, hairline. The thumb is 12px with a 4px radius, inset 3px.
- **Off:** Raised track, secondary thumb.
- **On:** Instrument-white track, page-graphite thumb.
- **Motion:** Left and background move over 150ms with the standard ease.

### Status bar

- **Style:** 48px, hairline along the bottom, 16px gap. Leading is the 8px live dot and a mode label. Then mono temperature and humidity in secondary text. Trailing is a mono clock in muted text. When the broker is down and the Pi is up, `MQTT broker not reachable` sits just before the clock.
- **Live dot:** Green when the responder is armed, amber in UI mode, red when the Pi agent is not found. It pulses opacity from 1 to 0.4 over 1.8s. The pulse stops when reduced motion is requested.
- **Missing sensors:** Temperature and humidity render as `--.-` and `--` until a real DHT11 sample arrives.

### Notices and model status

- **Notice:** 13px. A success is secondary text with a 6px green dot. An error is instrument-white text with a 6px red dot, and the paragraph is an alert.
- **Model status:** A 6px dot and a sentence-case label. Ready is green, training is amber, failed is red, untrained is muted.

### Table

- **Style:** Inside a panel. Header is sticky card graphite, secondary text, weight 500, cells padded 16px by 12px. Rows have a hairline and hover to raised graphite. SKU, barcode, UOM, and sample count are mono.

### Drawer

- **Style:** The product editor is a right-hand panel, full height, max 400px, card graphite, 24px padding, a left hairline, on the scrim. Escape closes it. No shadow.

### Stacklight

- **Style:** A panel with a 64px-wide tower: rail housing, 16px radius, three 36px circular lamps, and a buzzer block. An off lamp is raised graphite with a hairline. An on lamp is the solid hardware colour. Blink runs a three-step opacity flash (1 to 0.2) over 0.7s, three times, and stops under reduced motion.

### Chart

- **Style:** One line chart, 220px tall. Temperature is a 1.5px signal-cyan stroke. Humidity is a 1.5px secondary stroke. No point markers and no entry animation. Grid lines are hairline and horizontal only. Axis ticks are 11px mono in muted text. The tooltip is a card with an 8px radius and 12px mono text.

### Detection mark

- **Style:** A 1px signal-cyan rectangle over the fitted frame. The label sits on page graphite, 12px mono, and reads the class and a two-decimal confidence.

### Benchmark

- **Style:** The latency figure on Inference is 40px medium mono, with the unit at 16px in secondary text. It is that screen's reading, one step above the 32px sensor pair, not a second display token.

### Progress

- **Style:** A 4px track, raised graphite, 4px radius. The fill is instrument white. Width moves over 150ms with the standard ease.

### Named Rules

**The Press Rule.** Hover, press, and toggles change background, color, border, or opacity over 150ms with cubic-bezier(0.22, 1, 0.36, 1). Controls do not scale. Transitions list the properties they change. The live dot is the only resting pulse. A lamp flash is a three-step blink on command, and both animations stop when reduced motion is requested.

## Do's and Don'ts

### Do:

- **Do** colour the 8px live dot green when the responder is armed, amber in UI mode, and red when the Pi agent is not found.
- **Do** leave a missing device empty and name it in a sentence, and disable its controls.
- **Do** use tabular numerals on every sensor, latency, count, timestamp, barcode, and address.
- **Do** show a 1px focus-blue outline, 2px outside the control, on keyboard focus.
- **Do** stop the live-dot pulse and the lamp flash when reduced motion is requested.

### Don't:

- **Don't** add drop shadows, hue gradients, glows, or coloured shadows.
- **Don't** fill a button or a panel with focus blue, signal cyan, or a lamp colour.
- **Don't** pulse any resting element except the live status dot.
- **Don't** scale a control on hover, and don't transition every property at once.
- **Don't** use emoji, exclamation marks, italic, or uppercase labels.

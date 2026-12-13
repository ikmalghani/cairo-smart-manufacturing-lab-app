# Tokens

Dark graphite instrument surface for the UTM station workstation. Neutral chrome. Colour appears only on hardware and real states.

## Colour

| Role | Value |
| --- | --- |
| Sidebar | `#0f0f10` |
| Page | `#141415` |
| Card | `#19191b` |
| Raised, input, active | `#232325` |
| Hairline border | `rgba(237, 237, 237, 0.08)` |
| Text primary | `#ededed` |
| Text secondary | `#a1a1a6` |
| Text muted | `#85858b` |
| Primary button fill | `#ededed` |
| Primary button text | `#141415` |
| Technical accent | `#3b82f6` |
| Technical accent, data | `#38bdf8` |
| Hardware green | `#4cc38a` |
| Hardware amber | `#e5a93c` |
| Hardware red | `#e5484d` |

Accent text on the accent fill must stay at or above 4.5:1. Prefer the off-white button for actions. Use the accent for focus, selection, and the temperature series.

Forbidden: hue gradients, gradient text, glows, coloured shadows, blobs, neon borders, emoji.

## Type

| Role | Face |
| --- | --- |
| Interface | IBM Plex Sans, then Geist, then the system sans |
| Telemetry, latency, counts, timestamps, barcodes, addresses | IBM Plex Mono or JetBrains Mono |

`font-variant-numeric: tabular-nums` on every sensor reading, latency, count, timestamp, barcode, and IP. Weights 400 to 500, 600 only when a numeral needs it. No italic emphasis. Sentence case. No exclamation marks. No trailing periods on labels, buttons, or headings.

## Icons

`lucide-react`, 16px or 18px, stroke 1.5, colour follows secondary or primary text. Icons do not introduce extra hues.

## Space, radius, motion

Spacing: 4, 8, 12, 16, 20, 24, 32.

Radius: controls 8px, cards 12px, panels 16px. Inner radius = outer radius minus padding, and never below 4px.

Motion: `cubic-bezier(0.22, 1, 0.36, 1)`, 120–180ms for hover, press, and toggles. No `transition-all`. No `hover:scale`. No `animate-pulse` except a live status dot.

## Signature

A small hardware-style live status dot beside monospace tabular telemetry, on hairline borders.

## Layout

Left sidebar 240px. Station camera about two thirds of the workspace. One DHT11 chart. Stacklight is a tactile tower, not a row of equal stat cards.

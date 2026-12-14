---
version: 1
slug: "web-frontend"
primary_target: "web/frontend"
related_targets: []
---

# Station workstation

## Scope

Operate surface for the whole UTM station workstation: Station, Capture and train, SKU database, Inference, and Connect. Visitor mode: operate.

## Audience

A station technician on the LAN, at a desk or benchtop, switching the Pi between UI capture and an armed NOREAD responder.

## Job

Watch the shared camera, arm the responder, set the stacklight, read DHT11, train a SKU from snapped frames, maintain barcodes, and choose local or remote detection.

## Constraints

Pinned design system in `references/tokens.md`. A missing Pi, camera, stacklight, DHT11, broker, or inference worker is an empty state with a sentence-case warning. No emoji. Sentence case.

## Direction contract

THESIS: The first screen is the live camera and the single switch that arms the NOREAD responder, not a grid of equal status cards.

OWN-WORLD: Dark graphite shell (`#0f0f10` rail, `#141415` page, `#19191b` cards, `#232325` raised) with hairline borders, IBM Plex Sans, IBM Plex Mono tabular telemetry, and semantic colour only on the stacklight, the live dot, and real status.

STORY: The operator knows the mode, sees the frame and any detection, sets the tower lamp, and reads one temperature and humidity trend. The other four tabs do training, the barcode table, the inference path, and LAN setup.

FIRST VIEWPORT: A 240px sidebar, a hairline status bar with the live dot and monospace readings, a camera panel about two thirds wide with the UI mode / Responder mode switch in its header, and a narrower column with the tactile stacklight plus the DHT11 numerals and one chart.

FORM: Brief-pinned benchtop console. Concept-seed was not rolled because the request pinned palette, type, layout, and signature. Seed key: brief-pinned.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance.

## Signature

The mode switch on the camera header. Arming turns the status dot and the green lamp on and keeps the same frame grabber running. Idle returns the amber lamp. The picture does not drop.

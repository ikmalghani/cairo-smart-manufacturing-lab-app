# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Delegated by the request: React, TypeScript, and Tailwind for the workstation UI; FastAPI and SQLite for the web API; a separate FastAPI agent on the Raspberry Pi; a separate FastAPI Ultralytics worker for remote detection and training. Delivered as Docker Compose on the operator's LAN. Not published to Grok Build hosting.

## Users

Operators of the UTM Raspberry Pi sorting station, working at a benchtop or factory-floor console on the local network. They run the workstation from a laptop, a PC, a server, or the Pi itself.

## Product Purpose

Operate the sorting station from one LAN workstation: shared camera control, stacklight and DHT11, the SKU and barcode catalog, product training, and a switchable local or remote object-detection path. Success means every screen shows real hardware, and a missing service or device stays empty with a specific not-found warning.

## Positioning

One shared camera pipeline on the Pi, switched between interactive UI mode and an armed ASM MQTT NOREAD responder, so the operator can still watch the live feed while the responder owns the identify path. Inference can stay on the Pi or move to a faster LAN worker and fall back if the worker misses the WMS window.

## Operating Context

The station sits on a trusted LAN. The Pi agent defaults to host `10.20.21.18` port `8090`. The WMS MQTT broker defaults to host `10.20.21.15` port `1883`, username `asm-service`, password entered by the operator. Identify topics, master barcode sync, and vision control topics are part of the WMS contract. A legacy trainserver may exist at `10.20.21.15:7861`. The remote inference worker defaults to port `8095`.

## Capabilities and Constraints

Five workspaces: Station, Capture and train, SKU database, Inference, and Connect. Settings, the SKU catalog, and DHT11 history persist in SQLite at `/data/station.db`. A missing Pi, stacklight, DHT11, camera, broker, or inference worker is an empty state with a warning, and its controls are disabled. MQTT passwords and API tokens are never hardcoded. The UI and the responder must not fight over `/dev/video0`. Remote detection must time out inside the WMS 5 second NOREAD window (default request timeout 2500 ms) and can fall back to the Pi. The agent does not install or edit anything on the Pi host.

Assumption, labeled because this record was taken from the written brief without a live interview: the primary operator is a single station technician, not a multi-tenant admin. No extra roles were specified.

## Brand Commitments

Name: UTM station. Voice: quiet, technical, exact. Sentence case. No exclamation marks. No emoji in the interface. Colour only for hardware and real states, on a dark graphite instrument surface. Monospace tabular numerals for telemetry, latencies, counts, timestamps, barcodes, and addresses. Signature: a small live status dot with monospace telemetry and hairline borders.

## Evidence on Hand

No photographs, customer quotes, or production model weights ship with the repository. Do not invent camera frames, detections, sensor history, or benchmark latency when the device or service is missing.

## Product Principles

- The live camera and the mode switch are the job; everything else supports that loop.
- Hardware state is shown as hardware state, not as decoration.
- A missing device is an empty reading and a disabled control, with the reason in the same sentence the operator can check on the wire.
- Configuration belongs to the station database and the Pi, not to source code.
- A missed remote detector must not miss the WMS window when fallback is on.

## Accessibility & Inclusion

Workstation UI is operated at a desk, primarily at desktop width, and must remain usable on a narrow viewport. Text contrast at least 4.5:1. Controls are keyboard reachable with a visible focus ring. Sensor values use tabular numerals.

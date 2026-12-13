# UTM station

LAN workstation for the UTM Raspberry Pi sorting station. Three services, three machines if you want them that way: the web console on any host, the Pi agent on the Raspberry Pi 5, and an optional inference worker on a faster CPU or GPU box.

This repository is meant to run with Docker Compose on your own network. It is not a hosted app.

Demo simulation is on by default, so every screen works before a Pi or broker is plugged in. The status bar reads **Demo simulation** until you switch Operation to **Live**.

## Layout

| Path | What it is | Default port |
| --- | --- | --- |
| `web/` | React console and FastAPI + SQLite API | `8080` |
| `pi-agent/` | Camera, stacklight, DHT11, ASM NOREAD responder | `8090` |
| `inference-worker/` | YOLOv8n detect and train | `8095` |

SQLite lives at `/data/station.db` inside the web container. MQTT passwords and API tokens are saved there, not in source.

## 1. Web console on any LAN machine

From the repository root:

```bash
docker compose up -d --build
```

Open `http://<this-machine>:8080`.

The first run is in demo mode:

- The camera is a synthetic benchtop frame, labeled in the viewport.
- Stacklight, DHT11 history, training logs, NOREAD dry-runs, and the inference benchmark all run locally.
- Connect tests report a simulated handshake when the real host is unreachable.

Switch **Operation** to **Live** in the sidebar when the Pi agent is reachable. Then set the Pi and broker on the Connect page and use **Push config to Pi**.

### What each page does

- **Station** watches the shared camera, switches **UI mode** and **Responder mode**, drives the stacklight, and plots DHT11 temperature and humidity on one chart.
- **Capture & train** picks or creates a SKU, snaps a frame, marks it with two clicks, and starts YOLOv8n training. **Simulate NOREAD** shows the ack that would be published.
- **SKU database** is the barcode catalog: search, add, edit, delete, JSON import and export, and **Sync with Pi / WMS master**. The sync body is `{id, syncType, barcodes:[{sku, uom, barcode, qtyPerUom}]}`.
- **Inference** selects local weights on the Pi (`/opt/vision-identify/models/detector.pt`) or a remote worker URL. Confidence defaults to `0.40`. Timeout defaults to `2500` ms so the call stays inside the WMS 5 second NOREAD window. Fallback to the Pi is on by default. **Test connection and benchmark** reports device, model, and round-trip latency.
- **Connect** stores the Pi agent (`10.20.21.18:8090`) and the WMS broker (`10.20.21.15:1883`, user `asm-service`). The password field starts empty.

### Develop without Docker

```bash
python3 -m venv .venv
.venv/bin/pip install -r web/backend/requirements.txt
cd web/frontend && npm install && npm run build && cd ../..
DATA_DIR=web/data STATION_DB=web/data/station.db STATIC_DIR=web/frontend/dist \
  .venv/bin/uvicorn main:app --app-dir web/backend --host 0.0.0.0 --port 8080
```

For UI work, run `npm run dev` in `web/frontend`. Vite proxies `/api` to port `8080`.

## 2. Pi agent on the Raspberry Pi

The agent is one process. A single `FrameGrabber` thread holds `/dev/video0` at 1280×720 MJPG, 30 fps. Switching between UI mode and responder mode does not close the camera, so the console can keep streaming while the responder is armed.

On the Pi:

```bash
cd pi-agent
docker compose -f docker-compose.pi.yml up -d --build
```

The compose file uses host networking, so the API is `http://<pi>:8090`. It expects `/dev/video0` and reads DHT11 from `/sys/bus/iio/devices/iio:device*/in_temp_input` and `in_humidityrelative_input` (milli-units divided by 1000, with a short retry). If those paths are missing it tries the `dht11` CLI, then a labeled mock.

Stacklight outputs are active-low GPIO:

| Lamp | BCM pin |
| --- | --- |
| Red | 7 |
| Amber | 8 |
| Green | 25 |
| Buzzer | 16 |

The agent calls `stacklight <name> on|off` when that CLI exists, otherwise `pinctrl set <pin> op dl|dh`. Off the Pi, both calls are skipped and the lamp state stays in memory.

Build a smaller image without the YOLOv8 wheels:

```bash
docker compose -f docker-compose.pi.yml build --build-arg INSTALL_VISION=0
```

### Responder

In responder mode the agent subscribes to:

- `ASM/wms/barcode/identify`
- `WMS/asm/master/barcode`
- `WMS/vision/identify/control`

A NOREAD is `{id, result:0, barcode:null}`. The agent waits `identify_delay` (default `2.0` s), takes the latest frame from the shared grabber, and scores it on the remote worker (`POST /detect`) or with local YOLOv8n. If the remote call times out and fallback is on, it scores on the Pi. The predicted class is mapped to a barcode and published on `ASM/wms/barcode/identify/ack` as `{id, result, barcode, message, timestamp}`.

The stacklight shows green when the broker is connected and the responder is armed, and amber when idle. Recent trials are `GET /api/responder/trials`.

`WMS/vision/identify/control` accepts `{"mode":"responder"}`, `{"mode":"ui"}`, `{"command":"arm"}`, or `{"command":"disarm"}`.

Pushing config from the console writes `/data/config.json` on the Pi (mode `0600`). The broker password is whatever the operator typed. It is not in this repository.

## 3. Inference worker on a GPU or CPU machine

CPU:

```bash
cd inference-worker
docker compose -f docker-compose.worker.yml up -d --build
```

GPU (NVIDIA container toolkit installed, CUDA 12.4 wheel as an example):

```bash
docker compose -f docker-compose.worker.yml build --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu124
docker compose -f docker-compose.worker.yml -f docker-compose.gpu.yml up -d
```

The CUDA wheel is installed after Ultralytics so it replaces the CPU torch package. `GET /health` then reports `CUDA: <gpu name>`.

| Method | Role |
| --- | --- |
| `GET /health` | `{status, device, gpu_name, model_loaded, model_path, classes}` |
| `POST /detect` | Multipart JPEG or PNG field `frame`, form field `conf`. Returns detections, `latency_ms`, and `device`. |
| `POST /train` | Zip with `images/`, `labels/`, and `classes.json`. Mosaic and heavy augmentation turn off under 60 images. |
| `GET /train/status` | Latest job, or `?job_id=` |
| `GET /model` | Current `detector.pt` |

Point the console's remote URL at `http://<worker>:8095`.

## Defaults

| Setting | Value |
| --- | --- |
| Pi host | `10.20.21.18` |
| Pi port | `8090` |
| Broker host | `10.20.21.15` |
| Broker port | `1883` |
| Broker user | `asm-service` |
| Broker password | empty until entered |
| Identify delay | `2.0` s |
| Local weights | `/opt/vision-identify/models/detector.pt` |
| Confidence | `0.40` |
| Inference timeout | `2500` ms |
| Fallback to Pi | on |
| Legacy trainserver | `http://10.20.21.15:7861` |

## Topics

- `ASM/wms/barcode/identify`
- `ASM/wms/barcode/identify/ack`
- `WMS/asm/master/barcode`
- `WMS/vision/identify/control`
- `WMS/vision/identify/status`

## Notes

The LAN is treated as trusted: the console reaches the Pi and the broker over the addresses you save. Leave the Pi API token empty only on a network you control, or set a token on Connect and push it.

Demo frames, demo detections, and demo broker results are marked synthetic in the interface. They are not measurements from the line.

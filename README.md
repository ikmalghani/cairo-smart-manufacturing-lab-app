# UTM station

LAN workstation for the UTM Raspberry Pi sorting station. Three services, three machines if you want them that way: the web console on any host, the Pi agent on the Raspberry Pi 5, and an optional inference worker on a faster CPU or GPU box.

This repository is meant to run with Docker Compose on your own network. It is not a hosted app.

The console only shows measurements from the Pi, the broker, and the inference worker. When one of those is missing, the screen stays empty and names what was not found. Nothing in this stack is installed or edited on the Pi host, the WMS broker, or the existing vision-identify service.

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

Until the Pi agent answers, the status bar reads **Pi agent not found at http://&lt;host&gt;:&lt;port&gt;**. Camera, stacklight, and DHT11 controls stay disabled. Set the Pi and broker on the Connect page and use **Push config to Pi** once the agent is up.

### What each page does

- **Station** watches the shared camera, switches **UI mode** and **Responder mode**, drives the stacklight, and plots DHT11 temperature and humidity on one chart.
- **Capture & train** picks or creates a SKU, snaps a frame from the Pi camera, marks it with two clicks, and starts YOLOv8n training. Snap stays disabled until `/dev/video0` is open. Real NOREAD requests still arrive on the broker; the console does not invent them.
- **SKU database** is the barcode catalog: search, add, edit, delete, JSON import and export, and **Sync with Pi / WMS master**. The sync body is `{id, syncType, barcodes:[{sku, uom, barcode, qtyPerUom}]}`.
- **Inference** selects local weights on the Pi (`/opt/vision-identify/models/detector.pt`) or a remote worker URL. Confidence defaults to `0.40`. Timeout defaults to `2500` ms so the call stays inside the WMS 5 second NOREAD window. Fallback to the Pi is on by default. **Test connection and benchmark** reports device, model, and round-trip latency.
- **Connect** stores the Pi agent (`10.20.21.18:8090`) and the WMS broker (`10.20.21.15:1883`, user `asm-service`). The password field starts empty. The page polls the agent and shows connected or not connected, the URL, the last-seen time, and the failure reason (timed out, connection refused, or rejected token). The Pi's own MQTT session is shown separately. Push state compares a hash of the console payload (broker, topics, identify delay, inference settings, and the SKU list) with the hash the Pi stored from the last `POST /api/config`. It reads **Up to date (pushed …)** or **Not pushed: changes since …**, and **Not pushed: Pi config was lost** if the agent has no saved file. SKU edits do not push by themselves and do not publish the WMS master topic; the SKU page links to Connect. The MQTT password is never returned by the API.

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

The compose file uses host networking and `privileged: true`, so the API is `http://<pi>:8090` and the container can see the host's `/dev/gpiochip*` and `/dev/video0` without installing anything on the Pi. A missing camera does not stop the container: capabilities report `Camera not found: /dev/video0`.

DHT11 is read from `/sys/bus/iio/devices/iio:device*/in_temp_input` and `in_humidityrelative_input` (milli-units divided by 1000, with a short retry). The compose file bind-mounts that sysfs tree read-only. If those files are missing and a host `dht11` binary is not on `PATH` inside the container, capabilities report `DHT11 not found` and the chart stays empty.

Stacklight outputs are active-low GPIO (drive the line low to turn the lamp on):

| Lamp | BCM line on the RP1 gpiochip |
| --- | --- |
| Red | 7 |
| Amber | 8 |
| Green | 25 |
| Buzzer | 16 |

The agent selects the gpiochip by label, not by number. On current kernels that is `/dev/gpiochip0` labelled `pinctrl-rp1`; on older kernels it is `/dev/gpiochip4` with the same label. It requests the four lines with the kernel GPIO character device v2 (the libgpiod 2 ioctl ABI) as consumer `utm-pi-agent`, logical active meaning lamp on. If the `gpiod` Python module is installed in the image it is used and reported as backend `gpiod`; otherwise the same ioctl path is reported as `gpiochip`.

Lines are taken only when they are free. If another process already holds them, capabilities and `/health` report `Stacklight not found: GPIO lines busy (held by <consumer>)` and the console switches stay disabled. Stopping the container closes the request so the host `stacklight` CLI and vision-identify can use the pins again. The agent does not edit `/etc/stacklight/gpio.conf`, the host CLI, or the vision-identify unit.

If no RP1 chip is visible, and a `stacklight` or `pinctrl` binary happens to be on `PATH` inside the container, those are optional fallbacks. The host CLI form is `stacklight on|off <name>` (and `stacklight set <name> 0|1` for the same logical level). `pinctrl` stays `pinctrl set <pin> op dl|dh`.

Check the backend from the Pi:

```bash
curl -s http://127.0.0.1:8090/health
curl -s http://127.0.0.1:8090/api/capabilities
```

`gpio_stacklight` is true and `stacklight_backend` is `gpiochip` or `gpiod` when the lines were claimed. `stacklight_chip` is the path that was opened. A failure leaves `stacklight_error` set to the reason (permission denied, chip not found, or lines busy).

Turn the red lamp on, then all lamps off:

```bash
curl -s -X POST http://127.0.0.1:8090/api/stacklight \
  -H 'Content-Type: application/json' \
  -d '{"red": true}'
curl -s -X POST http://127.0.0.1:8090/api/stacklight/off
```

The MQTT client id is `utm-pi-agent`, so this process does not take over another client's session on `10.20.21.15:1883`. It still subscribes to the existing identify topics. In UI mode it does not answer NOREAD messages.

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

Weights are files in the worker volume at `/data/models/<name>.pt`. `catalog.json` next to them records each name as `trained` (written by a training job from this app) or `imported` (uploaded from the Inference page, or any `.pt` already in that directory that this app did not record). On first start, an existing `/data/models/detector.pt` is registered as imported model `detector` and stays the active model until you choose another. The app never deletes an imported file and will not overwrite it. Training to an imported name is refused before the job starts. Training to a new name creates it. Training to a name that is already `trained` replaces that file only.

The Inference page lists name, origin, size, modified time, and classes when the weights can be loaded. **Use this model** selects the file `/detect` and `/health` load, and that choice is stored in the catalog. **Import** uploads a `.pt`. If the name is taken, the worker rejects it and the page shows the reason. The old free-text model name is gone. **Weights file on the Raspberry Pi** is shown only for local detection and is the path on the Pi, not a worker catalog entry.

Capture & train asks for a **Target model**. The default is `app-trained`, not `detector`, so the imported production file is left alone. If you type an imported name, the button stays disabled and the page says to choose a different name.

| Method | Role |
| --- | --- |
| `GET /health` | `{status, device, gpu_name, model_loaded, model_path, model_name, classes}` for the active model |
| `POST /detect` | Multipart JPEG or PNG field `frame`, form field `conf`. Scores the active model. |
| `GET /models` | `{active, models:[{name, origin, size, modified, classes, active}]}` |
| `POST /models/active` | JSON `{name}`. Persists the model `/detect` loads. |
| `POST /models/import` | Multipart `file` plus form `name`. Rejects a name that already exists. |
| `POST /train` | Zip with `images/`, `labels/`, and `classes.json`, plus form `model_name` (default `app-trained`). Refuses an imported target before training starts. Mosaic and heavy augmentation turn off under 60 images. |
| `GET /train/status` | Latest job, or `?job_id=` |
| `GET /model` | The active weights file |

Point the console's remote URL at `http://<worker>:8095`.

Redeploy the worker after pulling this change. The volume already holding `detector.pt` is kept:

```bash
cd inference-worker
docker compose -f docker-compose.worker.yml build --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu124
docker compose -f docker-compose.worker.yml -f docker-compose.gpu.yml up -d
```

CPU-only machines omit the GPU overlay and the CUDA build arg:

```bash
cd inference-worker
docker compose -f docker-compose.worker.yml up -d --build
```

Redeploy the console from the repository root:

```bash
docker compose up -d --build
```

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
| Local weights on the Pi | `/opt/vision-identify/models/detector.pt` |
| Default trained model name | `app-trained` |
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

Redeploy the Pi agent after pulling this change. Build the image without the vision wheels, then start that image:

```bash
cd pi-agent
docker compose -f docker-compose.pi.yml build --build-arg INSTALL_VISION=0
docker compose -f docker-compose.pi.yml up -d
```

Redeploy the console from the repository root:

```bash
docker compose up -d --build
```

The inference worker, when you use one, is unchanged in how you start it:

```bash
cd inference-worker
docker compose -f docker-compose.worker.yml up -d --build
```

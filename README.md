# UTM station

LAN workstation for the UTM Raspberry Pi sorting station. Three services, usually on three machines: the web console, the Pi agent, and an inference worker. This repository runs with Docker Compose on your own network. It is not a hosted app.

The console only shows measurements from the Pi, the broker, and the inference worker. When one of those is missing, the screen stays empty and names what was not found. There is no demo mode and no simulated telemetry.

## Architecture

| Service | Where it runs | Port | What it owns |
| --- | --- | --- | --- |
| `web/` | Any LAN machine | `8080` | React console, FastAPI, SQLite at `/data/station.db` on the `station-data` volume |
| `pi-agent/` | Raspberry Pi 5 | `8090` | Camera, stacklight, DHT11, ASM NOREAD responder. Host networking, privileged |
| `inference-worker/` | A CPU or GPU machine | `8095` | YOLOv8n detect and train. Optional NVIDIA overlay |

The Pi does not run a detector. Every scored frame goes to the worker URL saved on Connect (`http://<worker>:8095` by default). If that call times out or the worker is unreachable, the responder publishes a no read and keeps the error on the trial.

Default addresses:

| Setting | Value |
| --- | --- |
| Pi host | `10.20.21.18` |
| Pi port | `8090` |
| Broker host | `10.20.21.15` |
| Broker port | `1883` |
| Broker user | `asm-service` |
| Broker password | empty until entered |
| Worker URL | `http://10.20.21.15:8095` |
| Identify delay | `2.0` s |
| Confidence | `0.40` |
| Inference timeout | `2500` ms |
| Default trained model name | `app-trained` |
| Legacy trainserver | `http://10.20.21.15:7861` |

## Running next to the existing line

Nothing in this stack is installed or edited on the Pi host, in `/etc/stacklight/gpio.conf`, in the WMS broker, or in the ASM. Read-only mounts, device access through privileged mode, and host networking are the only host contact.

The existing `vision-identify` service also opens `/dev/video0`. Stop it before starting the Pi agent, or the camera stays busy:

```bash
sudo systemctl disable --now vision-identify
cd pi-agent
docker compose -f docker-compose.pi.yml up -d --build
```

To give the camera back to the original service, stop the agent and start vision-identify again:

```bash
cd pi-agent
docker compose -f docker-compose.pi.yml stop
sudo systemctl enable --now vision-identify
```

While the Pi agent container is running it holds the four stacklight GPIO lines (consumer `utm-pi-agent`). The host `stacklight` CLI cannot drive those pins until the container stops and the kernel releases them. If something else already holds the lines at start, capabilities report `Stacklight not found: GPIO lines busy (held by <consumer>)` and this app leaves them alone.

The MQTT client id is `utm-pi-agent`, so this process does not take over another client's session on the broker. In UI mode it does not answer NOREAD messages.

## Stacklight

Outputs are active-low: drive the line low to turn the lamp on.

| Lamp | BCM line on the RP1 gpiochip |
| --- | --- |
| Red | 7 |
| Amber | 8 |
| Green | 25 |
| Buzzer | 16 |

The agent picks the gpiochip by label `pinctrl-rp1`, not by number. Current kernels expose that chip as `/dev/gpiochip0`; older ones as `/dev/gpiochip4`. It requests the lines with the kernel GPIO character device v2 ioctl (the same ABI as libgpiod 2) and holds the request for the life of the process. `/health` and `/api/capabilities` report `stacklight_backend` `gpiochip` (or `gpiod` if that Python module is installed) or `stacklight_error` with the reason.

If no RP1 chip is visible and a `stacklight` or `pinctrl` binary is already on `PATH` inside the container, those are optional fallbacks: `stacklight on|off <name>`, then `stacklight set <name> 1|0`, then `pinctrl set <pin> op dl|dh`.

```bash
curl -s http://127.0.0.1:8090/health
curl -s http://127.0.0.1:8090/api/capabilities
curl -s -X POST http://127.0.0.1:8090/api/stacklight \
  -H 'Content-Type: application/json' \
  -d '{"red": true}'
curl -s -X POST http://127.0.0.1:8090/api/stacklight/off
```

## What is missing stays empty

The console names the gap instead of filling it:

- `Pi agent not found at <url>`, or a timeout, connection refused, or rejected token
- `Stacklight not found: <reason>`
- `DHT11 not found`
- `Camera not found: /dev/video0`
- `MQTT broker not reachable`
- `Inference worker not found` or `Inference worker timed out`

Controls for a missing device stay disabled.

DHT11 is read from `/sys/bus/iio/devices/iio:device*/in_temp_input` and `in_humidityrelative_input` (milli-units divided by 1000). The Pi compose file bind-mounts `/sys/bus/iio` read-only. The camera is `/dev/video0` (Logitech C270), 1280×720 MJPG. One grabber thread holds it for both the UI and the responder.

## Connect

The page polls the Pi every few seconds. It shows connected or not connected, the URL, the last-seen time, and the failure reason. The Pi agent's own MQTT session is a separate line from the console's broker test.

**Push config to Pi** sends the broker host, port, username, and password, the five topics, the identify delay, the worker URL, confidence, timeout, the selected model name, and the SKU list from the console database. The console and the Pi each hash that payload. The Pi stores the hash with the config it accepted and reports it on `/api/capabilities`. The page then reads **Up to date (pushed …)** or **Not pushed: changes since …** with the sections that differ (`SKU list changed`, `Broker settings changed`, and so on). If the agent has no saved config file, it reads **Not pushed: Pi config was lost**. The MQTT password is part of the hash and is never returned by the API.

Editing or importing SKUs marks the push state not pushed. Nothing is sent until you push.

## MQTT log

The console on the Dell (`10.20.72.39` in this line, or whichever machine serves `:8080`) opens its own MQTT session to the broker saved on Connect (`10.20.21.15:1883`). The client id is `utm-console-log-<suffix>`, stored in the station database so it stays the same across restarts. It is not `utm-pi-agent` and it is not a WMS or ASM client. The session is clean, subscribes to `#` at QoS 0, and never publishes: no will message and no status topic.

Messages are stored in `/data/station.db`: time in UTC with milliseconds, topic, QoS, retain, payload size, payload text (or base64 when the bytes are not UTF-8), a truncated flag above 64 KB, and the JSON `id` when the payload has one so an identify and its ack can be filtered together. The page keeps 30 days and at most 500000 rows unless you change that. Both are pruned in the background.

If the broker refuses the connection or the `#` subscription (a common ACL limit on `asm-service`), the page shows **MQTT log not listening: …** and the table stays empty. There is no stand-in data. The broker user must be allowed to subscribe to `#` for the log to fill. Turning the listener off on the page disconnects without publishing.

The table shows time in Asia/Kuala_Lumpur with milliseconds. Pause freezes the tail. A row opens the payload, with copy and **Show related** for the same correlation id. Export follows the current filter as CSV or JSONL.

## SKU database

Products live in the console SQLite database, not on the Pi, until you push config. Import accepts:

- A list of `{sku, name, barcode, uom, asm_sku?, asm_description?}` objects
- `{"skus": [ ... ]}`
- A CSV with those columns
- `{"barcodes": [{sku, barcode, uom, name?}]}` (a WMS master payload)
- A vision-identify `classes.json` file: a JSON list of class name strings, or `{"classes": ["SKU-A", "SKU-B"]}`. Each name becomes a SKU. The barcode is left blank if the file has none, and a later import of the same SKU does not wipe a barcode you already typed.

The predicted label must equal the SKU string before the responder will ack a barcode. **Pull from WMS** on the SKU page copies the ASM SKU, UOM and description from the WMS into the app, matched by barcode. It reads the live WMS item list with the WMS web login (MasterRecord/List, then MasterRecord/Retrieve for each material). The description is the MaterialSku `Description`, or the material's `MaterialDescription` when that is empty; the WMS `Sku` name is never used as a description. A non-empty WMS description replaces the app's `asm_description`. The ASM SKU keeps the code from the newest `WMS/asm/master/barcode` message in the MQTT log when the barcode is listed there; otherwise it uses the WMS id x 10010 code when that rule is confirmed. If the WMS cannot be read, it falls back to the logged master only (an empty description is then filled from logged WMS waves) and the panel says so. The preview shows each field change (ASM SKU, UOM, ASM description) from the current value to the new one, WMS barcodes with no app product (**Not in app**), and app products with no WMS match. **Apply** writes only the matched changes to `asm_sku`, `uom` and `asm_description`. It never creates, renames or deletes products, never changes a label, name or barcode, and never touches samples or models. Nothing is published on MQTT and the Pi is not called.

`asm_sku` is the WMS/ASM code used only by the Waves page (for example `140140`). It is not sent to the Pi and it is not part of master sync. Leaving it out of an import does not clear a code you already saved.

### Create in WMS

A product added here can also be created in the WMS web app, so the normal master barcode sync (about every 30 minutes) delivers it to the ASM. Enter the WMS address, username and password under Connect, WMS web login, and press Test WMS login. The password stays on the station and is never returned by the API. Then press Create in WMS on a SKU database row or on Capture and train. The dialog shows the code, description and category, and checks the latest WMS barcode list in the MQTT log first: a barcode or SKU that is already there is refused, and with no list logged it warns that duplicates could not be checked. Nothing is published to MQTT. The row then shows In WMS (#id), and In ASM list once a later master list holds its barcode.

### Refresh

**Refresh** on the SKU database compares three records, matched by barcode: the app database, the WMS (read live with the WMS web login) and the ASM (the newest WMS master in the MQTT log). For each app row it checks whether the barcode is in the WMS and whether the app's ASM SKU and description match the WMS, whether the barcode is in the latest ASM list and whether the app's ASM SKU matches the master code, and whether an item in the WMS has not reached the ASM list yet. The WMS code is the master code for a barcode already listed, or the id x 10010 code when that rule is confirmed.

The WMS column shows, for example, `In WMS (#id) · In ASM list`, with a quiet line for each difference such as `ASM code differs: app 000, ASM 200200`. A suggested fix is shown on the row: **Pull from WMS** for code or description mismatches, **Push to ASM** when the item is in the WMS but not yet in the ASM list, and **Create in WMS** when the product is only in the app. Above the table a summary counts rows in sync, with differences, only in the app, and items only in the WMS or ASM. WMS and ASM items with no app row are listed under the table in a small section that opens on click (**Only in WMS**, **Only in ASM**).

The description compared is the app's own `asm_description` of that row, against the WMS SKU description (or the WMS material description), for example `Description differs: app description test, WMS SKU description 000`. Rows that share a barcode each compare their own value and show `Shares barcode with <other rows>`.

The WMS item list is cached for 60 seconds for automatic loads. **Refresh** bypasses that cache and reads the WMS again, using Retrieve for each material so a rename is not missed if the List child rows lag behind. `fetch_barcodes` and Retrieve keep no cache of their own. The page shows **Checked at HH:MM:SS** for the read it displays. At debug level the console log records the raw WMS `Sku`, `Description`, `MaterialDescription` and `MaterialNumber` per barcode (no passwords). If the WMS cannot be read, the app is still compared with the ASM list and the page says the WMS was not checked. Refresh only reads; nothing is published.

### Update in WMS

**Update in WMS** pushes a barcode changed in the app to the WMS. It matches the app row's SKU (the SKU column, not the product name) to the WMS material-level `MaterialNumber`, compared trimmed and case-sensitive. The action appears on a row only when a WMS material with that material number exists and the app barcode is not among that material's barcodes. It replaces **Create in WMS** in that case, so a barcode change does not lead to a duplicate material.

The dialog shows the WMS material (#id and material number) and the barcode change from current to new. Nothing is written until **Update in WMS** is confirmed. The console reads the material with MasterRecord/Retrieve, changes only the barcode in its MaterialSku `MaterialBarcode`, and sends the whole retrieved entity back, with all other fields and children unchanged. If the material has several SKU rows, or the SKU row has several barcodes, or several materials share the material number, it refuses with a message instead of guessing. Description and UOM are not changed.

The write is `POST /Services/Material/MasterRecord/Update` with `{"EntityId": id, "Entity": {...}}`, using the same sign-in, cookies and CSRF token as Create and Delete. **This Update endpoint is assumed** from the Serenity convention; it has not been confirmed from a capture. If it fails, the dialog shows the WMS error and the step, and the console log records the answer (without the password). To confirm the endpoint, open the WMS item master in a browser, press F12 and open the Network tab, save the item after editing it, and copy the request URL, method and JSON body of the save call (remove cookies).

After success the WMS status is read again without the cache. Nothing is published: the ASM receives the change at the next WMS sync, or when you press **Push to ASM**.

### Delete

**Delete** on a product opens a dialog with **Delete in app only** and, when the row's barcode was found in the WMS, **Delete in app and WMS** (showing the WMS #id and item name). If other app rows share the barcode, the dialog says they point to the same WMS item. The ASM keeps the item until the next WMS sync or Push to ASM.

Delete in app and WMS sends `POST /Services/Material/MasterRecord/Delete` with `{"EntityId": id}`, using the same sign-in, cookies and CSRF token as Create in WMS. This call is confirmed from a capture of the WMS: it answers HTTP 200 with `{"WasAlreadyDeleted": false}`. The app row is deleted only after the WMS answers 200. If `WasAlreadyDeleted` is true, the dialog says the item was already gone in the WMS and the app row is still deleted. If the WMS refuses, its message is shown, the app row is kept, and **Delete in app only** is still offered. Delete never publishes MQTT.

### Push to ASM

**Push to ASM** forces the WMS-to-ASM master barcode sync, so a product created in the WMS does not have to wait for the WMS's own full sync, which keeps running about every 30 minutes. The button is on the SKU database header, next to Pull from WMS, and on the Connect page in the WMS web login card.

The dialog reads every material from the WMS web API (the same login as Create in WMS). It uses MasterRecord/List, and if that answer leaves out the SKU and barcode rows it reads each material with MasterRecord/Retrieve. It builds one entry per SKU barcode (`sku`, `uom` from UomCode or EA, `barcode`, `qtyPerUom`) and compares it with the newest `WMS/asm/master/barcode` message in the MQTT log, showing the counts and the added, removed and changed barcodes. It says: "This replaces the ASM's barcode list with what the WMS has now." When barcodes would be removed, a checkbox must be ticked before Send.

Send publishes one message, `{"id": ..., "syncType": "full", "barcodes": [...]}`, on `WMS/asm/master/barcode` at QoS 1 without retain, from its own MQTT connection with a unique client id, and waits up to 10 s for the ack on `WMS/asm/master/barcode/ack`. This is only done after the confirmation in that dialog; preview publishes nothing. It refuses to send if the WMS could not be read or returned no barcodes, and if there are removals that were not confirmed. Each forced sync is saved (time, counts, result) and listed in the dialog.

The WMS `Sku` field is a name, not the ASM code. A barcode already in the latest WMS master keeps that master's numeric code. A new barcode gets a code worked out from the WMS id only when material id x 10010, or MaterialSku id x 10010, reproduces every known code; otherwise its code is unknown and Send is blocked, so a name is never sent as `sku`. Send is also blocked when an existing code would change, unless that is confirmed with its own checkbox. Create in WMS never writes the entered WMS SKU code into the app's ASM SKU. If the ASM SKU is empty, it is filled with the master's code when the barcode is already listed, or with the new WMS id x 10010 when that rule is confirmed; otherwise Pull from WMS fills it later.

Assumptions: the message `id` is the latest logged WMS master id + 1, or the epoch time in milliseconds when no master id is known. QoS 1 and retain false follow the lab tutorial script, because the MQTT log cannot show the QoS the WMS publishes at (the console subscribes at QoS 0, so stored messages show QoS 0). The ack topic and the shape of the WMS List answer have not been checked against the real WMS.

## Waves

**Waves** sends one order wave straight to the ASM. Press **Send** and confirm. That confirmation, and the confirmed Push to ASM dialog, are the only times the console publishes anything. The message is JSON at QoS 1 on `WMS/asm/wave/download`:

```json
{"waveNo":"WAVE-APP-20260809143000","warehouseId":"WH01","orders":[{"orderNo":"ORD-APP-20260809143000","consigneeId":"CUST-101","route":"ALPHAA-1","stop":"Stop A1","items":[{"orderLineNo":1,"sku":"140140","skuDescription":"cadburry cookies 50g (2 x 25g)","qty":3,"uom":"EA","volume":0}]}]}
```

`sku` in that payload is the product's ASM SKU code, not the vision label (`cookie_top` is not a valid wave SKU). The wave client id is `utm-console-wave-<suffix>`, stored in the station database. It is not the MQTT log client and it is not `utm-pi-agent`. It subscribes to `WMS/asm/wave/download/ack` before it publishes, and it also subscribes to `ASM/wms/#` so it can attach progress. Those subscriptions do not publish. There is no will message.

The ack is keyed by `waveNo`. `result: 1` includes `gridAssignments` of `{orderNo, gridNo}`. `result: 0` includes `message`, for example when a wave is already active or the SKU is unknown on the ASM. If nothing arrives within 15 seconds the page shows **No reply from ASM within 15 s**.

The WMS has no record of a wave sent from this page. The ASM still publishes completion, including on `ASM/wms/order/complete`, and the WMS receives those messages too. A WMS wave and an app wave cannot both be active; the ASM rejects the second one. Saved waves keep the payload, the time, the ack, and later completion messages whose `waveNo` or `orderNo` matches. **Resend as copy** fills the form with a new wave number and does not publish until you send again.

## Responder

In responder mode the agent subscribes to:

- `ASM/wms/barcode/identify`
- `WMS/asm/master/barcode`
- `WMS/vision/identify/control`

A NOREAD is `{id, result: 0, barcode: null}` on `ASM/wms/barcode/identify`. The agent waits `identify_delay` (default 2.0 s), takes the latest frame from the shared grabber, and `POST`s it to `<worker>/detect`. The call is capped so the ack is published inside the WMS 5 second window. The first detection label must match a SKU. The ack on `ASM/wms/barcode/identify/ack` is `{id, result, barcode, message, timestamp}` with `result: 1` only when a barcode was found. Otherwise `message` is `no read` and `barcode` is null. The trial stores the worker error when the call failed.

`WMS/vision/identify/control` accepts `{"mode":"responder"}`, `{"mode":"ui"}`, `{"command":"arm"}`, or `{"command":"disarm"}`.

In ASM Settings, **3rd Party Camera Setup** must be on or the line will not send NOREAD messages to this agent.

Recent trials, including errors:

```bash
curl -s http://127.0.0.1:8090/api/responder/trials
```

The same path is proxied by the console at `/api/responder/trials`.

The stacklight shows green when the broker is connected and the responder is armed, and amber when idle.

## Inference worker and named models

Weights are files in the worker volume at `/data/models/<name>.pt`. `catalog.json` records each name as `trained` (written by a training job from this app) or `imported` (uploaded from the Inference page, or any `.pt` already in that directory that this app did not record).

On first start, an existing `/data/models/detector.pt` — including one copied in by hand — is registered as imported model `detector` and stays the active model until you choose another. The app never deletes an imported file and will not overwrite it. Training aimed at an imported name is refused before the job starts. Training aimed at a new name creates it. The Capture page defaults that name to `app-trained`, not `detector`. Training aimed at a name that is already `trained` replaces that file only after new weights exist.

**Use this model** selects what `/detect` and `/health` load. **Import** uploads a `.pt`. If the name is taken, the worker rejects it.

Training writes `data.yaml` with an absolute `path:` so Ultralytics can find the images. Plan on about 30 to 50 labelled frames per product before the model is useful. Mosaic and heavy augmentation stay off under 60 images.

The station camera overlay asks the worker to score the current frame. Boxes are that result. If the worker is down, the overlay is empty and the page says the worker was not found or timed out.

| Method | Role |
| --- | --- |
| `GET /health` | Active model, device, classes |
| `POST /detect` | Multipart field `frame`, form field `conf` |
| `GET /models` | Name, origin, size, modified time, classes, which one is active |
| `POST /models/active` | JSON `{"name": "..."}` |
| `POST /models/import` | Multipart `file` and form `name` |
| `POST /train` | Zip with `images/`, `labels/`, `classes.json`, and form `model_name` |
| `GET /train/status` | Latest job, or `?job_id=` |
| `GET /model` | The active weights file |

## Deploy

Console, from the repository root:

```bash
docker compose up -d --build
```

Open `http://<this-machine>:8080`.

Pi agent, on the Pi, after vision-identify is stopped:

```bash
cd pi-agent
docker compose -f docker-compose.pi.yml up -d --build
```

Update everything on the GPU workstation with one command. It pulls, rebuilds the console and the worker, restarts both and checks the worker:

```bash
./update.sh
```

Run it without options. It checks whether a training run is in progress and whether an NVIDIA GPU is present. Only when a choice is really needed does it show a numbered menu, where each option has a one-line description: for example, cancel the training run and update, update the console only, or wait and exit. Press Enter for the first option. When it is not run from a terminal, it uses safe defaults: it stops rather than interrupt a training run, and it builds a CPU worker when no NVIDIA GPU is found.

The worker image installs torch from `TORCH_INDEX`, which defaults to the CUDA 12.8 wheels (`https://download.pytorch.org/whl/cu128`). Blackwell GPUs such as the RTX 5090 (sm_120) need CUDA 12.8 wheels, which start with PyTorch 2.7. The CUDA 12.4 index stops at PyTorch 2.6.0, which has no sm_120 kernels. CUDA 12.8 wheels need NVIDIA driver 570 or newer on the host. The image also bakes in `yolov8n.pt`, `yolo11n.pt` and the Arial font, so training never downloads anything.

The worker image is built with BuildKit, uv and a package cache that is kept between builds. The first build after this change downloads torch once more, because the cache is new. Later builds reuse the cached wheels, and `./update.sh` skips the worker build altogether when nothing under `inference-worker/` changed and the image was built with the same `TORCH_INDEX`. When that menu appears, it also offers a full rebuild that ignores the build cache.

By hand, the worker on its own:

```bash
cd inference-worker
docker compose -f docker-compose.worker.yml build   # CUDA 12.8 torch by default
docker compose -f docker-compose.worker.yml -f docker-compose.gpu.yml up -d
# CPU only: TORCH_INDEX=https://download.pytorch.org/whl/cpu docker compose -f docker-compose.worker.yml up -d --build
```

A training run that prints nothing for `TRAIN_STALL_SECONDS` (default 300) is killed and marked failed. Training output is shown live in Capture & train, and a run can be cancelled there. `GET /health` on the worker also reports the torch build and whether it has kernels for the GPU.

Redeploy with `./update.sh` after pulling. The Pi and worker volumes keep SQLite, config, and weights. A hand-copied `detector.pt` stays imported.

### Develop the console without Docker

```bash
python3 -m venv .venv
.venv/bin/pip install -r web/backend/requirements.txt
cd web/frontend && npm install && npm run build && cd ../..
DATA_DIR=web/data STATION_DB=web/data/station.db STATIC_DIR=web/frontend/dist \
  .venv/bin/uvicorn main:app --app-dir web/backend --host 0.0.0.0 --port 8080
```

For UI work, run `npm run dev` in `web/frontend`. Vite proxies `/api` to port `8080`.

## Topics

- `ASM/wms/barcode/identify`
- `ASM/wms/barcode/identify/ack`
- `WMS/asm/master/barcode`
- `WMS/vision/identify/control`
- `WMS/vision/identify/status`

## Troubleshooting

**PowerShell.** `curl` in Windows PowerShell is `Invoke-WebRequest`. Use `curl.exe` when you paste the commands above, or call `Invoke-RestMethod`.

**The Pi cannot reach the worker, or the worker cannot reach the Pi.** The Pi is on `10.20.21.x`. If the worker or the console sits on another subnet, both directions must route. From the Pi, `curl.exe` is not relevant; use `curl -sv http://<worker>:8095/health`. From the worker, `curl -sv http://10.20.21.18:8090/health`. A timeout here is a route or firewall problem, not an empty model.

**NOREAD never arrives.** Confirm responder mode is armed, the broker test on Connect succeeded, the Pi MQTT line says connected, and ASM **3rd Party Camera Setup** is on.

**Trials.** On the Pi, `curl -s http://127.0.0.1:8090/api/responder/trials`. Each item has the request, the ack, `latency_ms`, and `error` when the worker did not score the frame.

**Camera busy.** Stop `vision-identify` before starting the agent. `/api/capabilities` then reports whether `/dev/video0` is held.

**Stacklight busy.** Another consumer still holds the lines. Stop that process or stop this container. Do not edit the host gpio config.

The LAN is treated as trusted. Leave the Pi API token empty only on a network you control, or set a token on Connect and push it. Passwords and tokens are stored in the station database and in `/data/config.json` on the Pi (mode `0600`). They are not in this repository.

## Upload dataset and Grow dataset

On **Capture & train**, with a product selected, **Upload dataset** adds images to that product. You can choose several jpg or png images, or a `.zip`. A zip may be a YOLO dataset (`images/` and `labels/*.txt`, optionally `data.yaml` or `classes.txt`) or just images. Each image becomes a frame. A YOLO label gives the frame its single box; if a label file has several boxes, the box whose class name matches the product SKU or name is used, otherwise the largest box, and the result says how many label files had several boxes. Images without labels come in not boxed, to box in the editor. Files must be jpg, png or zip; an image may be up to 25 MB. PNG and other formats are stored as JPEG, at the same pixel size (captured frames are not resized either), and EXIF rotation is applied. Images already uploaded to the product are skipped by content hash. The result reads, for example, `12 added, 9 with boxes, 2 skipped (2 already uploaded)`.

**Grow dataset** makes augmented copies of the boxed original frames of the product, 2, 3 or 5 copies per frame (default 3). Each copy is randomised with a seed based on the source frame, and may use: horizontal flip, rotation up to 10 degrees, scale from 0.85 to 1.15 and a shift up to 8 percent, brightness and contrast, hue and saturation, slight blur, and noise. The box is transformed with the image: flipped, and for rotation, scale and shift recomputed as the axis-aligned bounds of the rotated box corners and clamped to the image. Boxes stay straight. Copies are tagged **Copy**, linked to their source frame, and never used as sources for further growing. **Remove copies** deletes all copies of the product, and deleting a source frame deletes its copies. The header shows originals and copies.

Grow dataset runs as a background job. The button starts it and returns at once, and the button then shows the progress, for example `Growing 12 of 90`, until it finishes. The image work runs in a separate worker process, and the console process writes the copies to the database, so the camera preview, Pi status and thumbnails keep working while it runs. Only one grow job per product can run at a time. If the page is reloaded while a job runs, it picks up that job's progress. Upload dataset does its image decoding and conversion in a worker thread, off the request loop. Noise is added with Pillow's built-in noise instead of a per-pixel Python loop. If a thumbnail fails to load, it is retried a few times with a short backoff.

Training includes uploaded and copied frames like captured ones. The worker turns mosaic off when the dataset has fewer than 60 images; copies count toward that number, because they are separate training images.

The console now uses Pillow (added to `web/backend/requirements.txt`) for image decoding and augmentation.

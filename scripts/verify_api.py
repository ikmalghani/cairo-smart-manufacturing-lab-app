"""Exercise the web, Pi agent, and inference worker APIs without hardware."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        raise SystemExit(f"FAIL {name} {detail}")
    print(f"ok {name}")


def verify_web() -> None:
    tmp = tempfile.mkdtemp(prefix="utm-web-")
    os.environ["DATA_DIR"] = tmp
    os.environ["STATION_DB"] = str(Path(tmp) / "station.db")
    sys.path.insert(0, str(ROOT / "web" / "backend"))
    from fastapi.testclient import TestClient
    import main as web

    with TestClient(web.app) as client:
        health = client.get("/api/health")
        check("health", health.status_code == 200 and health.json()["ok"])
        models = client.get("/api/models")
        check("models need worker", models.status_code == 503 and models.json()["detail"] == "Inference worker not found")

        status = client.get("/api/status").json()
        check(
            "pi missing",
            status["pi_online"] is False
            and "10.20.21.18:8090" in status["pi_error"]
            and status["pi_error_kind"] in ("timeout", "refused", "unreachable", "auth")
            and status["config_sync"]["state"] == "unknown"
            and status["stacklight"]["available"] is False
            and status["telemetry"] is None,
            str(status.get("pi_error")),
        )
        kind, message = web.classify_pi_failure(httpx.ConnectError("[Errno 111] Connection refused"), "http://10.20.21.18:8090")
        check("refused reason", kind == "refused" and message == "Connection refused at http://10.20.21.18:8090")
        kind, message = web.classify_pi_failure(httpx.ReadTimeout("timed out"), "http://10.20.21.18:8090")
        check("timeout reason", kind == "timeout" and message.startswith("Timed out connecting to "))

        created = client.post("/api/skus", json={"sku": "UTM-TEST-1", "name": "Test mailer", "barcode": "9551003999999", "uom": "EA"})
        check("sku create", created.status_code == 200, created.text)
        sku_id = created.json()["id"]
        updated = client.put(f"/api/skus/{sku_id}", json={"sku": "UTM-TEST-1", "name": "Test mailer large", "barcode": "9551003999999", "uom": "CTN"})
        check("sku update", updated.status_code == 200 and updated.json()["uom"] == "CTN")
        listed = client.get("/api/skus", params={"q": "TEST-1"}).json()["skus"]
        check("sku search", any(row["sku"] == "UTM-TEST-1" for row in listed))

        exported = client.get("/api/skus/export")
        check("sku export", exported.status_code == 200 and any(row["sku"] == "UTM-TEST-1" for row in exported.json()["skus"]))
        blob = io.BytesIO(json.dumps([{"sku": "UTM-IMP-1", "name": "Imported", "barcode": "9551003111111", "uom": "PK"}]).encode())
        imported = client.post("/api/skus/import", files={"file": ("skus.json", blob, "application/json")})
        check("sku import", imported.status_code == 200 and imported.json()["upserted"] == 1)

        synced = client.post("/api/skus/sync")
        check("sku sync", synced.status_code == 503 and "Pi agent not found" in synced.json()["detail"], synced.text)

        mode = client.post("/api/mode", json={"mode": "responder"})
        check("mode needs pi", mode.status_code == 503 and "Pi agent not found" in mode.json()["detail"])

        lamps = client.post("/api/stacklight", json={"red": True, "buzzer": True})
        check("stacklight needs pi", lamps.status_code == 503 and "Pi agent not found" in lamps.json()["detail"])

        tele = client.get("/api/telemetry").json()
        check("telemetry empty", tele["current"] is None and tele["history"] == [] and "10.20.21.18:8090" in tele["error"])

        shot = client.get("/api/camera/snapshot")
        check("snapshot missing", shot.status_code == 503 and "10.20.21.18:8090" in shot.json()["detail"], shot.text)

        boxes = client.get("/api/detections").json()
        check("detections empty", boxes["detections"] == [])

        sample = client.post("/api/capture", json={"sku_id": sku_id})
        check("capture missing", sample.status_code == 503 and "10.20.21.18:8090" in sample.json()["detail"], sample.text)

        train = client.post("/api/train")
        check("train needs frames", train.status_code == 400)

        saved = client.put(
            "/api/inference",
            json={"inference_url": "http://10.20.21.15:8095", "inference_conf": 0.4, "inference_timeout_ms": 2500},
        ).json()
        check(
            "inference save",
            saved["inference_url"] == "http://10.20.21.15:8095"
            and saved["inference_timeout_ms"] == 2500
            and "inference_mode" not in saved
            and "inference_fallback" not in saved,
        )
        bench = client.post(
            "/api/inference/benchmark",
            json={"inference_conf": 0.4, "inference_timeout_ms": 2500},
        )
        check("benchmark needs pi", bench.status_code == 503 and "Pi agent not found" in bench.json()["detail"], bench.text)

        settings = client.put(
            "/api/settings",
            json={
                "pi_host": "10.20.21.18",
                "pi_port": 8090,
                "mqtt_host": "10.20.21.15",
                "mqtt_port": 1883,
                "mqtt_username": "asm-service",
                "mqtt_password": "station-secret",
                "identify_delay": 2.0,
            },
        ).json()
        check("settings save", settings["mqtt_password_set"] is True and "mqtt_password" not in settings)
        again = client.get("/api/settings").json()
        check("settings hidden", again["mqtt_password_set"] is True and "mqtt_password" not in again)

        pi = client.post("/api/connect/test-pi", json={"pi_host": "10.20.21.18", "pi_port": 8090}).json()
        check(
            "test pi",
            pi["ok"] is False and "10.20.21.18:8090" in pi["detail"] and pi["error_kind"] in ("timeout", "refused", "unreachable", "auth"),
            str(pi),
        )
        broker = client.post(
            "/api/connect/test-broker",
            json={"mqtt_host": "10.20.21.15", "mqtt_port": 1883, "mqtt_username": "asm-service", "use_stored_password": True},
        ).json()
        check(
            "test broker",
            broker["ok"] is True or broker["detail"] == "MQTT broker not reachable",
            str(broker),
        )
        pushed = client.post("/api/connect/push", json={"pi_host": "10.20.21.18", "pi_port": 8090, "identify_delay": 2})
        check("push config", pushed.status_code == 503 and "Pi agent not found" in pushed.json()["detail"])

        removed = client.delete(f"/api/skus/{sku_id}")
        check("sku delete", removed.status_code == 200)
        gone = client.get("/api/samples", params={"sku_id": sku_id}).json()["samples"]
        check("samples cascaded", gone == [])

        import configsync

        pi_sync = _load_module("pi_configsync", ROOT / "pi-agent" / "app" / "configsync.py")
        sample = web._config_payload(web.db.get_settings())
        sample["mqtt_password"] = "station-secret"
        web_fp = configsync.fingerprint(sample)
        pi_fp = pi_sync.fingerprint(sample)
        check("hash agrees", web_fp["hash"] == pi_fp["hash"] and web_fp["sections"] == pi_fp["sections"])
        before = configsync.fingerprint(web._config_payload(web.db.get_settings()))
        web.db.get_conn().execute(
            "INSERT INTO skus (sku, name, barcode, uom, model_status, created_at, updated_at) VALUES ('UTM-PUSH-1', 'Push mailer', '9551003888881', 'EA', 'untrained', ?, ?)",
            (web.iso_now(), web.iso_now()),
        )
        web.db.get_conn().commit()
        changed = web._config_payload(web.db.get_settings())
        diff = configsync.compare_push(changed, before["hash"], before["sections"], "2026-12-14T08:00:00+00:00")
        check(
            "sku not pushed",
            diff["state"] == "not_pushed" and diff["differs"] == ["SKU list changed"] and diff["detail"] == "Not pushed: changes since 2026-12-14T08:00:00+00:00",
            str(diff),
        )
        check("diff hides password", "station-secret" not in json.dumps(diff) and "mqtt_password" not in diff)
        current = configsync.fingerprint(changed)
        fresh = configsync.compare_push(changed, current["hash"], current["sections"], "2026-12-14T08:00:00+00:00")
        check("up to date", fresh["state"] == "up_to_date" and fresh["detail"] == "Up to date (pushed 2026-12-14T08:00:00+00:00)")
        lost = configsync.compare_push(changed, None, {}, None)
        check("config lost", lost["state"] == "not_pushed" and lost["detail"] == "Not pushed: Pi config was lost" and lost["differs"] == ["Pi has no saved config"])


def verify_pi() -> None:
    os.environ["PI_DATA"] = tempfile.mkdtemp(prefix="utm-pi-")
    sys.path.insert(0, str(ROOT / "pi-agent"))
    from fastapi.testclient import TestClient
    from app.main import app, grabber
    from app.stacklight import gpio_abi_ok, pinctrl_command, select_rp1, stacklight_command, stacklight_set_command

    check("gpio abi", gpio_abi_ok())
    check(
        "rp1 label",
        select_rp1(
            [("/dev/gpiochip0", "pinctrl-bcm2712"), ("/dev/gpiochip4", "pinctrl-rp1")]
        )
        == "/dev/gpiochip4"
        and select_rp1([("/dev/gpiochip0", "pinctrl-rp1"), ("/dev/gpiochip4", "pinctrl-bcm2712")])
        == "/dev/gpiochip0"
        and select_rp1([("/dev/gpiochip0", "pinctrl-bcm2835")]) is None,
    )
    check("stacklight cli order", stacklight_command("red", True) == ["stacklight", "on", "red"])
    check("stacklight cli off", stacklight_command("amber", False) == ["stacklight", "off", "amber"])
    check("stacklight set", stacklight_set_command("green", True) == ["stacklight", "set", "green", "1"])
    check("stacklight set off", stacklight_set_command("buzzer", False) == ["stacklight", "set", "buzzer", "0"])
    check("pinctrl active low", pinctrl_command(7, True) == ["pinctrl", "set", "7", "op", "dl"])
    check("pinctrl off", pinctrl_command(25, False) == ["pinctrl", "set", "25", "op", "dh"])

    with TestClient(app) as client:
        before = grabber.releases
        held = grabber.held
        health = client.get("/health").json()
        check("pi health", health["ok"] and health["stacklight_error"] and health["gpio_stacklight"] is False)
        caps = client.get("/api/capabilities").json()
        check("pi held", caps["camera_held"] is True and held is True and caps["camera"] is False)
        check("pi camera", caps["camera_error"] == "Camera not found: /dev/video0")
        check(
            "pi stacklight",
            caps["gpio_stacklight"] is False and str(caps["stacklight_error"]).startswith("Stacklight not found:"),
            str(caps.get("stacklight_error")),
        )
        check("pi dht", caps["dht11"] is False and caps["dht_error"] == "DHT11 not found")
        check(
            "pi mqtt",
            caps["mqtt_connected"] is True or caps["mqtt_error"] == "MQTT broker not reachable",
        )
        first = client.post("/api/mode", json={"mode": "responder"}).json()
        second = client.post("/api/mode", json={"mode": "ui"}).json()
        check("pi mode keeps camera", first["camera_held"] and second["camera_held"] and grabber.releases == before)
        shot = client.get("/api/camera/snapshot")
        check("pi snapshot", shot.status_code == 503 and shot.json()["detail"] == "Camera not found: /dev/video0")
        tele = client.get("/api/telemetry").json()
        check("pi dht reading", tele["temp_c"] is None and tele["error"] == "DHT11 not found")
        lamps = client.post("/api/stacklight", json={"red": True})
        check("pi lamp", lamps.status_code == 503 and str(lamps.json()["detail"]).startswith("Stacklight not found:"))
        client.post(
            "/api/config",
            json={
                "identify_delay": 0,
                "barcodes": [{"sku": "UTM-MAIL-300", "barcode": "9551003000018", "uom": "CTN", "qtyPerUom": 1}],
                "inference_url": "http://127.0.0.1:1",
                "inference_timeout_ms": 300,
            },
        )
        trials = client.get("/api/responder/trials").json()["trials"]
        check("pi trials", trials == [])

        from app.configsync import fingerprint
        from app.main import CONFIG_PATH, reload_config

        payload = {
            "mqtt_host": "10.20.21.15",
            "mqtt_port": 1883,
            "mqtt_username": "asm-service",
            "mqtt_password": "station-secret",
            "identify_delay": 2.0,
            "topic_identify": "ASM/wms/barcode/identify",
            "topic_ack": "ASM/wms/barcode/identify/ack",
            "topic_master": "WMS/asm/master/barcode",
            "topic_control": "WMS/vision/identify/control",
            "topic_status": "WMS/vision/identify/status",
            "trainserver_url": "http://10.20.21.15:7861",
            "inference_url": "http://10.20.21.15:8095",
            "inference_model_name": "detector",
            "inference_conf": 0.4,
            "inference_timeout_ms": 2500,
            "barcodes": [{"sku": "UTM-PUSH-1", "uom": "EA", "barcode": "9551003888881", "qtyPerUom": 1}],
        }
        posted = client.post("/api/config", json=payload)
        body = posted.json()
        expect = fingerprint(payload)
        check("pi stored hash", posted.status_code == 200 and body["config_hash"] == expect["hash"], posted.text)
        check("push hides password", "station-secret" not in posted.text and "mqtt_password" not in body)
        caps = client.get("/api/capabilities").json()
        check("pi reports hash", caps["config_hash"] == expect["hash"] and caps["config_sections"]["barcodes"] == expect["sections"]["barcodes"])
        check("capabilities hide password", "station-secret" not in json.dumps(caps) and "mqtt_password" not in caps)
        stored = client.get("/api/config").json()
        check("config read hides password", stored["mqtt_password_set"] is True and "station-secret" not in json.dumps(stored) and "mqtt_password" not in stored)
        CONFIG_PATH.unlink()
        reload_config()
        lost = client.get("/api/capabilities").json()
        check("pi config lost", lost["config_hash"] is None and lost["config_received_at"] is None)

        from app.infer import detect as score_frame
        from app.main import responder

        empty = score_frame(b"", 0.4, {"inference_url": "http://127.0.0.1:1", "inference_timeout_ms": 300, "identify_delay": 0})
        check("empty frame", empty["detections"] == [] and empty["error"] == "Camera not found: /dev/video0")
        missed = score_frame(b"not-a-jpeg", 0.4, {"inference_url": "http://127.0.0.1:1", "inference_timeout_ms": 300, "identify_delay": 0})
        check("worker down", missed["detections"] == [] and str(missed["error"]).startswith("Inference worker not found"))
        responder.update_config({"inference_url": "http://127.0.0.1:1", "inference_timeout_ms": 300, "identify_delay": 0, "barcodes": []})
        noread = responder.handle_noread({"id": "noread-1", "result": 0, "barcode": None})
        check(
            "noread no barcode",
            noread["ack"]["result"] == 0 and noread["ack"]["barcode"] is None and noread["ack"]["message"] == "no read" and noread["error"],
        )
        recorded = client.get("/api/responder/trials").json()["trials"]
        check(
            "trial records error",
            recorded
            and recorded[0]["error"]
            and recorded[0]["response"]["message"] == "no read"
            and recorded[0]["reason"] == "camera frame empty"
            and recorded[0]["frame_bytes"] == 0
            and recorded[0]["detections"] == [],
        )

        import app.responder as responder_mod

        responder.update_config(
            {
                "identify_delay": 0,
                "inference_timeout_ms": 300,
                "inference_url": "http://127.0.0.1:1",
                "barcodes": [{"sku": "cookie_top", "barcode": "9551003000018", "uom": "EA"}],
            }
        )
        before = list(responder.config["barcodes"])
        master_topic = responder.config["topic_master"]

        class MasterMessage:
            def __init__(self, body: dict) -> None:
                self.topic = master_topic
                self.payload = json.dumps(body).encode()

        responder._on_message(
            None,
            None,
            MasterMessage(
                {
                    "syncType": "full",
                    "barcodes": [
                        {"sku": "140140", "barcode": "999"},
                        {"sku": "cookie_top", "barcode": "9551003999000"},
                    ],
                }
            ),
        )
        rows = responder.config["barcodes"]
        check(
            "master merge keeps rows",
            len(rows) == 1 and rows[0]["sku"] == "cookie_top" and rows[0]["barcode"] == "9551003999000" and rows[0]["uom"] == "EA",
            str(rows),
        )
        check("master did not add wms sku", all(row["sku"] != "140140" for row in rows) and len(before) == 1)

        jpeg = b"\xff\xd8\xff\xd9"
        responder.grabber.latest = lambda: (jpeg, None)  # type: ignore[method-assign]

        def scored(_jpeg, _conf, _config):
            return {
                "detections": [{"label": "cookie_top", "conf": 0.749, "bbox": [0.1, 0.2, 0.4, 0.6]}],
                "device": "CUDA: test",
                "model_name": "detector",
                "model_loaded": True,
            }

        responder_mod.detect = scored
        matched = responder.handle_noread({"id": "noread-2", "result": 0, "barcode": None})
        check(
            "identified trial",
            matched["reason"] == "identified"
            and matched["sku_match"] is True
            and matched["ack"]["barcode"] == "9551003999000"
            and matched["model_loaded"] is True
            and matched["model_name"] == "detector",
        )
        responder_mod.detect = lambda _jpeg, _conf, _config: {
            "detections": [{"label": "cookie_top", "conf": 0.749, "bbox": [0.1, 0.2, 0.4, 0.6]}],
            "device": "CUDA: test",
            "model_name": "detector",
            "model_loaded": True,
        }
        responder.update_config({"barcodes": [{"sku": "other", "barcode": "1", "uom": "EA"}], "identify_delay": 0})
        missed_label = responder.handle_noread({"id": "noread-3", "result": 0, "barcode": None})
        check(
            "label without sku",
            missed_label["reason"] == "label cookie_top has no SKU in Pi list"
            and missed_label["ack"]["message"] == "no read"
            and missed_label["detections"][0]["conf"] == 0.749,
        )
        listed = client.get("/api/responder/trials").json()["trials"]
        check("trial index", listed[0]["index"] == 0 and listed[0]["reason"] == missed_label["reason"])
        frame = client.get("/api/responder/trials/0/frame")
        check("trial frame", frame.status_code == 200 and frame.content == jpeg)
        missing_frame = client.get("/api/responder/trials/50/frame")
        check("missing trial frame", missing_frame.status_code == 404)


def _wait_job(client, job_id: str) -> dict:
    deadline = time.time() + 6
    state: dict = {}
    while time.time() < deadline:
        state = client.get("/train/status", params={"job_id": job_id}).json()
        if state["status"] in ("done", "failed"):
            return state
        time.sleep(0.2)
    return state


def verify_worker() -> None:
    data = Path(tempfile.mkdtemp(prefix="utm-worker-"))
    os.environ["DATA_DIR"] = str(data)
    os.environ["MODEL_PATH"] = str(data / "models" / "detector.pt")
    sys.path.insert(0, str(ROOT / "inference-worker"))
    from fastapi.testclient import TestClient
    from PIL import Image
    from app.catalog import ModelGuard, import_exists, publish_trained, refuse_imported
    from app.main import app

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (20, 20, 21)).save(buf, format="JPEG")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("classes.json", json.dumps(["UTM-MAIL-300"]))
        zf.writestr("images/1.jpg", buf.getvalue())
        zf.writestr("labels/1.txt", "0 0.5 0.5 0.2 0.2\n")
    dataset = archive.getvalue()

    def train(client, name: str):
        return client.post("/train", files={"dataset": ("d.zip", dataset, "application/zip")}, data={"model_name": name})

    with TestClient(app) as client:
        health = client.get("/health").json()
        check("worker health", health["status"] == "ok" and "device" in health and health["model_loaded"] is False)
        detected = client.post("/detect", files={"frame": ("f.jpg", buf.getvalue(), "image/jpeg")}, data={"conf": "0.40"}).json()
        check(
            "worker detect",
            detected["detections"] == [] and "latency_ms" in detected and detected["model_loaded"] is False,
        )
        missing = client.get("/model")
        check("worker model absent", missing.status_code == 404)

        models_dir = data / "models"
        models_dir.mkdir(parents=True, exist_ok=True)
        detector = models_dir / "detector.pt"
        original = b"production-weights"
        detector.write_bytes(original)
        listed = client.get("/models").json()
        found = {row["name"]: row for row in listed["models"]}
        check(
            "detector imported",
            found["detector"]["origin"] == "imported" and found["detector"]["active"] is True and listed["active"] == "detector",
            str(listed),
        )

        refused = train(client, "detector")
        check("refuse imported", refused.status_code == 409 and refused.json()["detail"] == refuse_imported("detector"), refused.text)
        check("detector untouched", detector.read_bytes() == original)

        created = train(client, "app-trained")
        check("create model", created.status_code == 200 and created.json()["status"] == "queued" and created.json()["model_name"] == "app-trained")
        created_state = _wait_job(client, created.json()["job_id"])
        check(
            "create did not write weights",
            created_state["status"] == "failed" and not (models_dir / "app-trained.pt").exists(),
            created_state.get("log", "")[-200:],
        )
        check("detector still untouched", detector.read_bytes() == original)

        trained = models_dir / "station.pt"
        trained.write_bytes(b"trained-weights")
        (models_dir / "catalog.json").write_text(
            json.dumps(
                {
                    "active": "detector",
                    "models": {"detector": {"origin": "imported"}, "station": {"origin": "trained"}},
                }
            )
        )
        overwrite = train(client, "station")
        check("overwrite trained", overwrite.status_code == 200 and overwrite.json()["status"] == "queued", overwrite.text)
        overwrite_state = _wait_job(client, overwrite.json()["job_id"])
        check(
            "overwrite waits for real weights",
            overwrite_state["status"] == "failed" and trained.read_bytes() == b"trained-weights",
            overwrite_state.get("log", "")[-200:],
        )
        standin = models_dir / "best-standin.pt"
        standin.write_bytes(b"new-trained-weights")
        publish_trained("station", standin)
        check("trained file replaced", trained.read_bytes() == b"new-trained-weights")
        try:
            publish_trained("detector", standin)
            raise SystemExit("imported overwrite was allowed")
        except ModelGuard as exc:
            check("publish refuses imported", exc.status == 409 and exc.detail == refuse_imported("detector"))
        check("detector after publish", detector.read_bytes() == original)

        collision = client.post(
            "/models/import",
            files={"file": ("other.pt", b"replacement", "application/octet-stream")},
            data={"name": "detector"},
        )
        check("upload collision", collision.status_code == 409 and collision.json()["detail"] == import_exists("detector"), collision.text)
        check("import left detector", detector.read_bytes() == original)

        imported = client.post(
            "/models/import",
            files={"file": ("line-b.pt", b"line-b-weights", "application/octet-stream")},
            data={"name": "line-b"},
        )
        check("upload new", imported.status_code == 200 and imported.json()["origin"] == "imported" and imported.json()["name"] == "line-b")
        chosen = client.post("/models/active", json={"name": "line-b"})
        check("activate", chosen.status_code == 200 and chosen.json()["active"] is True)
        health = client.get("/health").json()
        check(
            "active path",
            health["model_name"] == "line-b" and health["model_path"].endswith("line-b.pt") and health["model_loaded"] is False,
            str(health),
        )
        again = {row["name"]: row for row in client.get("/models").json()["models"]}
        check("detector remains imported", again["detector"]["origin"] == "imported" and again["detector"]["active"] is False)


if __name__ == "__main__":
    import subprocess

    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    if which == "all":
        for name in ("web", "pi", "worker"):
            subprocess.check_call([sys.executable, __file__, name])
        print("all api checks passed")
    elif which == "web":
        verify_web()
    elif which == "pi":
        verify_pi()
    elif which == "worker":
        verify_worker()
    else:
        raise SystemExit(f"unknown target {which}")

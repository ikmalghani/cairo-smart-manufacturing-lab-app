"""Exercise the web, Pi agent, and inference worker APIs without hardware."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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

        status = client.get("/api/status").json()
        check("demo status", status["run_mode"] == "demo" and status["simulated"] is True)

        created = client.post("/api/skus", json={"sku": "UTM-TEST-1", "name": "Test mailer", "barcode": "9551003999999", "uom": "EA"})
        check("sku create", created.status_code == 200, created.text)
        sku_id = created.json()["id"]
        updated = client.put(f"/api/skus/{sku_id}", json={"sku": "UTM-TEST-1", "name": "Test mailer large", "barcode": "9551003999999", "uom": "CTN"})
        check("sku update", updated.status_code == 200 and updated.json()["uom"] == "CTN")
        listed = client.get("/api/skus", params={"q": "TEST-1"}).json()["skus"]
        check("sku search", any(row["sku"] == "UTM-TEST-1" for row in listed))

        exported = client.get("/api/skus/export")
        check("sku export", exported.status_code == 200 and exported.json()["skus"])
        blob = io.BytesIO(json.dumps([{"sku": "UTM-IMP-1", "name": "Imported", "barcode": "9551003111111", "uom": "PK"}]).encode())
        imported = client.post("/api/skus/import", files={"file": ("skus.json", blob, "application/json")})
        check("sku import", imported.status_code == 200 and imported.json()["upserted"] == 1)

        synced = client.post("/api/skus/sync").json()
        check(
            "sku sync",
            synced["simulated"] is True and synced["payload"]["syncType"] == "full" and "barcodes" in synced["payload"],
        )

        mode = client.post("/api/mode", json={"mode": "responder"}).json()
        check("mode responder", mode["mode"] == "responder" and mode["stacklight"]["green"] is True and mode["stacklight"]["amber"] is False)
        back = client.post("/api/mode", json={"mode": "ui"}).json()
        check("mode ui", back["mode"] == "ui" and back["stacklight"]["amber"] is True)

        lamps = client.post("/api/stacklight", json={"red": True, "buzzer": True}).json()
        check("stacklight", lamps["red"] is True and lamps["buzzer"] is True)
        off = client.post("/api/stacklight/off").json()
        check("stacklight off", off["red"] is False and off["green"] is False and off["buzzer"] is False)
        blink = client.post("/api/stacklight/blink")
        check("blink", blink.status_code == 200)

        tele = client.get("/api/telemetry").json()
        check("telemetry", tele["current"]["temp_c"] > 0 and len(tele["history"]) > 10)

        shot = client.get("/api/camera/snapshot")
        check("snapshot", shot.status_code == 200 and shot.content[:2] == b"\xff\xd8")

        boxes = client.get("/api/detections").json()
        check("detections", boxes["simulated"] is True and boxes["detections"][0]["bbox"])

        sample = client.post("/api/capture", json={"sku_id": sku_id})
        check("capture", sample.status_code == 200, sample.text)
        sample_id = sample.json()["id"]
        annotated = client.put(f"/api/samples/{sample_id}", json={"bbox": [0.3, 0.4, 0.6, 0.7]})
        check("annotate", annotated.status_code == 200 and annotated.json()["bbox"][0] == 0.3)
        image = client.get(f"/api/samples/{sample_id}/image")
        check("sample image", image.status_code == 200 and image.content[:2] == b"\xff\xd8")

        train = client.post("/api/train")
        check("train start", train.status_code == 200 and train.json()["simulated"] is True)
        deadline = time.time() + 8
        state = {}
        while time.time() < deadline:
            state = client.get("/api/train/status").json()
            if state.get("status") in ("done", "failed"):
                break
            time.sleep(0.3)
        check("train done", state.get("status") == "done", str(state.get("log", "")[-180:]))

        dry = client.post("/api/simulate-noread", params={"sku_id": sku_id}).json()
        check(
            "simulate noread",
            dry["ack"]["result"] == 1 and dry["ack"]["barcode"] == "9551003999999" and "latency_ms" in dry,
        )

        saved = client.put(
            "/api/inference",
            json={"inference_mode": "remote", "inference_conf": 0.4, "inference_timeout_ms": 2500, "inference_fallback": True},
        ).json()
        check("inference save", saved["inference_mode"] == "remote" and saved["inference_timeout_ms"] == 2500)
        bench = client.post(
            "/api/inference/benchmark",
            json={"inference_mode": "local", "inference_conf": 0.4, "inference_timeout_ms": 2500, "inference_fallback": True},
        ).json()
        check(
            "benchmark",
            bench["ok"] and bench["device"] == "CPU: Raspberry Pi 5" and bench["latency_ms"] >= 100,
            str(bench),
        )
        remote = client.post(
            "/api/inference/benchmark",
            json={"inference_mode": "remote", "inference_url": "http://10.20.21.15:8095", "inference_conf": 0.4, "inference_timeout_ms": 2500, "inference_fallback": True},
        ).json()
        check("benchmark remote", remote["device"] == "CUDA: RTX 5090" and remote["simulated"] is True)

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
        check("test pi", pi["ok"] and pi["simulated"] and pi["capabilities"]["camera"] is True)
        broker = client.post(
            "/api/connect/test-broker",
            json={"mqtt_host": "10.20.21.15", "mqtt_port": 1883, "mqtt_username": "asm-service", "use_stored_password": True},
        ).json()
        check("test broker", broker["ok"] is True)
        pushed = client.post("/api/connect/push", json={"pi_host": "10.20.21.18", "pi_port": 8090, "identify_delay": 2}).json()
        check("push config", pushed["ok"] and pushed["simulated"] and pushed["pushed"]["mqtt_password"] == "")

        removed = client.delete(f"/api/skus/{sku_id}")
        check("sku delete", removed.status_code == 200)
        gone = client.get("/api/samples", params={"sku_id": sku_id}).json()["samples"]
        check("samples cascaded", gone == [])


def verify_pi() -> None:
    os.environ["PI_DATA"] = tempfile.mkdtemp(prefix="utm-pi-")
    sys.path.insert(0, str(ROOT / "pi-agent"))
    from fastapi.testclient import TestClient
    from app.main import app, grabber

    with TestClient(app) as client:
        before = grabber.releases
        held = grabber.held
        check("pi health", client.get("/health").json()["ok"])
        caps = client.get("/api/capabilities").json()
        check("pi held", caps["camera_held"] is True and held is True)
        first = client.post("/api/mode", json={"mode": "responder"}).json()
        second = client.post("/api/mode", json={"mode": "ui"}).json()
        check("pi mode keeps camera", first["camera_held"] and second["camera_held"] and grabber.releases == before)
        shot = client.get("/api/camera/snapshot")
        check("pi snapshot", shot.status_code == 200 and shot.content[:2] == b"\xff\xd8")
        tele = client.get("/api/telemetry").json()
        check("pi dht", "temp_c" in tele and "humidity" in tele)
        lamps = client.post("/api/stacklight", json={"red": True}).json()
        check("pi lamp", lamps["red"] is True)
        client.post(
            "/api/config",
            json={"identify_delay": 0, "barcodes": [{"sku": "UTM-MAIL-300", "barcode": "9551003000018", "uom": "CTN", "qtyPerUom": 1}], "inference_mode": "local"},
        )
        dry = client.post("/api/simulate-noread", json={}).json()
        check("pi noread", dry["ack"]["result"] in (0, 1) and "timestamp" in dry["ack"])
        trials = client.get("/api/responder/trials").json()["trials"]
        check("pi trials", len(trials) >= 1)


def verify_worker() -> None:
    os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="utm-worker-")
    os.environ["MODEL_PATH"] = str(Path(os.environ["DATA_DIR"]) / "models" / "detector.pt")
    sys.path.insert(0, str(ROOT / "inference-worker"))
    from fastapi.testclient import TestClient
    from PIL import Image
    from app.main import app

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (20, 20, 21)).save(buf, format="JPEG")
    with TestClient(app) as client:
        health = client.get("/health").json()
        check("worker health", health["status"] == "ok" and "device" in health and health["model_loaded"] is False)
        detected = client.post("/detect", files={"frame": ("f.jpg", buf.getvalue(), "image/jpeg")}, data={"conf": "0.40"}).json()
        check("worker detect", "detections" in detected and "latency_ms" in detected and detected["device"])
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("classes.json", json.dumps(["UTM-MAIL-300"]))
            zf.writestr("images/1.jpg", buf.getvalue())
            zf.writestr("labels/1.txt", "0 0.5 0.5 0.2 0.2\n")
        queued = client.post("/train", files={"dataset": ("d.zip", archive.getvalue(), "application/zip")}).json()
        check("worker train queued", queued["status"] == "queued")
        deadline = time.time() + 6
        state = {}
        while time.time() < deadline:
            state = client.get("/train/status", params={"job_id": queued["job_id"]}).json()
            if state["status"] in ("done", "failed"):
                break
            time.sleep(0.2)
        check("worker train", state["status"] == "done", state.get("log", "")[-200:])
        missing = client.get("/model")
        check("worker model absent", missing.status_code == 404)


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

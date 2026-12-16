"""Exercise the web, Pi agent, and inference worker APIs without hardware."""

from __future__ import annotations

import asyncio
import importlib.util
import threading
import io
import json
import re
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
    os.environ["MQTT_LOG_DISABLE"] = "1"
    os.environ["WAVES_DISABLE"] = "1"
    os.environ["WAVE_ACK_TIMEOUT"] = "0.4"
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

        def plan_with(models: list[dict], active: str | None, query: str):
            web._worker_models = lambda _settings: {"active": active, "models": models}
            return client.get("/api/train/plan?" + query).json()

        rows = [
            {"name": "detector", "origin": "imported", "active": True},
            {"name": "app-trained", "origin": "trained", "active": False},
            {"name": "detector-bak-20261215-120000", "origin": "backup", "active": False},
        ]
        tune = plan_with(rows, "detector", "mode=finetune")
        check(
            "plan finetune",
            tune["target"] == "detector"
            and tune["blocked"] is None
            and tune["will_backup"] is True
            and tune["confirm"] == "This will train detector and add the new training to it. A backup of the current version will be kept.",
            str(tune),
        )
        none = plan_with([], None, "mode=finetune")
        check("plan finetune needs active", none["blocked"] and "no active model" in none["blocked"], str(none))
        fresh = plan_with(rows, "detector", "mode=scratch")
        check("plan scratch default name", fresh["target"] == "app-trained" and fresh["will_backup"] is True and "backup" in fresh["confirm"], str(fresh))
        new = plan_with(rows, "detector", "mode=scratch&model_name=line-c")
        check("plan scratch new name", new["target"] == "line-c" and new["will_backup"] is False and new["blocked"] is None, str(new))
        clash = plan_with(rows, "detector", "mode=scratch&model_name=detector")
        check("plan scratch over imported keeps a backup", clash["will_backup"] is True and clash["blocked"] is None, str(clash))
        onbackup = plan_with(rows, "detector", "mode=scratch&model_name=detector-bak-20261215-120000")
        check("plan refuses backup name", onbackup["blocked"] and "is a backup" in onbackup["blocked"], str(onbackup))
        badname = plan_with(rows, "detector", "mode=scratch&model_name=bad name")
        check("plan refuses bad name", badname["blocked"] is not None, str(badname))
        backup_active = plan_with(rows, "detector-bak-20261215-120000", "mode=finetune")
        check("plan finetune not in place on a backup", backup_active["blocked"] and "backup" in backup_active["blocked"], str(backup_active))
        web.FINETUNE_SAVE = "new_model"
        elsewhere = plan_with(rows, "detector", "mode=finetune")
        check(
            "plan finetune new model",
            elsewhere["target"] == "detector-tuned" and elsewhere["target_editable"] is True and "detector will not change" in elsewhere["confirm"],
            str(elsewhere),
        )
        web.FINETUNE_SAVE = "overwrite_backup"

        verify_train_polling(client, web)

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

        import mqtt_log

        check(
            "suback refused",
            mqtt_log.suback_warning([128]) == "MQTT log not listening: broker refused the subscription (128)",
        )
        check("suback granted", mqtt_log.suback_warning([0]) is None)
        check(
            "wildcard parent",
            mqtt_log.mqtt_topic_match("ASM/wms/barcode/#", "ASM/wms/barcode")
            and mqtt_log.mqtt_topic_match("ASM/+/barcode", "ASM/wms/barcode")
            and not mqtt_log.mqtt_topic_match("ASM/+", "ASM/wms/barcode"),
        )
        source = (ROOT / "web" / "backend" / "mqtt_log.py").read_text()
        check("mqtt read only", "will_set" not in source and "client.publish(" not in source)
        status_log = client.get("/api/mqtt-log/status").json()
        check(
            "mqtt log client",
            status_log["client_id"].startswith("utm-console-log-")
            and status_log["client_id"] != "utm-pi-agent"
            and status_log["listening"] is False
            and status_log["warning"] == "MQTT log not listening: listener is off"
            and "mqtt_password" not in status_log
            and "station-secret" not in json.dumps(status_log),
            str(status_log),
        )
        again = client.get("/api/mqtt-log/status").json()
        check("mqtt log client stable", again["client_id"] == status_log["client_id"])
        mqtt_log.record_payload("ASM/wms/barcode/identify", 0, False, json.dumps({"id": "noread-9", "result": 0}).encode())
        mqtt_log.record_payload(
            "ASM/wms/barcode/identify/ack",
            0,
            True,
            json.dumps({"id": "noread-9", "result": 1, "barcode": "955"}).encode(),
        )
        mqtt_log.record_payload("WMS/other", 0, False, b"\xff\xfe not utf8")
        huge = ("x" * (70 * 1024)).encode()
        mqtt_log.record_payload("WMS/big", 0, False, huge)
        listed = client.get("/api/mqtt-log", params={"topic": "ASM/wms/barcode/#"}).json()
        check("mqtt wildcard", listed["total"] == 2 and {row["topic"] for row in listed["messages"]} == {"ASM/wms/barcode/identify", "ASM/wms/barcode/identify/ack"})
        related = client.get("/api/mqtt-log", params={"correlation_id": "noread-9"}).json()
        check("mqtt correlation", related["total"] == 2 and all(row["correlation_id"] == "noread-9" for row in related["messages"]))
        text = client.get("/api/mqtt-log", params={"q": "955"}).json()
        check("mqtt text", text["total"] == 1 and text["messages"][0]["topic"].endswith("/ack"))
        binary = client.get("/api/mqtt-log", params={"topic": "WMS/other"}).json()
        check("mqtt binary", binary["messages"][0]["payload_base64"] is True and binary["messages"][0]["payload_size"] > 0)
        capped = client.get("/api/mqtt-log", params={"topic": "WMS/big"}).json()["messages"][0]
        check("mqtt truncated", capped["truncated"] is True and capped["payload_size"] == 70 * 1024 and len(capped["payload_text"]) == 64 * 1024)
        topics = client.get("/api/mqtt-log/topics").json()["topics"]
        check("mqtt topics", any(row["topic"] == "ASM/wms/barcode/identify/ack" and row["count"] == 1 for row in topics))
        exported = client.get("/api/mqtt-log/export", params={"format": "jsonl", "correlation_id": "noread-9"})
        check("mqtt jsonl", exported.status_code == 200 and exported.text.count("\n") == 2 and "noread-9" in exported.text)
        csv_out = client.get("/api/mqtt-log/export", params={"format": "csv", "topic": "ack"})
        check("mqtt csv", csv_out.status_code == 200 and "identify/ack" in csv_out.text and csv_out.text.startswith("id,"))
        empty = client.get("/api/mqtt-log", params={"topic": "nothing/here"}).json()
        check("mqtt empty", empty["messages"] == [] and empty["total"] == 0)
        times = [row["received_at"] for row in related["messages"]]
        ranged = client.get(
            "/api/mqtt-log",
            params={"start": min(times), "end": max(times), "correlation_id": "noread-9"},
        ).json()
        check("mqtt time", ranged["total"] == 2)
        future = client.get("/api/mqtt-log", params={"start": "2999-01-01T00:00:00.000+00:00"}).json()
        check("mqtt time empty", future["total"] == 0 and future["messages"] == [])
        page = client.get("/api/mqtt-log", params={"limit": 1, "offset": 1}).json()
        check("mqtt page", page["total"] == 4 and len(page["messages"]) == 1 and page["offset"] == 1)
        async def _first_sse() -> str:
            response = await web.mqtt_log_stream()
            agen = response.body_iterator
            try:
                chunk = await agen.__anext__()
            finally:
                await agen.aclose()
            return chunk.decode() if isinstance(chunk, bytes) else str(chunk)

        check("mqtt stream", asyncio.run(_first_sse()).startswith(": listening"))
        bounds = client.put("/api/mqtt-log/settings", json={"retain_days": 0})
        check("mqtt retain bounds", bounds.status_code == 400)
        saved_log = client.put("/api/mqtt-log/settings", json={"retain_days": 7, "max_rows": 1000, "enabled": False}).json()
        check("mqtt settings", saved_log["retain_days"] == 7 and saved_log["max_rows"] == 1000 and saved_log["enabled"] is False)

        import waves

        product = client.post(
            "/api/skus",
            json={
                "sku": "cookie_top",
                "name": "Cookie",
                "barcode": "9551003140140",
                "uom": "EA",
                "asm_sku": "140140",
                "asm_description": "cadburry cookies 50g (2 x 25g)",
            },
        )
        check("asm sku create", product.status_code == 200 and product.json()["asm_sku"] == "140140", product.text)
        cookie_id = product.json()["id"]
        plain = client.post(
            "/api/skus",
            json={"sku": "cookie_side", "name": "Cookie side", "barcode": "9551003140141", "uom": "EA"},
        )
        check("sku without asm", plain.status_code == 200 and plain.json()["asm_sku"] == "")
        found_code = client.get("/api/skus", params={"q": "140140"}).json()["skus"]
        check("asm sku search", any(row["sku"] == "cookie_top" for row in found_code))
        exported_asm = client.get("/api/skus/export").json()["skus"]
        check("asm sku export", any(row["sku"] == "cookie_top" and row["asm_sku"] == "140140" and row["asm_description"].startswith("cadburry") for row in exported_asm))
        csv_skus = client.get("/api/skus/export", params={"format": "csv"})
        check("asm sku csv", csv_skus.status_code == 200 and csv_skus.text.startswith("sku,") and "140140" in csv_skus.text)
        kept = client.post(
            "/api/skus/import",
            files={"file": ("skus.json", io.BytesIO(json.dumps([{"sku": "cookie_top", "name": "Cookie renamed", "barcode": "9551003140140", "uom": "EA"}]).encode()), "application/json")},
        )
        check("import keeps asm sku", kept.status_code == 200)
        still = client.get("/api/skus", params={"q": "cookie_top"}).json()["skus"][0]
        check("asm sku preserved", still["name"] == "Cookie renamed" and still["asm_sku"] == "140140")
        csv_body = "sku,name,barcode,uom,asm_sku,asm_description\ncookie_top,Cookie,9551003140140,EA,140141,cookies\n"
        csv_in = client.post("/api/skus/import", files={"file": ("skus.csv", io.BytesIO(csv_body.encode()), "text/csv")})
        check("asm sku csv import", csv_in.status_code == 200 and csv_in.json()["upserted"] == 1)
        renamed = client.get("/api/skus", params={"q": "cookie_top"}).json()["skus"][0]
        check("asm sku csv applied", renamed["asm_sku"] == "140141" and renamed["asm_description"] == "cookies")
        client.put(
            f"/api/skus/{cookie_id}",
            json={
                "sku": "cookie_top",
                "name": "Cookie",
                "barcode": "9551003140140",
                "uom": "EA",
                "asm_sku": "140140",
                "asm_description": "cadburry cookies 50g (2 x 25g)",
            },
        )
        master = web._master_payload()
        check(
            "master keeps vision sku",
            any(row["sku"] == "cookie_top" for row in master["barcodes"]) and all(row["sku"] != "140140" and "asm_sku" not in row for row in master["barcodes"]),
        )
        pushed = web._config_payload(web.db.get_settings())
        check("push skips asm sku", all("asm_sku" not in row and row["sku"] != "140140" for row in pushed["barcodes"]))
        wave_state = client.get("/api/waves/status").json()
        log_state = client.get("/api/mqtt-log/status").json()
        check(
            "wave client",
            wave_state["client_id"].startswith("utm-console-wave-")
            and wave_state["client_id"] != log_state["client_id"]
            and wave_state["client_id"] != "utm-pi-agent"
            and "station-secret" not in json.dumps(wave_state),
        )
        check("wave client stable", client.get("/api/waves/status").json()["client_id"] == wave_state["client_id"])
        wave_src = (ROOT / "web" / "backend" / "waves.py").read_text()
        log_src = (ROOT / "web" / "backend" / "mqtt_log.py").read_text()
        check("wave publishes once", wave_src.count(".publish(") == 1 and "WMS/asm/wave/download" in wave_src and "will_set" not in wave_src)
        check("log still silent", "client.publish(" not in log_src and "will_set" not in log_src)

        def wave_body(wave_no: str, sku_id: int = cookie_id, qty: int = 3, order_no: str = "ORD-TEST-202608-0999"):
            return {
                "waveNo": wave_no,
                "warehouseId": "WH02",
                "orders": [
                    {
                        "orderNo": order_no,
                        "consigneeId": "CUST-101",
                        "route": "ALPHAA-1",
                        "stop": "Stop A1",
                        "lines": [{"sku_id": sku_id, "qty": qty, "uom": "EA"}],
                    }
                ],
            }

        missing = client.post("/api/waves", json=wave_body("WAVE-MISS", plain.json()["id"]))
        check("wave needs asm sku", missing.status_code == 400 and "cookie_side" in missing.json()["detail"])
        check("wave qty", client.post("/api/waves", json=wave_body("WAVE-QTY", qty=0)).status_code == 400)
        duplicate = wave_body("WAVE-DUP")
        duplicate["orders"].append(dict(duplicate["orders"][0]))
        check("wave unique orders", client.post("/api/waves", json=duplicate).status_code == 400)
        check("wave needs a line", client.post("/api/waves", json={"waveNo": "WAVE-EMPTY", "warehouseId": "WH01", "orders": []}).status_code == 400)
        preview = client.post("/api/waves/preview", json=wave_body("WAVE-PREVIEW"))
        preview_item = preview.json()["payload"]["orders"][0]["items"][0]
        check(
            "wave preview",
            preview.status_code == 200
            and preview_item["sku"] == "140140"
            and preview_item["skuDescription"] == "cadburry cookies 50g (2 x 25g)"
            and preview_item["orderLineNo"] == 1
            and preview_item["volume"] == 0
            and waves.sender.published == [],
        )
        before_block = len(waves.sender.published)
        waves.sender.ack_subscribed = False
        blocked = client.post("/api/waves", json=wave_body("WAVE-BLOCK"))
        check(
            "wave waits for subscribe",
            blocked.status_code == 200
            and blocked.json()["status"] == "failed"
            and "ack subscription" in blocked.json()["message"]
            and len(waves.sender.published) == before_block,
            blocked.text,
        )
        waves.sender.ack_subscribed = True

        def deliver_ack(wave_no: str, body: dict) -> None:
            deadline = time.time() + 2
            while time.time() < deadline:
                if any(item["payload"]["waveNo"] == wave_no for item in waves.sender.published):
                    waves.sender.deliver(waves.WAVE_ACK, json.dumps(body).encode())
                    return
                time.sleep(0.01)

        threading.Thread(
            target=deliver_ack,
            args=("WAVE-OK", {"waveNo": "WAVE-OK", "result": 1, "gridAssignments": [{"orderNo": "ORD-TEST-202608-0999", "gridNo": "A1"}]}),
            daemon=True,
        ).start()
        accepted = client.post("/api/waves", json=wave_body("WAVE-OK"))
        check(
            "wave accepted",
            accepted.status_code == 200
            and accepted.json()["status"] == "accepted"
            and accepted.json()["orders"][0]["gridNo"] == "A1"
            and accepted.json()["ack"]["result"] == 1,
            accepted.text,
        )
        sent = waves.sender.published[-1]
        check(
            "wave publish shape",
            sent["topic"] == "WMS/asm/wave/download"
            and sent["qos"] == 1
            and sent["payload"]["orders"][0]["items"][0]["sku"] == "140140"
            and "cookie_top" not in json.dumps(sent["payload"]),
        )
        check("warehouse remembered", web.db.get_settings()["wave_warehouse_id"] == "WH02")
        waves.sender.deliver(
            "ASM/wms/order/complete",
            json.dumps({"waveNo": "WAVE-OK", "orderNo": "ORD-TEST-202608-0999"}).encode(),
        )
        detail = client.get(f"/api/waves/{accepted.json()['id']}").json()
        check("wave complete", detail["orders"][0]["complete"] is True and len(detail["events"]) == 1 and detail["complete_count"] == 1)
        waves.sender.deliver("ASM/wms/order/complete", json.dumps({"waveNo": "OTHER", "orderNo": "NOPE"}).encode())
        untouched = client.get(f"/api/waves/{accepted.json()['id']}").json()
        check("wave ignores other", len(untouched["events"]) == 1)
        published_before_copy = len(waves.sender.published)
        copied = client.post(f"/api/waves/{accepted.json()['id']}/copy").json()
        check(
            "wave copy",
            copied["waveNo"] != "WAVE-OK"
            and re.match(r"^WAVE-\d{4}9\d{3}$", copied["waveNo"]) is not None
            and re.match(r"^ORD-\d{6}-9\d{3}$", copied["orders"][0]["orderNo"]) is not None
            and copied["orders"][0]["lines"][0]["sku_id"] == cookie_id
            and len(waves.sender.published) == published_before_copy,
        )
        threading.Thread(
            target=deliver_ack,
            args=("WAVE-NO", {"waveNo": "WAVE-NO", "result": 0, "message": "a wave already active"}),
            daemon=True,
        ).start()
        rejected = client.post("/api/waves", json=wave_body("WAVE-NO"))
        check("wave rejected", rejected.status_code == 200 and rejected.json()["status"] == "rejected" and rejected.json()["message"] == "a wave already active", rejected.text)
        silent = client.post("/api/waves", json=wave_body("WAVE-SILENT"))
        check("wave no reply", silent.status_code == 200 and silent.json()["status"] == "no_reply" and silent.json()["message"] == "No reply from ASM within 15 s", silent.text)
        history = client.get("/api/waves").json()["waves"]
        check("wave history", any(row["wave_no"] == "WAVE-OK" and row["complete_count"] == 1 for row in history))

        conn = web.db.get_conn()
        conn.execute("DELETE FROM mqtt_log WHERE topic IN ('WMS/asm/master/barcode', 'WMS/asm/wave/download')")
        conn.commit()
        none_yet = client.get("/api/skus/wms-match")
        check(
            "wms match no master",
            none_yet.status_code == 200
            and none_yet.json()["available"] is False
            and str(none_yet.json()["detail"]).startswith("No WMS barcode list in the MQTT log yet")
            and none_yet.json()["matched"] == [],
            none_yet.text,
        )
        none_apply = client.post("/api/skus/wms-match/apply").json()
        check("wms match no master apply", none_apply["available"] is False and none_apply["applied"] == 0)

        def add_sku(label: str, barcode: str, uom: str = "EA", asm: str = "", desc: str = ""):
            res = client.post("/api/skus", json={"sku": label, "name": label, "barcode": barcode, "uom": uom, "asm_sku": asm, "asm_description": desc})
            check(f"wms match seed {label}", res.status_code == 200, res.text)
            return res.json()["id"]

        add_sku("wm_cookie", " 7622202037634 ")
        add_sku("wm_kept_desc", "9551003200001", "EA", "", "typed by hand")
        add_sku("wm_same", "9551003200002", "CTN", "320002", "same item")
        add_sku("wm_local", "9551003999000")
        mqtt_log.record_payload(
            "WMS/asm/wave/download",
            1,
            False,
            json.dumps({"waveNo": "WAVE-26120001", "orders": [{"orderNo": "ORD-202612-0001", "items": [
                {"orderLineNo": 1, "sku": "140140", "skuDescription": "cadburry cookies 50g", "qty": 1, "uom": "EA"},
                {"orderLineNo": 2, "sku": "320001", "skuDescription": "wave description", "qty": 1, "uom": "EA"},
            ]}]}).encode(),
        )
        mqtt_log.record_payload(
            "WMS/asm/master/barcode",
            0,
            False,
            json.dumps({"id": 1, "syncType": "full", "barcodes": [{"sku": "OLD", "uom": "EA", "barcode": "7622202037634"}]}).encode(),
        )
        mqtt_log.record_payload(
            "WMS/asm/master/barcode",
            0,
            False,
            json.dumps(
                {
                    "id": 181227,
                    "syncType": "full",
                    "barcodes": [
                        {"sku": "140140", "uom": "EA", "barcode": "7622202037634", "qtyPerUom": 1},
                        {"sku": "320001", "uom": "PK", "barcode": "9551003200001", "qtyPerUom": 1},
                        {"sku": "320002", "uom": "CTN", "barcode": "9551003200002", "qtyPerUom": 1},
                        {"sku": "320003", "uom": "EA", "barcode": "9551003200003", "qtyPerUom": 1},
                    ],
                }
            ).encode(),
        )
        mqtt_log.record_payload("WMS/asm/master/barcode", 0, False, b"not json")
        mqtt_log.record_payload("WMS/asm/master/barcode", 0, False, json.dumps({"id": 2, "ack": True}).encode())

        def sku_snapshot():
            return [dict(row) for row in conn.execute("SELECT * FROM skus ORDER BY id")]

        def samples_snapshot():
            return conn.execute("SELECT COUNT(*) AS n FROM samples").fetchone()["n"]

        published_before = len(waves.sender.published)
        before_rows = sku_snapshot()
        before_samples = samples_snapshot()
        preview = client.get("/api/skus/wms-match").json()
        by_label = {row["sku"]: row for row in preview["matched"]}
        check(
            "wms match source",
            preview["available"] is True and preview["source"]["message_id"] == "181227" and preview["source"]["count"] == 4,
            str(preview.get("source")),
        )
        cookie = by_label.get("wm_cookie", {})
        check(
            "wms match preview",
            cookie.get("proposed", {}).get("asm_sku") == "140140"
            and cookie["current"]["asm_sku"] == ""
            and cookie["proposed"]["asm_description"] == "cadburry cookies 50g"
            and cookie["changed"] is True,
            str(cookie),
        )
        kept_desc = by_label.get("wm_kept_desc", {})
        check(
            "wms match keeps description",
            kept_desc.get("proposed", {}).get("asm_sku") == "320001"
            and kept_desc["proposed"]["uom"] == "PK"
            and kept_desc["proposed"]["asm_description"] == "typed by hand"
            and kept_desc["changes"]["asm_description"] is False,
            str(kept_desc),
        )
        same = by_label.get("wm_same", {})
        check("wms match unchanged flagged", same.get("changed") is False, str(same))
        check("wms match change count", preview["change_count"] == 2, str(preview["change_count"]))
        check("wms match not in app", [row["asm_sku"] for row in preview["not_in_app"]] == ["320003"], str(preview["not_in_app"]))
        check("wms match unmatched app", "wm_local" in [row["sku"] for row in preview["unmatched_app"]] and "wm_cookie" not in [row["sku"] for row in preview["unmatched_app"]])
        check("wms match preview writes nothing", sku_snapshot() == before_rows)

        applied = client.post("/api/skus/wms-match/apply").json()
        after = {row["sku"]: row for row in sku_snapshot()}
        before_by = {row["sku"]: row for row in before_rows}
        check("wms match applied", applied["applied"] == 2, str(applied.get("applied")))
        check(
            "wms match writes asm fields",
            after["wm_cookie"]["asm_sku"] == "140140"
            and after["wm_cookie"]["asm_description"] == "cadburry cookies 50g"
            and after["wm_kept_desc"]["asm_sku"] == "320001"
            and after["wm_kept_desc"]["uom"] == "PK"
            and after["wm_kept_desc"]["asm_description"] == "typed by hand",
        )
        check(
            "wms match keeps label name barcode",
            len(after) == len(before_by)
            and all(
                after[label]["name"] == row["name"] and after[label]["barcode"] == row["barcode"] and after[label]["sku"] == label
                for label, row in before_by.items()
            )
            and after["wm_local"] == before_by["wm_local"]
            and after["wm_same"] == before_by["wm_same"],
        )
        check("wms match keeps samples", samples_snapshot() == before_samples)
        check("wms match publishes nothing", len(waves.sender.published) == published_before)
        again = client.post("/api/skus/wms-match/apply").json()
        check("wms match idempotent", again["applied"] == 0 and again["change_count"] == 0)
        match_src = (ROOT / "web" / "backend" / "wms_match.py").read_text()
        check("wms match publishes nothing itself", "publish(" not in match_src and "import mqtt" not in match_src and "paho" not in match_src)

        verify_wms(client, web, waves)
        verify_sync_now(client, web, waves)
        verify_wms_status(client, web)


def verify_wms(client, web, waves) -> None:
    """Create in WMS against a fake WMS web server that runs only inside this test."""
    import http.server
    import secrets

    state = {"sessions": set(), "created": [], "logins": 0, "creates": 0, "unauth": "401", "mqtt_before": len(waves.sender.published),
             "tokens": {}, "anon": set(), "origin_ok": True, "antiforgery_ok": True, "stale_once": False, "always_empty": False, "refreshes": 0}
    good = {"user": "admin", "password": "s3cret-pw"}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            return None

        def _cookies(self) -> dict:
            jar = {}
            for part in (self.headers.get("Cookie") or "").split(";"):
                if "=" in part:
                    key, value = part.strip().split("=", 1)
                    jar[key] = value
            return jar

        def _send(self, status: int, body, cookies=(), headers=()) -> None:
            raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
            self.send_response(status)
            self.send_header("Content-Type", "application/json" if not isinstance(body, bytes) else "text/html")
            self.send_header("Content-Length", str(len(raw)))
            for cookie in cookies:
                self.send_header("Set-Cookie", cookie)
            for key, value in headers:
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            jar = self._cookies()
            if self.path.startswith("/Account/Login"):
                token = "anon-" + secrets.token_hex(8)
                state["anon"].add(token)
                self._send(200, b"<html>login</html>", cookies=[f"CSRF-TOKEN={token}; path=/; samesite=lax"])
            elif self.path == "/":
                # Like a signed-out browser, the root sends a visitor without a session to the login page.
                if jar.get(".AspNetAuth") not in state["sessions"]:
                    return self._send(302, b"", headers=[("Location", "/Account/Login?ReturnUrl=%2F")])
                self._send(302, b"", headers=[("Location", "/Material/MasterRecord")])
            elif self.path.startswith("/Material/MasterRecord"):
                sid = jar.get(".AspNetAuth")
                if sid not in state["sessions"]:
                    return self._send(302, b"", headers=[("Location", "/Account/Login?ReturnUrl=%2F")])
                # The signed-in page issues a request token bound to this user, plus the antiforgery cookie.
                # The antiforgery cookie is marked Secure and scoped to /Material, which a browser-style jar would not send to /Services over http.
                state["refreshes"] += 1
                token = "user-" + secrets.token_hex(8)
                state["tokens"][sid] = token
                self._send(200, b"<html>materials</html>", cookies=[
                    f"CSRF-TOKEN={token}; path=/; samesite=lax",
                    ".AspNetCore.Antiforgery.Test=anti; path=/Material; secure; httponly",
                ])
            else:
                self._send(404, {"Error": {"Code": "NotFound", "Message": "Not found"}})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            jar = self._cookies()
            csrf_ok = bool(jar.get("CSRF-TOKEN")) and self.headers.get("X-CSRF-TOKEN") == jar.get("CSRF-TOKEN") and self.headers.get("X-Requested-With") == "XMLHttpRequest"
            if self.path == "/Account/Login":
                state["logins"] += 1
                if not csrf_ok:
                    return self._send(400, {"Error": {"Code": "AntiForgery", "Message": "Invalid CSRF token"}})
                if body.get("Username") != good["user"] or body.get("Password") != good["password"]:
                    return self._send(400, {"Error": {"Code": "InvalidCredentials", "Message": "Invalid username or password"}})
                sid = secrets.token_hex(12)
                state["sessions"].add(sid)
                return self._send(200, {}, cookies=[f".AspNetAuth={sid}; path=/; samesite=lax; httponly"])
            if self.path == "/Services/Material/MasterRecord/Create":
                state["creates"] += 1
                if jar.get(".AspNetAuth") not in state["sessions"]:
                    if state["unauth"] == "redirect":
                        return self._send(302, b"", headers=[("Location", "/Account/Login?ReturnUrl=%2F")])
                    return self._send(401, {"Error": {"Code": "NotLoggedIn", "Message": "Not signed in"}})
                sid = jar.get(".AspNetAuth")
                if self.headers.get("Origin") != base or not (self.headers.get("Referer") or "").startswith(base):
                    state["origin_ok"] = False
                if jar.get(".AspNetCore.Antiforgery.Test") != "anti":
                    state["antiforgery_ok"] = False
                # Antiforgery failure: 400 with an empty body. A token issued before sign-in is rejected.
                if not csrf_ok or self.headers.get("Accept") != "application/json" or state["tokens"].get(sid) != jar.get("CSRF-TOKEN") \
                        or jar.get(".AspNetCore.Antiforgery.Test") != "anti" or state["always_empty"]:
                    return self._send(400, b"")
                if state["stale_once"]:
                    state["stale_once"] = False
                    state["tokens"][sid] = "user-rotated"
                    return self._send(400, b"")
                entity = body["Entity"]
                if entity["MaterialNumber"] == "DUPLICATE":
                    return self._send(400, {"Error": {"Code": "ValidationError", "Message": "Material number already exists"}})
                if entity["MaterialNumber"] == "PLAIN400":
                    return self._send(400, b"<html><body>Bad Request: the material could not be saved</body></html>")
                if entity["MaterialNumber"] == "PROBLEM400":
                    return self._send(400, {"title": "One or more validation errors occurred.", "status": 400, "errors": {"Entity.MaterialNumber": ["The field is not valid."]}})
                if entity["MaterialNumber"] == "EMPTY400":
                    return self._send(400, b"")
                state["created"].append(body)
                return self._send(200, {"EntityId": 17 + len(state["created"])})
            return self._send(404, {"Error": {"Code": "NotFound", "Message": "Not found"}})

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    conn = web.db.get_conn()
    conn.execute("DELETE FROM mqtt_log WHERE topic = 'WMS/asm/master/barcode'")
    conn.commit()
    try:
        saved = client.put("/api/settings", json={"wms_base_url": base, "wms_username": "admin", "wms_password": good["password"]})
        check(
            "wms settings saved without the password",
            saved.status_code == 200
            and saved.json()["wms_password_set"] is True
            and "wms_password" not in saved.json()
            and good["password"] not in saved.text
            and good["password"] not in client.get("/api/settings").text,
            saved.text,
        )
        check("wms settings keep password on blank", client.put("/api/settings", json={"wms_password": ""}).json()["wms_password_set"] is True)

        bad = client.post("/api/wms/test", json={"wms_password": "wrong"})
        check("wms test login refused", bad.status_code == 200 and bad.json()["ok"] is False and "Invalid username or password" in bad.json()["detail"] and "wrong" not in bad.text, bad.text)
        ok = client.post("/api/wms/test", json={})
        check("wms test login", ok.json()["ok"] is True and "admin" in ok.json()["detail"] and good["password"] not in ok.text, ok.text)

        made = client.post("/api/skus", json={"sku": "UTM-WMS-1", "name": "Kotak biscuit", "barcode": "9551000990011", "uom": "EA"})
        sku_id = made.json()["id"]

        blank = client.post(f"/api/skus/{sku_id}/create-in-wms/preview", json={})
        check("preview needs a WMS code", blank.json()["blocked"] == "A WMS SKU code is required", blank.text)
        preview = client.post(f"/api/skus/{sku_id}/create-in-wms/preview", json={"wms_sku": "140999", "description": "Kotak 100g"})
        entity = preview.json()["body"]["Entity"]
        check(
            "preview body",
            preview.json()["blocked"] is None
            and entity["MaterialNumber"] == "140999"
            and entity["MaterialDescription"] == "Kotak 100g"
            and entity["MaterialTypeId"] == "1"
            and entity["MaterialSku"][0]["Sku"] == "140999"
            and entity["MaterialSku"][0]["UomId"] == 1
            and entity["MaterialSku"][0]["UomCode"] == "EA"
            and entity["MaterialSku"][0]["MaterialBarcode"] == [{"Barcode": "9551000990011", "Description": ""}],
            preview.text,
        )
        check("preview warns when unchecked", preview.json()["master"]["checked"] is False and preview.json()["warnings"], preview.text)
        check("preview sends nothing", state["creates"] == 0 and state["logins"] == 2)
        odd = client.post(f"/api/skus/{sku_id}/create-in-wms/preview", json={"wms_sku": "1", "uom": "CTN"})
        check("unknown unit is blocked", odd.json()["blocked"] and "CTN" in odd.json()["blocked"], odd.text)

        # Duplicates in the logged WMS barcode list are refused before anything is sent.
        master = {"id": "m1", "barcodes": [{"sku": "140001", "barcode": "9551000990011", "uom": "EA"}, {"sku": "140777", "barcode": "9550000000777", "uom": "EA"}]}
        conn.execute(
            "INSERT INTO mqtt_log (received_at, topic, qos, retain, payload_size, payload_text, payload_base64, truncated) VALUES (?, 'WMS/asm/master/barcode', 0, 0, 10, ?, 0, 0)",
            (web.iso_now(), json.dumps(master)),
        )
        conn.commit()
        dup_barcode = client.post(f"/api/skus/{sku_id}/create-in-wms", json={"wms_sku": "140999"})
        check("duplicate barcode refused", dup_barcode.status_code == 409 and "already in the WMS barcode list" in dup_barcode.json()["detail"], dup_barcode.text)
        dup_sku = client.post(f"/api/skus/{sku_id}/create-in-wms", json={"wms_sku": "140777", "barcode": "9559999999999"})
        check("duplicate SKU refused", dup_sku.status_code == 409 and "140777" in dup_sku.json()["detail"], dup_sku.text)
        check("nothing sent for duplicates", state["creates"] == 0)
        checked = client.post(f"/api/skus/{sku_id}/create-in-wms/preview", json={"wms_sku": "140999", "barcode": "9558888888888"}).json()
        check("preview checked against the list", checked["master"]["checked"] is True and checked["master"]["count"] == 2 and checked["blocked"] is None, str(checked))

        # An error from the WMS is shown as its own message.
        refused = client.post(f"/api/skus/{sku_id}/create-in-wms", json={"wms_sku": "DUPLICATE", "barcode": "9558888888888"})
        check("wms error surfaced", refused.status_code == 502 and "Material number already exists" in refused.json()["detail"], refused.text)
        plain_id = client.post("/api/skus", json={"sku": "UTM-WMS-P", "name": "Plain", "barcode": "9551000990077"}).json()["id"]
        plain = client.post(f"/api/skus/{plain_id}/create-in-wms", json={"wms_sku": "PLAIN400"})
        check("plain 400 body surfaced", plain.status_code == 502 and "HTTP 400" in plain.json()["detail"] and "could not be saved" in plain.json()["detail"], plain.text)
        problem = client.post(f"/api/skus/{plain_id}/create-in-wms", json={"wms_sku": "PROBLEM400"})
        check("problem details surfaced", "Entity.MaterialNumber: The field is not valid." in problem.json()["detail"], problem.text)
        empty = client.post(f"/api/skus/{plain_id}/create-in-wms", json={"wms_sku": "EMPTY400"})
        check("empty 400 retried once then named as the security token", "security token (empty 400)" in empty.json()["detail"], empty.text)
        dup_hint = client.post(f"/api/skus/{plain_id}/create-in-wms", json={"wms_sku": "DUPLICATE"})
        check("duplicate hint", "Delete the old item in the WMS" in dup_hint.json()["detail"], dup_hint.text)
        check("failed create stores nothing", client.get("/api/skus").json()["skus"][0].get("wms_entity_id") is None or all(r.get("wms_entity_id") is None for r in client.get("/api/skus").json()["skus"] if r["id"] == sku_id))

        created = client.post(f"/api/skus/{sku_id}/create-in-wms", json={"wms_sku": "140999", "description": "Kotak 100g", "barcode": "9558888888888"})
        check("created in wms", created.status_code == 200 and created.json()["entity_id"] == 18 and created.json()["sku"]["wms_entity_id"] == 18, created.text)
        sent = state["created"][0]["Entity"]
        check("created body reached the wms", sent["MaterialNumber"] == "140999" and sent["MaterialSku"][0]["MaterialBarcode"][0]["Barcode"] == "9558888888888")
        check("create used the token issued after sign-in", state["refreshes"] >= 1 and state["origin_ok"] and state["antiforgery_ok"])
        state["stale_once"] = True
        stale_id = client.post("/api/skus", json={"sku": "UTM-WMS-S", "name": "Stale", "barcode": "9551000990088"}).json()["id"]
        stale = client.post(f"/api/skus/{stale_id}/create-in-wms", json={"wms_sku": "140994"})
        check("empty 400 retried after a token refresh", stale.status_code == 200 and stale.json()["entity_id"] > 0, stale.text)
        conn.execute("DELETE FROM mqtt_log WHERE topic = 'WMS/asm/master/barcode'")
        conn.commit()
        row = next(r for r in client.get("/api/skus").json()["skus"] if r["id"] == sku_id)
        check(
            "sku row updated",
            row["wms_entity_id"] == 18 and row["wms_created_at"] and row["asm_sku"] == "" and row["asm_description"] == "Kotak 100g" and row["uom"] == "EA" and row["in_asm_list"] is False,
            str(row),
        )
        again = client.post(f"/api/skus/{sku_id}/create-in-wms", json={"wms_sku": "140999"})
        check("no second create", again.status_code == 409 and "#18" in again.json()["detail"], again.text)

        # A later WMS barcode list that holds the barcode marks the row as in the ASM list.
        later = {"id": "m2", "barcodes": master["barcodes"] + [{"sku": "140999", "barcode": "9551000990011", "uom": "EA"}]}
        conn.execute(
            "INSERT INTO mqtt_log (received_at, topic, qos, retain, payload_size, payload_text, payload_base64, truncated) VALUES (?, 'WMS/asm/master/barcode', 0, 0, 10, ?, 0, 0)",
            (web.iso_now(), json.dumps(later)),
        )
        conn.commit()
        listing = client.get("/api/skus").json()
        row = next(r for r in listing["skus"] if r["id"] == sku_id)
        check("in asm list after a later sync", row["in_asm_list"] is True and listing["master_logged"] is True)

        # The session is reused, and signed in again once when the WMS ends it (401, then a redirect to the login page).
        conn.execute("DELETE FROM mqtt_log WHERE topic = 'WMS/asm/master/barcode'")
        conn.commit()
        second = client.post("/api/skus", json={"sku": "UTM-WMS-2", "name": "Two", "barcode": "9551000990022"}).json()["id"]
        third = client.post("/api/skus", json={"sku": "UTM-WMS-3", "name": "Three", "barcode": "9551000990033"}).json()["id"]
        logins = state["logins"]
        ok2 = client.post(f"/api/skus/{second}/create-in-wms", json={"wms_sku": "140998"})
        check("session reused", ok2.status_code == 200 and state["logins"] == logins, ok2.text)
        state["sessions"].clear()
        ok3 = client.post(f"/api/skus/{third}/create-in-wms", json={"wms_sku": "140997"})
        check("signs in again after a 401", ok3.status_code == 200 and state["logins"] == logins + 1, ok3.text)
        state["sessions"].clear()
        state["unauth"] = "redirect"
        fourth = client.post("/api/skus", json={"sku": "UTM-WMS-4", "name": "Four", "barcode": "9551000990044"}).json()["id"]
        ok4 = client.post(f"/api/skus/{fourth}/create-in-wms", json={"wms_sku": "140996"})
        check("signs in again after a redirect", ok4.status_code == 200 and state["logins"] == logins + 2, ok4.text)

        # Wrong saved credentials give a clear message, and the password never appears in it.
        client.put("/api/settings", json={"wms_password": "not-the-password"})
        fifth = client.post("/api/skus", json={"sku": "UTM-WMS-5", "name": "Five", "barcode": "9551000990055"}).json()["id"]
        denied = client.post(f"/api/skus/{fifth}/create-in-wms", json={"wms_sku": "140995"})
        check("bad credentials explained", denied.status_code == 401 and "Invalid username or password" in denied.json()["detail"] and "not-the-password" not in denied.text, denied.text)
        client.put("/api/settings", json={"clear_wms_password": True, "wms_username": ""})
        unset = client.post(f"/api/skus/{fifth}/create-in-wms", json={"wms_sku": "140995"})
        check("unset credentials explained", unset.status_code == 400 and "not set" in unset.json()["detail"], unset.text)
        check("wms never touches mqtt", len(waves.sender.published) == state["mqtt_before"])
        client_src = (ROOT / "web" / "backend" / "wms_client.py").read_text()
        check("wms client has no mqtt or logging of secrets", "paho" not in client_src and "print(" not in client_src)
    finally:
        server.shutdown()


def verify_sync_now(client, web, waves) -> None:
    """Sync now against a fake WMS and a tiny MQTT broker, both running only inside this test."""
    import http.server
    import socket
    import socketserver

    wms = {"children": True, "materials": [], "retrieve_calls": 0}

    def material(eid, sku, barcodes, uom="EA", qty=1, sku_id=None):
        row = {"Sku": sku, "Description": sku, "UomId": 1, "UomCode": uom, "QtyPerUom": qty, "MaterialBarcode": [{"Barcode": b, "Description": ""} for b in barcodes]}
        if sku_id is not None:
            row["Id"] = sku_id
        return {"EntityId": eid, "MaterialNumber": sku, "MaterialSku": [row]}

    class Wms(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_a) -> None:
            return None

        def _send(self, status, body, cookies=()):
            raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
            self.send_response(status)
            self.send_header("Content-Type", "application/json" if not isinstance(body, bytes) else "text/html")
            self.send_header("Content-Length", str(len(raw)))
            for c in cookies:
                self.send_header("Set-Cookie", c)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self._send(200, b"<html></html>", cookies=["CSRF-TOKEN=tok; path=/"])

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/Account/Login":
                return self._send(200, {}, cookies=[".AspNetAuth=s; path=/"])
            if self.path == "/Services/Material/MasterRecord/List":
                rows = []
                for m in wms["materials"]:
                    rows.append(m if wms["children"] else {"EntityId": m["EntityId"], "MaterialNumber": m["MaterialNumber"]})
                return self._send(200, {"Entities": rows, "TotalCount": len(rows)})
            if self.path == "/Services/Material/MasterRecord/Retrieve":
                wms["retrieve_calls"] += 1
                for m in wms["materials"]:
                    if m["EntityId"] == body.get("EntityId"):
                        return self._send(200, {"Entity": m})
                return self._send(404, {"Error": {"Code": "NotFound", "Message": "Not found"}})
            return self._send(404, {"Error": {"Code": "NotFound", "Message": "Not found"}})

    broker = {"published": [], "acks": "accept", "clients": []}

    def read_packet(sock):
        head = sock.recv(1)
        if not head:
            return None
        mult, length = 1, 0
        while True:
            b = sock.recv(1)
            if not b:
                return None
            length += (b[0] & 127) * mult
            if not b[0] & 128:
                break
            mult *= 128
        data = b""
        while len(data) < length:
            chunk = sock.recv(length - len(data))
            if not chunk:
                return None
            data += chunk
        return head[0], data

    def enc_len(n):
        out = b""
        while True:
            d = n % 128
            n //= 128
            out += bytes([d | (128 if n else 0)])
            if not n:
                return out

    def publish_packet(topic, payload):
        t = topic.encode()
        body = len(t).to_bytes(2, "big") + t + payload
        return bytes([0x30]) + enc_len(len(body)) + body

    class Broker(socketserver.BaseRequestHandler):
        def handle(self):
            sock = self.request
            subs = []
            while True:
                try:
                    pkt = read_packet(sock)
                except OSError:
                    return
                if pkt is None:
                    return
                kind, data = pkt
                ptype = kind >> 4
                if ptype == 1:
                    n = int.from_bytes(data[0:2], "big")
                    flags = data[2 + n + 1]
                    i = 2 + n + 1 + 1 + 2
                    cid_len = int.from_bytes(data[i:i + 2], "big")
                    broker["clients"].append(data[i + 2:i + 2 + cid_len].decode())
                    sock.sendall(bytes([0x20, 0x02, 0x00, 0x00]))
                elif ptype == 8:
                    pid = data[:2]
                    i = 2
                    while i < len(data):
                        tl = int.from_bytes(data[i:i + 2], "big")
                        subs.append(data[i + 2:i + 2 + tl].decode())
                        i += 2 + tl + 1
                    sock.sendall(bytes([0x90, 0x03]) + pid + bytes([1]))
                elif ptype == 3:
                    qos = (kind >> 1) & 3
                    tl = int.from_bytes(data[:2], "big")
                    topic = data[2:2 + tl].decode()
                    i = 2 + tl
                    pid = None
                    if qos:
                        pid = data[i:i + 2]
                        i += 2
                    payload = data[i:]
                    broker["published"].append({"topic": topic, "qos": qos, "retain": bool(kind & 1), "payload": json.loads(payload)})
                    if pid:
                        sock.sendall(bytes([0x40, 0x02]) + pid)
                    if topic == "WMS/asm/master/barcode" and broker["acks"] != "none" and "WMS/asm/master/barcode/ack" in subs:
                        pid_in = json.loads(payload).get("id")
                        ack = {"id": pid_in, "result": 1 if broker["acks"] == "accept" else 0, "message": "" if broker["acks"] == "accept" else "bad list"}
                        sock.sendall(publish_packet("WMS/asm/master/barcode/ack", json.dumps(ack).encode()))
                elif ptype == 12:
                    sock.sendall(bytes([0xD0, 0x00]))
                elif ptype == 14:
                    return

    class ThreadedBroker(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    wms_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Wms)
    threading.Thread(target=wms_server.serve_forever, daemon=True).start()
    mqtt_server = ThreadedBroker(("127.0.0.1", 0), Broker)
    threading.Thread(target=mqtt_server.serve_forever, daemon=True).start()
    old_timeout = web.wms_sync.ACK_TIMEOUT
    web.wms_sync.ACK_TIMEOUT = 1.0
    conn = web.db.get_conn()
    conn.execute("DELETE FROM mqtt_log WHERE topic = 'WMS/asm/master/barcode'")
    conn.commit()
    wave_published = len(waves.sender.published)
    try:
        client.put("/api/settings", json={
            "wms_base_url": f"http://127.0.0.1:{wms_server.server_address[1]}",
            "wms_username": "admin",
            "wms_password": "pw",
            "mqtt_host": "127.0.0.1",
            "mqtt_port": mqtt_server.server_address[1],
        })
        latest = {"id": 181227, "syncType": "full", "barcodes": [
            {"sku": "140140", "uom": "EA", "barcode": "7622202037634", "qtyPerUom": 1},
            {"sku": "320001", "uom": "PK", "barcode": "9551003200001", "qtyPerUom": 1},
            {"sku": "400004", "uom": "EA", "barcode": "9551004000004", "qtyPerUom": 1},
        ]}
        conn.execute(
            "INSERT INTO mqtt_log (received_at, topic, qos, retain, payload_size, payload_text, payload_base64, truncated) VALUES (?, 'WMS/asm/master/barcode', 0, 0, 10, ?, 0, 0)",
            (web.iso_now(), json.dumps(latest)),
        )
        conn.commit()
        # Material ids follow the observed rule code = id x 10010 for the known codes.
        latest["barcodes"][1]["sku"] = "320320"
        conn.execute("DELETE FROM mqtt_log WHERE topic = 'WMS/asm/master/barcode'")
        conn.execute(
            "INSERT INTO mqtt_log (received_at, topic, qos, retain, payload_size, payload_text, payload_base64, truncated) VALUES (?, 'WMS/asm/master/barcode', 0, 0, 10, ?, 0, 0)",
            (web.iso_now(), json.dumps(latest)),
        )
        conn.commit()
        wms["materials"] = [
            material(14, "Cookie", ["7622202037634"]),
            material(32, "Something", ["9551003200001"], uom="EA"),
            material(50, "New item", ["9551005000005", "9551005000006"]),
        ]

        # List includes the child rows.
        preview = client.post("/api/wms/sync-now/preview")
        p = preview.json()
        check(
            "sync preview reads each material with Retrieve",
            preview.status_code == 200 and p["source"] == "Retrieve" and wms["retrieve_calls"] == 3
            and p["payload"]["syncType"] == "full" and p["payload"]["id"] == 181228 and p["id_source"] == "latest WMS master id + 1"
            and p["payload"]["barcodes"][0] == {"sku": "140140", "uom": "EA", "barcode": "7622202037634", "qtyPerUom": 1}
            and len(p["payload"]["barcodes"]) == 4,
            preview.text,
        )
        check(
            "sync preview diff",
            p["counts"]["added"] == 2 and p["counts"]["removed"] == 1 and p["counts"]["changed"] == 1 and p["counts"]["unchanged"] == 1
            and p["removed"][0]["barcode"] == "9551004000004" and p["needs_removal_confirm"] is True
            and p["warning"] == "This replaces the ASM's barcode list with what the WMS has now.",
            preview.text,
        )
        check("sync preview publishes nothing", broker["published"] == [])
        check(
            "new barcodes get codes worked out from the material id",
            [b["sku"] for b in p["payload"]["barcodes"]] == ["140140", "320320", "500500", "500500"]
            and p["added"][0]["code_note"] == "new code (worked out from WMS material id 50)"
            and p["code_rule"]["rule"] == "material" and "checked against 2 known codes" in p["code_rule"]["text"],
            str(p["payload"]["barcodes"]) + str(p["code_rule"]),
        )

        # List without children falls back to Retrieve per material.
        wms["children"] = False
        fallback = client.post("/api/wms/sync-now/preview").json()
        check(
            "sync preview Retrieve fallback",
            fallback["source"] == "Retrieve" and wms["retrieve_calls"] == 6 and fallback["payload"]["barcodes"] == p["payload"]["barcodes"],
            str(fallback),
        )

        refused = client.post("/api/wms/sync-now", json={})
        check("sync removals need confirmation", refused.status_code == 409 and "removed" in refused.json()["detail"] and broker["published"] == [], refused.text)

        sent = client.post("/api/wms/sync-now", json={"confirm_removals": True})
        pubs = [x for x in broker["published"] if x["topic"] == "WMS/asm/master/barcode"]
        check("sync sent and accepted", sent.status_code == 200 and sent.json()["result"] == "accepted", sent.text)
        check(
            "sync publish matches the WMS payload shape, QoS 1, not retained",
            len(pubs) == 1 and pubs[0]["qos"] == 1 and pubs[0]["retain"] is False
            and pubs[0]["payload"]["syncType"] == "full" and pubs[0]["payload"]["id"] == 181228
            and pubs[0]["payload"]["barcodes"] == p["payload"]["barcodes"],
            str(pubs),
        )
        check("sync client id is unique and its own", broker["clients"] and broker["clients"][-1].startswith("utm-console-sync-"), str(broker["clients"]))
        hist = client.get("/api/wms/sync-now/history").json()["history"]
        check("sync saved", hist and hist[0]["result"] == "accepted" and hist[0]["barcode_count"] == 4 and hist[0]["removed"] == 1, str(hist))

        broker["acks"] = "reject"
        rejected = client.post("/api/wms/sync-now", json={"confirm_removals": True}).json()
        check("sync rejected by the ASM", rejected["result"] == "rejected" and "bad list" in rejected["message"], str(rejected))
        broker["acks"] = "none"
        silent = client.post("/api/wms/sync-now", json={"confirm_removals": True}).json()
        check("sync no ack", silent["result"] == "no_reply", str(silent))
        broker["acks"] = "accept"

        # No removals: no extra confirmation needed.
        wms["children"] = True
        latest2 = {"id": 181230, "syncType": "full", "barcodes": [{"sku": "140140", "uom": "EA", "barcode": "7622202037634", "qtyPerUom": 1}]}
        conn.execute(
            "INSERT INTO mqtt_log (received_at, topic, qos, retain, payload_size, payload_text, payload_base64, truncated) VALUES (?, 'WMS/asm/master/barcode', 0, 0, 10, ?, 0, 0)",
            (web.iso_now(), json.dumps(latest2)),
        )
        conn.commit()
        ok = client.post("/api/wms/sync-now", json={})
        check("sync without removals needs no tick", ok.status_code == 200 and ok.json()["result"] == "accepted" and ok.json()["payload"]["id"] == 181231, ok.text)

        # Zero barcodes: refuse and publish nothing.
        before = len(broker["published"])
        wms["materials"] = [material(9, "600006", [])]
        zero = client.post("/api/wms/sync-now", json={"confirm_removals": True})
        check("sync refuses zero barcodes", zero.status_code == 409 and "no barcodes" in zero.json()["detail"] and len(broker["published"]) == before, zero.text)
        wms["materials"] = []
        empty = client.post("/api/wms/sync-now/preview")
        check("sync refuses an empty WMS list", empty.status_code == 502 and len(broker["published"]) == before, empty.text)

        # No logged master: epoch id.
        conn.execute("DELETE FROM mqtt_log WHERE topic = 'WMS/asm/master/barcode'")
        conn.commit()
        wms["materials"] = [material(1, "140140", ["7622202037634"])]
        epoch = client.post("/api/wms/sync-now/preview").json()
        check("sync id falls back to epoch", epoch["id_source"] == "epoch milliseconds" and epoch["payload"]["id"] > 1_600_000_000_000 and epoch["latest"] is None, str(epoch))

        # Name-style Sku values with numeric master codes, as on the real WMS.
        def log_master(payload):
            conn.execute("DELETE FROM mqtt_log WHERE topic = 'WMS/asm/master/barcode'")
            conn.execute(
                "INSERT INTO mqtt_log (received_at, topic, qos, retain, payload_size, payload_text, payload_base64, truncated) VALUES (?, 'WMS/asm/master/barcode', 0, 0, 10, ?, 0, 0)",
                (web.iso_now(), json.dumps(payload)),
            )
            conn.commit()

        real_master = {"id": 181240, "syncType": "full", "barcodes": [
            {"sku": "130130", "uom": "EA", "barcode": "4987072048511", "qtyPerUom": 1},
            {"sku": "60060", "uom": "EA", "barcode": "4901301032416", "qtyPerUom": 1},
            {"sku": "140140", "uom": "EA", "barcode": "7622202037634", "qtyPerUom": 1},
            {"sku": "200200", "uom": "EA", "barcode": "000", "qtyPerUom": 1},
        ]}
        log_master(real_master)
        wms["children"] = True
        wms["materials"] = [
            material(13, "Ammeltz Yoko Yoko Massage Cream (60 g)", ["4987072048511"]),
            material(6, "Biore Pore Pack Cleansing Strips (10 strips)", ["4901301032416"]),
            material(14, "Cookie", ["7622202037634"]),
            material(20, "000", ["000"]),
        ]
        same = client.post("/api/wms/sync-now/preview").json()
        check(
            "name-style Sku values give 0 changed",
            same["counts"] == {"wms": 4, "latest": 4, "added": 0, "removed": 0, "changed": 0, "unchanged": 4}
            and [b["sku"] for b in same["payload"]["barcodes"]] == ["130130", "60060", "140140", "200200"]
            and same["blocked"] is None,
            str(same["counts"]) + str(same["payload"]["barcodes"]),
        )

        # A new item gets its code from the confirmed material id rule.
        wms["materials"].append(material(21, "Brand new product", ["9551002100021"]))
        fresh = client.post("/api/wms/sync-now/preview").json()
        check(
            "new item derived from the id rule",
            fresh["counts"]["added"] == 1 and fresh["counts"]["changed"] == 0
            and fresh["added"][0]["sku"] == "210210"
            and fresh["added"][0]["code_note"] == "new code (worked out from WMS material id 21)"
            and fresh["code_rule"]["rule"] == "material" and fresh["code_rule"]["known"] == 4 and fresh["blocked"] is None,
            str(fresh["added"]) + str(fresh["code_rule"]),
        )
        sent_new = client.post("/api/wms/sync-now", json={})
        check("derived code is sent", sent_new.status_code == 200 and sent_new.json()["payload"]["barcodes"][-1]["sku"] == "210210", sent_new.text)

        # MaterialSku id rule, when the material id does not fit but the MaterialSku id does.
        wms["materials"] = [
            material(101, "Ammeltz Yoko Yoko Massage Cream (60 g)", ["4987072048511"], sku_id=13),
            material(102, "Biore", ["4901301032416"], sku_id=6),
            material(103, "New", ["9551002100022"], sku_id=7),
        ]
        by_sku = client.post("/api/wms/sync-now/preview").json()
        check(
            "MaterialSku id rule used when it is the one that fits",
            by_sku["code_rule"]["rule"] == "sku" and by_sku["added"][0]["sku"] == "70070"
            and by_sku["added"][0]["code_note"] == "new code (worked out from WMS MaterialSku id 7)",
            str(by_sku["code_rule"]) + str(by_sku["added"]),
        )

        # An inconsistent rule: a new item cannot be given a code, so Send is blocked.
        wms["materials"] = [
            material(13, "Ammeltz", ["4987072048511"]),
            material(99, "Biore", ["4901301032416"]),
            material(21, "Brand new product", ["9551002100021"]),
        ]
        before_block = len(broker["published"])
        bad = client.post("/api/wms/sync-now/preview").json()
        blocked = client.post("/api/wms/sync-now", json={"confirm_removals": True, "confirm_code_changes": True})
        check(
            "inconsistent rule blocks Send",
            bad["blocked"] and "unknown" in bad["blocked"] and bad["added"][0]["sku"] == ""
            and blocked.status_code == 409 and len(broker["published"]) == before_block,
            str(bad["blocked"]) + blocked.text,
        )
        check("no name is ever used as a sku", all(b["sku"] == "" or b["sku"].isdigit() for b in bad["payload"]["barcodes"]))

        # No master logged: new codes are unknown.
        conn.execute("DELETE FROM mqtt_log WHERE topic = 'WMS/asm/master/barcode'")
        conn.commit()
        nomaster = client.post("/api/wms/sync-now/preview").json()
        check("no master means codes are unknown and Send is blocked", nomaster["blocked"] and "unknown" in nomaster["blocked"], str(nomaster["blocked"]))
        check("sync now leaves waves alone", len(waves.sender.published) == wave_published)
        src = (ROOT / "web" / "backend" / "wms_sync.py").read_text()
        check("sync publishes only the master topic", src.count("client.publish(") == 1 and "MASTER_TOPIC, body" in src)
    finally:
        web.wms_sync.ACK_TIMEOUT = old_timeout
        wms_server.shutdown()
        mqtt_server.shutdown()


def verify_wms_status(client, web) -> None:
    """SKU database WMS column: live check against a fake WMS that runs only inside this test."""
    import http.server

    wms = {"down": False, "lists": 0, "deletes": [], "delete_fail": False, "already": False, "retrieves": 0, "stale_list": False, "updates": [], "update_fail": False}
    materials = [
        {"EntityId": 13, "MaterialSku": [{"Sku": "Ammeltz", "UomCode": "EA", "QtyPerUom": 1, "MaterialBarcode": [{"Barcode": "4987072048511"}]}]},
        {"EntityId": 20, "MaterialDescription": "000", "MaterialSku": [{"Sku": "000", "Description": "000", "UomCode": "EA", "QtyPerUom": 1, "MaterialBarcode": [{"Barcode": "000"}]}]},
        {"EntityId": 2, "MaterialDescription": "Nextar Brownie", "MaterialSku": [{"Sku": "Nextar", "Description": "Nextar Brownie", "UomCode": "EA", "QtyPerUom": 1, "MaterialBarcode": [{"Barcode": "8993175540797"}]}]},
    ]

    class Wms(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_a) -> None:
            return None

        def _send(self, status, body, cookies=()):
            raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
            self.send_response(status)
            self.send_header("Content-Type", "application/json" if not isinstance(body, bytes) else "text/html")
            self.send_header("Content-Length", str(len(raw)))
            for c in cookies:
                self.send_header("Set-Cookie", c)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self._send(200, b"<html></html>", cookies=["CSRF-TOKEN=tok; path=/"])

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n)
            if self.path == "/Services/Material/MasterRecord/Delete":
                # Confirmed WMS delete call: {"EntityId": id} answers 200 {"WasAlreadyDeleted": false}.
                body = json.loads(raw or b"{}")
                wms["deletes"].append(body)
                if wms["delete_fail"]:
                    return self._send(500, {"Error": {"Code": "Server", "Message": "Item is used by a wave"}})
                if wms["already"]:
                    return self._send(200, {"WasAlreadyDeleted": True})
                materials[:] = [m for m in materials if m["EntityId"] != body.get("EntityId")]
                return self._send(200, {"WasAlreadyDeleted": False})
            if wms["down"]:
                return self._send(500, {"Error": {"Code": "Server", "Message": "WMS is down"}})
            if self.path == "/Account/Login":
                return self._send(200, {}, cookies=[".AspNetAuth=s; path=/"])
            if self.path == "/Services/Material/MasterRecord/List":
                wms["lists"] += 1
                if wms["stale_list"]:
                    # List child rows lag behind: they still show the old description "000".
                    stale = json.loads(json.dumps(materials))
                    for m in stale:
                        if m["EntityId"] == 20:
                            m["MaterialDescription"] = "000"
                            m["MaterialSku"][0]["Description"] = "000"
                    return self._send(200, {"Entities": stale})
                return self._send(200, {"Entities": materials})
            if self.path == "/Services/Material/MasterRecord/Update":
                # ASSUMED Serenity Update: {"EntityId": id, "Entity": {...}}.
                body = json.loads(raw or b"{}")
                wms["updates"].append(body)
                if wms["update_fail"]:
                    return self._send(500, {"Error": {"Code": "Server", "Message": "Update refused by the WMS"}})
                for i, m in enumerate(materials):
                    if m["EntityId"] == body.get("EntityId"):
                        materials[i] = dict(body.get("Entity") or {}, EntityId=m["EntityId"])
                return self._send(200, {"EntityId": body.get("EntityId")})
            if self.path == "/Services/Material/MasterRecord/Retrieve":
                wms["retrieves"] += 1
                entity_id = json.loads(raw or b"{}").get("EntityId")
                for m in materials:
                    if m["EntityId"] == entity_id:
                        return self._send(200, {"Entity": m})
                return self._send(404, {"Error": {"Code": "NotFound", "Message": "Not found"}})
            return self._send(404, {"Error": {"Code": "NotFound", "Message": "Not found"}})

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Wms)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    conn = web.db.get_conn()
    try:
        client.put("/api/settings", json={"wms_base_url": f"http://127.0.0.1:{server.server_address[1]}", "wms_username": "admin", "wms_password": "pw"})
        ids = {}
        for sku, barcode in (("ws_ammeltz", "4987072048511"), ("ws_missing", "9559999999991"), ("ws_nobarcode", ""), ("ws_shared_a", "8993175540797"), ("ws_shared_b", "8993175540797")):
            ids[sku] = client.post("/api/skus", json={"sku": sku, "name": sku, "barcode": barcode or "tmp", "uom": "EA"}).json()["id"]
        conn.execute("UPDATE skus SET barcode = '' WHERE id = ?", (ids["ws_nobarcode"],))
        conn.execute("DELETE FROM mqtt_log WHERE topic = 'WMS/asm/master/barcode'")
        conn.execute(
            "INSERT INTO mqtt_log (received_at, topic, qos, retain, payload_size, payload_text, payload_base64, truncated) VALUES (?, 'WMS/asm/master/barcode', 0, 0, 10, ?, 0, 0)",
            (web.iso_now(), json.dumps({"id": 5, "syncType": "full", "barcodes": [{"sku": "130130", "uom": "EA", "barcode": "4987072048511", "qtyPerUom": 1}]})),
        )
        conn.commit()
        web._wms_status_cache.update({"at": 0.0, "key": None, "result": None})

        status = client.get("/api/skus/wms-status?refresh=true").json()
        rows = {r["id"]: r for r in status["rows"]}
        found = rows[ids["ws_ammeltz"]]
        check(
            "wms status finds an item not created by the app",
            status["checked"] is True and found["state"] == "in_wms" and found["wms_entity_id"] == 13 and found["in_asm_list"] is True and found["asm_code"] == "130130",
            str(found),
        )
        check("wms status marks a missing item", rows[ids["ws_missing"]]["state"] == "missing" and rows[ids["ws_missing"]]["in_wms"] is False)
        check("wms status no barcode", rows[ids["ws_nobarcode"]]["state"] == "no_barcode")
        check(
            "wms status shared barcode shows the same item",
            rows[ids["ws_shared_a"]]["wms_entity_id"] == 2 and rows[ids["ws_shared_b"]]["wms_entity_id"] == 2,
        )
        stored = conn.execute("SELECT wms_entity_id FROM skus WHERE id = ?", (ids["ws_ammeltz"],)).fetchone()[0]
        check("wms status stores the found entity id", stored == 13, str(stored))
        lists = wms["lists"]
        client.get("/api/skus/wms-status")
        check("wms status is cached", wms["lists"] == lists, f"{lists} -> {wms['lists']}")
        client.get("/api/skus/wms-status?refresh=true")
        check("wms status refresh reads again", wms["lists"] == lists + 1)

        # ASM code suggestion for the Add/Edit dialog.
        conn.execute("DELETE FROM mqtt_log WHERE topic = 'WMS/asm/master/barcode'")
        conn.execute(
            "INSERT INTO mqtt_log (received_at, topic, qos, retain, payload_size, payload_text, payload_base64, truncated) VALUES (?, 'WMS/asm/master/barcode', 0, 0, 10, ?, 0, 0)",
            (web.iso_now(), json.dumps({"id": 6, "syncType": "full", "barcodes": [{"sku": "130130", "uom": "EA", "barcode": "4987072048511", "qtyPerUom": 1}]})),
        )
        conn.commit()
        materials.append({"EntityId": 21, "MaterialSku": [{"Sku": "New one", "UomCode": "EA", "QtyPerUom": 1, "MaterialBarcode": [{"Barcode": "9551002100021"}]}]})
        web.main_cache = None
        web._wms_status_cache.update({"at": 0.0, "key": None, "result": None})
        master = client.get("/api/skus/asm-code", params={"barcode": "4987072048511"}).json()
        check("asm code from the latest master", master["asm_sku"] == "130130" and master["source"] == "master", str(master))
        derived = client.get("/api/skus/asm-code", params={"barcode": "9551002100021"}).json()
        check("asm code worked out from the WMS id", derived["asm_sku"] == "210210" and derived["source"] == "wms" and "21" in derived["hint"], str(derived))
        absent = client.get("/api/skus/asm-code", params={"barcode": "9551000000009"}).json()
        check("asm code not in WMS", absent["asm_sku"] == "" and absent["hint"] == "Filled in after Create in WMS", str(absent))

        # Manual ASM SKU on Add product is stored and listed.
        made = client.post("/api/skus", json={"sku": "manual_asm", "name": "Manual", "barcode": "9551000000123", "uom": "EA", "asm_sku": "200200"})
        listed = next(r for r in client.get("/api/skus").json()["skus"] if r["sku"] == "manual_asm")
        check("manual asm sku kept on add", made.status_code == 200 and made.json()["asm_sku"] == "200200" and listed["asm_sku"] == "200200", str(listed))

        # Three-way check: app DB, WMS, ASM (latest master).
        conn.execute("UPDATE skus SET asm_sku = '130130' WHERE id = ?", (ids["ws_ammeltz"],))
        conn.execute(
            "INSERT INTO mqtt_log (received_at, topic, qos, retain, payload_size, payload_text, payload_base64, truncated) VALUES (?, 'WMS/asm/master/barcode', 0, 0, 10, ?, 0, 0)",
            (web.iso_now(), json.dumps({"id": 7, "syncType": "full", "barcodes": [
                {"sku": "130130", "uom": "EA", "barcode": "4987072048511", "qtyPerUom": 1},
                {"sku": "990990", "uom": "EA", "barcode": "9551000000777", "qtyPerUom": 1},
            ]})),
        )
        conn.commit()
        three = client.get("/api/skus/wms-status?refresh=true").json()
        trows = {r["id"]: r for r in three["rows"]}
        ok_row = trows[ids["ws_ammeltz"]]
        check("three-way in sync", ok_row["group"] == "in_sync" and ok_row["notes"] == [], str(ok_row))
        shared = trows[ids["ws_shared_a"]]
        check(
            "three-way in WMS but not in ASM suggests Push to ASM",
            shared["group"] == "differences" and any("not yet in the ASM list" in n for n in shared["notes"]) and "push" in shared["fixes"],
            str(shared),
        )
        check("three-way shared barcode lists the other row", shared["shared_with"] == ["ws_shared_b"], str(shared["shared_with"]))
        only_app = trows[ids["ws_missing"]]
        check("three-way only in app suggests Create in WMS", only_app["group"] == "only_in_app" and only_app["fixes"] == ["create"], str(only_app))
        check(
            "three-way only in WMS and only in ASM lists",
            any(i["barcode"] == "000" and i["wms_entity_id"] == 20 for i in three["only_in_wms"])
            and not any(i["barcode"] == "8993175540797" for i in three["only_in_asm"])
            and [i["barcode"] for i in three["only_in_asm"]] == ["9551000000777"],
            str((three["only_in_wms"], three["only_in_asm"])),
        )
        summ = three["summary"]
        check("three-way summary counts", summ["in_sync"] >= 1 and summ["differences"] >= 2 and summ["only_in_app"] >= 1 and summ["only_in_wms_or_asm"] == len(three["only_in_wms"]) + 1, str(summ))
        conn.execute("UPDATE skus SET asm_sku = '000' WHERE id = ?", (ids["ws_ammeltz"],))
        conn.commit()
        diff = {r["id"]: r for r in client.get("/api/skus/wms-status").json()["rows"]}[ids["ws_ammeltz"]]
        check(
            "three-way ASM code mismatch suggests Pull from WMS",
            diff["group"] == "differences" and "ASM code differs: app 000, " in " ".join(diff["notes"]) and "pull" in diff["fixes"],
            str(diff),
        )
        conn.execute("UPDATE skus SET asm_sku = '130130', asm_description = 'Wrong name' WHERE id = ?", (ids["ws_ammeltz"],))
        conn.commit()
        desc = {r["id"]: r for r in client.get("/api/skus/wms-status").json()["rows"]}[ids["ws_ammeltz"]]
        conn.execute("UPDATE skus SET asm_description = '' WHERE id = ?", (ids["ws_ammeltz"],))
        conn.execute("UPDATE skus SET asm_description = 'Nextar_Brownie' WHERE id = ?", (ids["ws_shared_a"],))
        conn.execute("UPDATE skus SET asm_description = 'sd_card' WHERE id = ?", (ids["ws_shared_b"],))
        conn.commit()
        drows = {r["id"]: r for r in client.get("/api/skus/wms-status").json()["rows"]}
        sa, sb = drows[ids["ws_shared_a"]], drows[ids["ws_shared_b"]]
        check(
            "shared-barcode rows each compare their own description",
            any(n == "Description differs: app description Nextar_Brownie, WMS SKU description Nextar Brownie" for n in sa["notes"])
            and any(n == "Description differs: app description sd_card, WMS SKU description Nextar Brownie" for n in sb["notes"]),
            str((sa["notes"], sb["notes"])),
        )
        check(
            "shared-barcode rows note the other row",
            "Shares barcode with ws_shared_b" in sa["notes"] and "Shares barcode with ws_shared_a" in sb["notes"],
            str((sa["notes"], sb["notes"])),
        )
        conn.execute("UPDATE skus SET asm_description = '' WHERE id IN (?, ?)", (ids["ws_shared_a"], ids["ws_shared_b"]))
        conn.commit()

        # Rename in the WMS ("000" -> "test"). List child rows are stale; Retrieve has the new description.
        test_id = client.post("/api/skus", json={"sku": "ws_test", "name": "test", "barcode": "000", "uom": "EA", "asm_description": "test"}).json()["id"]
        for m in materials:
            if m["EntityId"] == 20:
                m["MaterialDescription"] = "test"
                m["MaterialSku"][0]["Description"] = "test"
        wms["stale_list"] = True
        client.get("/api/skus/wms-status")  # cached read is fine; Refresh must re-read
        refreshed = client.get("/api/skus/wms-status?refresh=true").json()
        trow = {r["id"]: r for r in refreshed["rows"]}[test_id]
        check(
            "rename in the WMS is seen after Refresh (Retrieve preferred over stale List)",
            not any(n.startswith("Description differs") for n in trow["notes"]) and wms["retrieves"] > 0 and bool(refreshed.get("checked_at")),
            str((trow, wms["retrieves"], refreshed.get("checked_at"))),
        )
        wms["stale_list"] = False
        pull = client.get("/api/skus/wms-match").json()
        prow = next((r for r in pull["matched"] if r["id"] == ids["ws_shared_b"]), {})
        check(
            "pull from WMS previews the live WMS description",
            pull.get("live_wms") is True and prow.get("proposed", {}).get("asm_description") == "Nextar Brownie" and prow.get("description_field") == "WMS SKU description",
            str(prow),
        )
        client.post("/api/skus/wms-match/apply")
        stored = conn.execute("SELECT asm_description FROM skus WHERE id = ?", (ids["ws_shared_b"],)).fetchone()[0]
        stored_test = conn.execute("SELECT asm_description FROM skus WHERE id = ?", (test_id,)).fetchone()[0]
        check("pull from WMS applies the live WMS description", stored == "Nextar Brownie" and stored_test == "test", f"{stored!r} {stored_test!r}")
        conn.execute("UPDATE skus SET asm_description = '' WHERE id = ?", (ids["ws_shared_b"],))
        conn.commit()
        conn.execute("UPDATE skus SET asm_description = '' WHERE id = ?", (ids["ws_ammeltz"],))
        conn.commit()

        # Delete in app and WMS (confirmed endpoint), success, already deleted, failure, wrong id.
        client.get("/api/skus/wms-status?refresh=true")
        fail_id = client.post("/api/skus", json={"sku": "del_fail", "name": "del", "barcode": "000", "uom": "EA"}).json()["id"]
        client.get("/api/skus/wms-status?refresh=true")
        wms["delete_fail"] = True
        bad = client.post(f"/api/skus/{fail_id}/delete-wms", json={"entity_id": 20})
        kept = conn.execute("SELECT COUNT(*) FROM skus WHERE id = ?", (fail_id,)).fetchone()[0]
        check("delete in WMS failure keeps the app row", bad.status_code >= 400 and "Item is used by a wave" in bad.text and kept == 1, bad.text)
        wms["delete_fail"] = False
        wrong = client.post(f"/api/skus/{fail_id}/delete-wms", json={"entity_id": 99})
        check("delete in WMS refuses an unlinked id", wrong.status_code == 409 and wms["deletes"][-1] == {"EntityId": 20}, wrong.text)
        good = client.post(f"/api/skus/{fail_id}/delete-wms", json={"entity_id": 20})
        gone = conn.execute("SELECT COUNT(*) FROM skus WHERE id = ?", (fail_id,)).fetchone()[0]
        check(
            "delete in WMS success deletes the app row",
            good.status_code == 200 and good.json()["was_already_deleted"] is False and gone == 0 and not any(m["EntityId"] == 20 for m in materials),
            good.text,
        )
        already_id = client.post("/api/skus", json={"sku": "del_already", "name": "del", "barcode": "9551002100021", "uom": "EA"}).json()["id"]
        client.get("/api/skus/wms-status?refresh=true")
        wms["already"] = True
        already = client.post(f"/api/skus/{already_id}/delete-wms", json={"entity_id": 21})
        gone = conn.execute("SELECT COUNT(*) FROM skus WHERE id = ?", (already_id,)).fetchone()[0]
        check("delete already gone in WMS still deletes the app row", already.status_code == 200 and already.json()["was_already_deleted"] is True and gone == 0, already.text)
        wms["already"] = False
        unlinked = client.post("/api/skus", json={"sku": "del_unlinked", "name": "del", "barcode": "9559999999991", "uom": "EA"}).json()["id"]
        nolink = client.post(f"/api/skus/{unlinked}/delete-wms", json={"entity_id": 1})
        check("delete in WMS not offered for an unlinked row", nolink.status_code == 409)
        client.delete(f"/api/skus/{unlinked}")

        # Update in WMS: app SKU equals WMS MaterialNumber.
        for m in materials:
            if m["EntityId"] == 13:
                m["MaterialNumber"] = "ws_ammeltz"
        materials.append({"EntityId": 30, "MaterialNumber": "ambig", "MaterialSku": [
            {"Sku": "a", "UomCode": "EA", "MaterialBarcode": [{"Barcode": "30001"}]},
            {"Sku": "b", "UomCode": "EA", "MaterialBarcode": [{"Barcode": "30002"}]},
        ]})
        materials.append({"EntityId": 31, "MaterialNumber": "multibar", "MaterialSku": [
            {"Sku": "m", "UomCode": "EA", "MaterialBarcode": [{"Barcode": "31001"}, {"Barcode": "31002"}]},
        ]})
        upd_id = client.post("/api/skus", json={"sku": "ws_ammeltz", "name": "x", "barcode": "tmp", "uom": "EA"}).json().get("id")
        client.delete(f"/api/skus/{upd_id}")
        client.put(f"/api/skus/{ids['ws_ammeltz']}", json={"sku": "ws_ammeltz", "name": "ws_ammeltz", "barcode": "4987072048999", "uom": "EA"})
        amb = client.post("/api/skus", json={"sku": "ambig", "name": "ambig", "barcode": "30009", "uom": "EA"}).json()["id"]
        multi = client.post("/api/skus", json={"sku": "multibar", "name": "multibar", "barcode": "31009", "uom": "EA"}).json()["id"]
        st = {r["id"]: r for r in client.get("/api/skus/wms-status?refresh=true").json()["rows"]}
        row = st[ids["ws_ammeltz"]]
        check(
            "update in WMS offered when material number matches and barcode differs; Create hidden",
            row["state"] == "missing" and row["update_in_wms"] is True and (row["material_match"] or {}).get("material_id") == 13,
            str(row),
        )
        check("create in WMS still offered without a material number match", st[ids["ws_missing"]]["update_in_wms"] is False and st[ids["ws_missing"]]["material_match"] is None)
        prev = client.get(f"/api/skus/{ids['ws_ammeltz']}/update-in-wms").json()
        check(
            "update in WMS preview",
            prev["blocked"] is None and prev["material"] == {"entity_id": 13, "material_number": "ws_ammeltz"}
            and prev["changes"] == [{"field": "Barcode", "current": "4987072048511", "new": "4987072048999"}] and wms["updates"] == [],
            str(prev),
        )
        wms["update_fail"] = True
        failed = client.post(f"/api/skus/{ids['ws_ammeltz']}/update-in-wms")
        check("update in WMS failure shows the WMS message", failed.status_code >= 400 and "Update refused by the WMS" in failed.text, failed.text)
        wms["update_fail"] = False
        done = client.post(f"/api/skus/{ids['ws_ammeltz']}/update-in-wms")
        sent = wms["updates"][-1]
        mat13 = next(m for m in materials if m["EntityId"] == 13)
        check(
            "update in WMS success keeps other fields and children",
            done.status_code == 200 and sent["EntityId"] == 13 and sent["Entity"]["MaterialNumber"] == "ws_ammeltz"
            and sent["Entity"]["MaterialSku"][0]["Sku"] == "Ammeltz"
            and mat13["MaterialSku"][0]["MaterialBarcode"][0]["Barcode"] == "4987072048999" and "Push to ASM" in done.json()["note"],
            done.text,
        )
        after = {r["id"]: r for r in client.get("/api/skus/wms-status").json()["rows"]}[ids["ws_ammeltz"]]
        check("update in WMS refreshes the row status", after["state"] == "in_wms" and after["update_in_wms"] is False, str(after))
        nomatch = client.get(f"/api/skus/{ids['ws_missing']}/update-in-wms").json()
        nomatch_post = client.post(f"/api/skus/{ids['ws_missing']}/update-in-wms")
        check("update in WMS no match", nomatch["material"] is None and "No WMS material" in (nomatch["blocked"] or "") and nomatch_post.status_code == 409, str(nomatch))
        n_updates = len(wms["updates"])
        a1 = client.post(f"/api/skus/{amb}/update-in-wms")
        a2 = client.post(f"/api/skus/{multi}/update-in-wms")
        check(
            "update in WMS refuses ambiguous SKU rows or barcodes",
            a1.status_code == 409 and "SKU rows" in a1.text and a2.status_code == 409 and "barcodes" in a2.text and len(wms["updates"]) == n_updates,
            a1.text + " | " + a2.text,
        )
        for x in (amb, multi):
            client.delete(f"/api/skus/{x}")

        # WMS unreachable or failing: fall back to stored ids, unknown items are not checked.
        wms["down"] = True
        down = client.get("/api/skus/wms-status?refresh=true").json()
        drows = {r["id"]: r for r in down["rows"]}
        check(
            "wms status failure falls back",
            down["checked"] is False and down["reason"] and "down" in down["reason"]
            and drows[ids["ws_ammeltz"]]["state"] == "in_wms" and drows[ids["ws_ammeltz"]]["wms_entity_id"] == 13
            and drows[ids["ws_missing"]]["state"] == "not_checked",
            str(down),
        )
        client.put("/api/settings", json={"clear_wms_password": True})
        web.wms_client._cached = None
        unset = client.get("/api/skus/wms-status?refresh=true").json()
        check("wms status login not set", unset["checked"] is False and "not set" in (unset["reason"] or ""), str(unset))
    finally:
        server.shutdown()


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
        check("trial records error", recorded and recorded[0]["error"] and recorded[0]["response"]["message"] == "no read")


def _wait_job(client, job_id: str, seconds: float = 20) -> dict:
    deadline = time.time() + seconds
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

        verify_backups(client, data, dataset, detector, original)


def verify_backups(client, data: Path, dataset: bytes, detector: Path, original: bytes) -> None:
    """Training runs in a child process. A stand-in ultralytics package on PYTHONPATH replaces only the YOLO class."""
    import logging

    import app.main as worker
    from app.trainer import LogTail

    fake = Path(tempfile.mkdtemp(prefix="utm-fake-"))
    (fake / "ultralytics").mkdir()
    (fake / "ultralytics" / "__init__.py").write_text(
        """
import json, os, time
from pathlib import Path
from types import SimpleNamespace


class _Settings:
    def update(self, *_args, **_kwargs):
        return None


settings = _Settings()


def _log(entry):
    with open(os.environ["FAKE_LOG"], "a") as handle:
        handle.write(json.dumps(entry) + "\\n")


class YOLO:
    def __init__(self, path):
        self.callbacks = []
        self.names = {0: "UTM-MAIL-300"}
        item = Path(path)
        _log({"init": path, "content": item.read_bytes().decode("latin1") if item.is_file() else None})

    def add_callback(self, event, callback):
        self.callbacks.append(callback)

    def train(self, project, name, epochs, **kwargs):
        mode = os.environ.get("FAKE_MODE", "ok")
        _log({"train": kwargs, "epochs": epochs})
        print("Starting training for %d epochs" % epochs, flush=True)
        if mode == "fail":
            raise RuntimeError("stand-in training failure")
        if mode == "hang":
            time.sleep(600)
        for index in range(epochs):
            print("\\r  epoch %d/%d 50%%" % (index + 1, epochs), end="", flush=True)
            print("\\r  epoch %d/%d 100%%" % (index + 1, epochs), flush=True)
            for callback in self.callbacks:
                callback(SimpleNamespace(epoch=index, epochs=epochs))
        weights = Path(project) / name / "weights"
        weights.mkdir(parents=True, exist_ok=True)
        (weights / "best.pt").write_bytes(b"fine-tuned-weights")
"""
    )
    fake_log = fake / "calls.jsonl"
    os.environ["PYTHONPATH"] = str(fake)
    os.environ["FAKE_LOG"] = str(fake_log)
    models_dir = data / "models"

    def calls() -> list[dict]:
        if not fake_log.is_file():
            return []
        return [json.loads(line) for line in fake_log.read_text().splitlines() if line.strip()]

    def start(**fields):
        return client.post("/train", files={"dataset": ("d.zip", dataset, "application/zip")}, data=fields)

    def backups() -> list[Path]:
        return sorted(models_dir.glob("detector-bak-*.pt"))

    # What the log keeps: carriage returns rewrite a line, markers are read and hidden, colour codes are removed.
    seen: list[list[str]] = []
    tail = LogTail(on_marker=seen.append)
    tail.feed("one\n\x1b[32mtwo\x1b[0m\n  10%\r  50%\r100%\n@@UTM epoch 2 9\nlast")
    check("log tail rewrites progress", tail.tail() == ["one", "two", "100%", "last"], str(tail.tail()))
    check("log tail markers", seen == [["epoch", "2", "9"]], str(seen))

    # Only the polled GET lines are dropped from the access log.
    quiet = worker.QuietPolls()

    def record(method: str, path: str, status: int) -> logging.LogRecord:
        return logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", method, path, "1.1", status), None)

    check(
        "access log quiet for polls",
        not quiet.filter(record("GET", "/models", 200)) and not quiet.filter(record("GET", "/train/status?job_id=a", 200)) and not quiet.filter(record("GET", "/health", 200)),
    )
    check(
        "access log keeps the rest",
        quiet.filter(record("POST", "/models/active", 200)) and quiet.filter(record("POST", "/train", 200)) and quiet.filter(record("GET", "/models", 500)),
    )

    try:
        client.post("/models/active", json={"name": "detector"})
        check("no backups yet", backups() == [])

        refused = start(model_name="detector", base="active")
        check("default policy still protects imported", refused.status_code == 409, refused.text)
        check("bad base", start(model_name="x", base="sideways").status_code == 400)

        # A failed run keeps its traceback in the log, leaves detector.pt alone and makes no backup.
        os.environ["FAKE_MODE"] = "fail"
        failed = start(model_name="detector", base="active", existing="backup")
        check("finetune queued", failed.status_code == 200 and failed.json()["base_model"] == "detector", failed.text)
        state = _wait_job(client, failed.json()["job_id"])
        check("failed run", state["status"] == "failed", str(state))
        check("traceback in the job log", "Traceback" in state["log"] and "RuntimeError: stand-in training failure" in state["log"], state["log"])
        check("error line reported", "stand-in training failure" in (state.get("error") or ""), str(state.get("error")))
        check("failed run leaves detector", detector.read_bytes() == original and backups() == [])

        # A successful fine-tune starts from detector.pt, replaces it, and keeps the old file as a backup.
        os.environ["FAKE_MODE"] = "ok"
        fake_log.write_text("")
        ok = start(model_name="detector", base="active", existing="backup")
        state = _wait_job(client, ok.json()["job_id"])
        check("finetune done", state["status"] == "done", str(state))
        started_from = [c for c in calls() if "init" in c]
        check("finetune started from the active weights", any(c["content"] == original.decode("latin1") for c in started_from), str(started_from))
        check("child output captured", "Starting training for 20 epochs" in state["log"], state["log"])
        check("epoch progress", state["epoch"] == 20 and state["epochs"] == 20 and state["progress"] == 1, str(state))
        trained_with = [c["train"] for c in calls() if "train" in c][0]
        check(
            "no hang causes",
            trained_with["workers"] == 0 and trained_with["device"] == "cpu" and trained_with["amp"] is False and trained_with["plots"] is False,
            str(trained_with),
        )
        check("detector replaced", detector.read_bytes() == b"fine-tuned-weights")
        kept = backups()
        check("one backup kept", len(kept) == 1 and kept[0].read_bytes() == original and state["backup"] == kept[0].stem, str(kept))
        listed = {row["name"]: row for row in client.get("/models").json()["models"]}
        check(
            "backup listed",
            listed[kept[0].stem]["origin"] == "backup" and listed[kept[0].stem]["backup_of"] == "detector",
            str(listed),
        )
        check("detector stays imported, marked trained", listed["detector"]["origin"] == "imported" and listed["detector"]["trained_at"])
        check("result is active", listed["detector"]["active"] is True)

        # A second fine-tune keeps a second backup; the first is untouched.
        time.sleep(1.1)
        again = start(model_name="detector", base="active", existing="backup")
        _wait_job(client, again.json()["job_id"])
        check("second backup", len(backups()) == 2 and kept[0].read_bytes() == original)

        # From scratch starts from yolov8n.pt, saves under the chosen name and becomes active.
        fake_log.write_text("")
        fresh = start(model_name="scratch-one", base="scratch", existing="backup")
        state = _wait_job(client, fresh.json()["job_id"])
        check("scratch done", state["status"] == "done" and any(c.get("init") == "yolov8n.pt" for c in calls()), str(state))
        health = client.get("/health").json()
        check("scratch result active", health["model_name"] == "scratch-one")
        check("health reports torch", "torch" in health and health["torch"]["installed"] in (True, False))

        # A name clash on a scratch run backs up the old file first.
        time.sleep(1.1)
        clash = start(model_name="scratch-one", base="scratch", existing="backup")
        _wait_job(client, clash.json()["job_id"])
        check("scratch clash backed up", len(list(models_dir.glob("scratch-one-bak-*.pt"))) == 1)

        # Backups are never overwritten, and they can be restored by making them active.
        refuse = start(model_name=kept[0].stem, base="scratch", existing="backup")
        check("backup is not a target", refuse.status_code == 409 and "backup" in refuse.json()["detail"], refuse.text)
        restored = client.post("/models/active", json={"name": kept[0].stem})
        check("backup can be set active", restored.status_code == 200 and restored.json()["active"] is True)
        check("backup still intact", kept[0].read_bytes() == original)
        client.post("/models/active", json={"name": "detector"})

        # Stall watchdog: a run that goes quiet is killed, marked failed, and the lock is freed.
        os.environ["FAKE_MODE"] = "hang"
        worker.STALL_SECONDS = 2
        before = detector.read_bytes()
        stalled = start(model_name="detector", base="active", existing="backup")
        state = _wait_job(client, stalled.json()["job_id"], seconds=30)
        check("stalled run fails", state["status"] == "failed" and state["error"] == "Training stalled: no progress for 2 s", str(state))
        check("stall keeps the last output", "Starting training for 20 epochs" in state["log"] and state["log"].rstrip().endswith("2 s"), state["log"])
        check("stall leaves detector", detector.read_bytes() == before)

        # Cancel: the child is killed and the next run is accepted at once.
        worker.STALL_SECONDS = 0
        cancelling = start(model_name="detector", base="active", existing="backup")
        job_id = cancelling.json()["job_id"]
        deadline = time.time() + 20
        while time.time() < deadline and "Starting training" not in client.get("/train/status", params={"job_id": job_id}).json()["log"]:
            time.sleep(0.2)
        running = client.get("/train/status", params={"job_id": job_id}).json()
        check("running run reports idle time", running["status"] == "running" and running["idle_s"] is not None, str(running))
        busy = start(model_name="other", base="scratch")
        check("one run at a time", busy.status_code == 409 and "already in progress" in busy.json()["detail"], busy.text)
        stopped = client.post("/train/cancel", json={"job_id": job_id})
        check("cancel stops the run", stopped.status_code == 200 and stopped.json()["status"] == "cancelled", stopped.text)
        check("cancel keeps detector", detector.read_bytes() == before)
        nothing = client.post("/train/cancel", json={})
        check("cancel with nothing running", nothing.status_code == 409, nothing.text)
        os.environ["FAKE_MODE"] = "ok"
        free = start(model_name="detector", base="active", existing="backup")
        check("lock freed after cancel", free.status_code == 200, free.text)
        _wait_job(client, free.json()["job_id"])

        # Fine-tuning needs an active model.
        (models_dir / "catalog.json").write_text(json.dumps({"active": "gone", "models": {}}))
        for path in models_dir.glob("*.pt"):
            path.rename(path.with_suffix(".hold"))
        none = start(model_name="x", base="active")
        check("finetune needs active", none.status_code == 409 and "no active model" in none.json()["detail"], none.text)
        for path in models_dir.glob("*.hold"):
            path.rename(path.with_suffix(".pt"))
    finally:
        os.environ.pop("PYTHONPATH", None)
        os.environ.pop("FAKE_MODE", None)


def verify_train_polling(client, web) -> None:
    """The console follows a worker run with no time limit. httpx.get is replaced here, in the test only."""

    class Reply:
        def __init__(self, status_code: int, body: dict) -> None:
            self.status_code = status_code
            self._body = body

        def json(self) -> dict:
            return self._body

    replies: list = []

    def fake_get(url, params=None, timeout=None):
        item = replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    real_get, real_ensure = web.httpx.get, web._ensure_poller
    web.httpx.get = fake_get
    web._ensure_poller = lambda _job_id: None
    conn = web.db.get_conn()

    def new_job(status: str, log: str, note: dict) -> int:
        cur = conn.execute(
            "INSERT INTO train_jobs (status, progress, log, message, started_at) VALUES (?, 0, ?, ?, ?)",
            (status, log, json.dumps(note), web.iso_now()),
        )
        conn.commit()
        return int(cur.lastrowid)

    try:
        job = new_job("running", "", {"model_name": "mal", "remote_id": "abc", "worker_url": "http://w", "mode": "scratch", "base": "yolov8n.pt"})
        replies.append(web.httpx.ConnectError("down"))
        check("poll survives unreachable worker", web._poll_once(job) is False)
        state = client.get("/api/train/status").json()
        check("status says unreachable", state["status"] == "running" and state["worker_reachable"] is False, str(state))
        replies.append(Reply(200, {"job_id": "abc", "status": "running", "progress": 0.15, "log": "epoch 3/20", "epoch": 3, "epochs": 20}))
        check("poll running", web._poll_once(job) is False)
        state = client.get("/api/train/status").json()
        check(
            "status epoch and elapsed",
            state["status"] == "running" and state["epoch"] == 3 and state["epochs"] == 20 and state["worker_reachable"] is True and state["elapsed_s"] is not None,
            str(state),
        )
        replies.append(Reply(200, {"job_id": "abc", "status": "done", "progress": 1, "log": "weights mal.pt", "model_name": "mal", "classes": [], "backup": None}))
        check("poll done", web._poll_once(job) is True)
        state = client.get("/api/train/status").json()
        check("done applied", state["status"] == "done" and web.db.get_settings()["inference_model_name"] == "mal", str(state))

        job = new_job("running", "", {"model_name": "x", "remote_id": "gone", "worker_url": "http://w"})
        replies.append(Reply(404, {"detail": "Training job was not found"}))
        check("poll lost job", web._poll_once(job) is True)
        check("lost job failed", client.get("/api/train/status").json()["status"] == "failed")

        job = new_job("running", "", {"model_name": "y", "remote_id": "r1", "worker_url": "http://w"})
        replies.append(Reply(200, {"job_id": "r1", "status": "failed", "log": "Training failed: boom"}))
        check("poll worker failure", web._poll_once(job) is True)
        failed = client.get("/api/train/status").json()
        check("worker failure decides", failed["status"] == "failed" and "boom" in failed["log"], str(failed))

        # A run the old 2 minute timeout marked failed is followed again and finishes when the worker does.
        job = new_job("failed", "6 images\nTraining status timed out", {"model_name": "mal2", "worker_url": "http://w"})
        state = client.get("/api/train/status").json()
        check("legacy timeout resumed", state["status"] == "running" and "timed out" not in state["log"], str(state))
        replies.append(Reply(200, {"job_id": "zz", "status": "done", "log": "weights mal2.pt", "model_name": "mal2", "classes": []}))
        check("legacy poll done", web._poll_once(job) is True)
        check("legacy result applied", web.db.get_settings()["inference_model_name"] == "mal2")
        again = client.get("/api/train/status").json()
        check("legacy resumed once", again["status"] == "done", str(again))

        # Cancel goes to the worker; its answer ends the run and puts each SKU's status back.
        conn.execute(
            "INSERT INTO skus (sku, name, barcode, uom, model_status, created_at, updated_at) VALUES ('CANCEL-1', 'Cancel one', '9551003000001', 'EA', 'training', ?, ?)",
            (web.iso_now(), web.iso_now()),
        )
        conn.commit()
        job = new_job(
            "running",
            "Starting training",
            {"model_name": "z", "remote_id": "c1", "worker_url": "http://w", "prev_status": {"CANCEL-1": "ready"}},
        )
        sent: list = []

        def fake_post(url, json=None, timeout=None):
            sent.append((url, json))
            return Reply(200, {"job_id": "c1", "status": "cancelled"})

        real_post = web.httpx.post
        web.httpx.post = fake_post
        replies.append(Reply(200, {"job_id": "c1", "status": "cancelled", "log": "Starting training\nTraining cancelled"}))
        try:
            cancelled = client.post("/api/train/cancel")
        finally:
            web.httpx.post = real_post
        check("cancel proxied", cancelled.status_code == 200 and sent == [("http://w/train/cancel", {"job_id": "c1"})], str(sent))
        check("cancel recorded", cancelled.json()["status"] == "cancelled", cancelled.text)
        restored = conn.execute("SELECT model_status FROM skus WHERE sku = 'CANCEL-1'").fetchone()["model_status"]
        check("cancel restores SKU status", restored == "ready", restored)
        idle = client.post("/api/train/cancel")
        check("cancel with nothing running", idle.status_code == 409, idle.text)

        # A frame can be captured unmarked, boxed later, and the box cleared again.
        sku_row = conn.execute("SELECT id FROM skus WHERE sku = 'CANCEL-1'").fetchone()
        cur = conn.execute(
            "INSERT INTO samples (sku_id, image_path, bbox, created_at) VALUES (?, 'x.jpg', NULL, ?)", (sku_row["id"], web.iso_now())
        )
        conn.commit()
        sample_id = cur.lastrowid
        boxed = client.put(f"/api/samples/{sample_id}", json={"bbox": [0.1, 0.1, 0.5, 0.5]})
        # Dataset upload and Grow dataset.
        from PIL import Image as PILImage

        def jpeg_bytes(color, size=(64, 48)):
            buf = io.BytesIO()
            PILImage.new("RGB", size, color).save(buf, format="JPEG")
            return buf.getvalue()

        ds_id = client.post("/api/skus", json={"sku": "ds_prod", "name": "Dataset product", "barcode": "9551000000999", "uom": "EA"}).json()["id"]
        a, bimg = jpeg_bytes((200, 10, 10)), jpeg_bytes((10, 200, 10))
        up = client.post(
            f"/api/skus/{ds_id}/dataset/upload",
            files=[("files", ("a.jpg", a, "image/jpeg")), ("files", ("b.png", bimg, "image/png")), ("files", ("c.txt", b"x", "text/plain"))],
        ).json()
        check("upload loose images", up["added"] == 2 and up["boxed"] == 0 and up["skipped"] == 1, str(up))
        dup = client.post(f"/api/skus/{ds_id}/dataset/upload", files=[("files", ("a2.jpg", a, "image/jpeg"))]).json()
        check("upload dedupe by content hash", dup["added"] == 0 and dup["skipped_reasons"].get("already uploaded") == 1, str(dup))
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as z:
            z.writestr("data.yaml", "names: [other, ds_prod]\n")
            z.writestr("images/train/z1.jpg", jpeg_bytes((10, 10, 200)))
            z.writestr("labels/train/z1.txt", "0 0.5 0.5 0.8 0.8\n1 0.25 0.5 0.3 0.4\n")
            z.writestr("images/train/z2.jpg", jpeg_bytes((200, 200, 10)))
            z.writestr("labels/train/z2.txt", "0 0.5 0.5 0.2 0.2\n0 0.3 0.3 0.6 0.6\n")
            z.writestr("images/train/z3.jpg", jpeg_bytes((90, 90, 90)))
        zu = client.post(f"/api/skus/{ds_id}/dataset/upload", files=[("files", ("set.zip", zbuf.getvalue(), "application/zip"))]).json()
        frames = {m["id"]: m for m in client.get("/api/samples", params={"sku_id": ds_id}).json()["samples"]} if True else {}
        boxes = sorted([tuple(round(v, 3) for v in m["bbox"]) for m in frames.values() if m["bbox"]])
        check(
            "upload YOLO zip with labels",
            zu["added"] == 3 and zu["boxed"] == 2 and zu["several_boxes"] == 1 and boxes == [(0.0, 0.0, 0.6, 0.6), (0.1, 0.3, 0.4, 0.7)],
            str((zu, boxes)),
        )
        # box one loose image so it is a source, then grow
        loose = [m for m in frames.values() if not m["bbox"]]
        client.put(f"/api/samples/{loose[0]['id']}", json={"bbox": [0.2, 0.3, 0.4, 0.6]})
        started = client.post(f"/api/skus/{ds_id}/dataset/grow", json={"copies": 3})
        job = started.json()
        check("grow returns a job at once", started.status_code == 200 and job.get("job_id") and job["total"] == 9, started.text)
        second = client.post(f"/api/skus/{ds_id}/dataset/grow", json={"copies": 3})
        check("second grow job for the same product refused while running", second.status_code == 409 or job["state"] == "done", second.text)
        deadline = time.time() + 120
        while job["state"] == "running" and time.time() < deadline:
            time.sleep(0.2)
            job = client.get(f"/api/dataset/grow/{job['job_id']}").json()
        grown = job
        current = client.get(f"/api/skus/{ds_id}/dataset/grow").json()["job"]
        check("grow job completes via status polling", job["state"] == "done" and job["done"] == 9 and current and current["job_id"] == job["job_id"], str(job))
        after = client.get("/api/samples", params={"sku_id": ds_id}).json()["samples"]
        copies = [m for m in after if m.get("source_id") is not None]
        valid = all(m["bbox"] and 0 <= m["bbox"][0] < m["bbox"][2] <= 1 and 0 <= m["bbox"][1] < m["bbox"][3] <= 1 for m in copies)
        check(
            "grow creates N copies per boxed original with valid boxes",
            grown["made"] == 9 and grown["sources"] == 3 and len(copies) == 9 and valid and grown["originals"] == 5,
            str((grown, len(copies))),
        )
        again = client.post(f"/api/skus/{ds_id}/dataset/grow", json={"copies": 2}).json()
        deadline = time.time() + 120
        while again["state"] == "running" and time.time() < deadline:
            time.sleep(0.2)
            again = client.get(f"/api/dataset/grow/{again['job_id']}").json()
        check("grow does not use copies as sources", again["sources"] == 3 and again["made"] == 6, str(again))
        import dataset as ds_mod

        base = PILImage.new("RGB", (100, 80), (0, 0, 0))
        import random as random_mod

        sequence = iter([0.1, 0.9, 0.9, 0.9, 0.9, 0.9])
        real_random = random_mod.Random.random
        real_uniform = random_mod.Random.uniform
        random_mod.Random.random = lambda self: next(sequence, 0.9)
        random_mod.Random.uniform = lambda self, a, b: 1.0 if (a, b) == (0.85, 1.15) else (0.0 if a < 0 < b else real_uniform(self, a, b))
        try:
            _img, fb, used = ds_mod.augment(base, [0.2, 0.3, 0.4, 0.6], 1)
        finally:
            random_mod.Random.random = real_random
            random_mod.Random.uniform = real_uniform
        flipped_seen = used == ["flip"] and abs(fb[0] - 0.6) < 1e-6 and abs(fb[2] - 0.8) < 1e-6 and fb[1] == 0.3 and fb[3] == 0.6
        check("flip transforms the box correctly", flipped_seen)
        src = loose[0]["id"]
        deleted = client.delete(f"/api/samples/{src}").json()
        left = client.get("/api/samples", params={"sku_id": ds_id}).json()["samples"]
        check("delete source cascades to its copies", deleted.get("copies_removed") == 5 and not any(m.get("source_id") == src or m["id"] == src for m in left), str(deleted))
        removed = client.delete(f"/api/skus/{ds_id}/dataset/copies").json()
        left = client.get("/api/samples", params={"sku_id": ds_id}).json()["samples"]
        import dataset as ds_speed

        big = PILImage.new("RGB", (1280, 720), (100, 120, 140))
        t0 = time.perf_counter()
        ds_speed.add_noise(big, 8, 3)
        noise_s = time.perf_counter() - t0
        check("noise on a 1280x720 frame is fast", noise_s < 0.5, f"{noise_s:.3f}s")
        # A slow-ish job on larger frames: a second job is refused, and other requests stay quick.
        slow_id = client.post("/api/skus", json={"sku": "ds_slow", "name": "Slow", "barcode": "9551000000998", "uom": "EA"}).json()["id"]
        client.post(f"/api/skus/{slow_id}/dataset/upload", files=[("files", (f"s{i}.jpg", jpeg_bytes((i * 20, 80, 160), (1280, 720)), "image/jpeg")) for i in range(6)])
        for m in client.get("/api/samples", params={"sku_id": slow_id}).json()["samples"]:
            client.put(f"/api/samples/{m['id']}", json={"bbox": [0.2, 0.2, 0.6, 0.6]})
        slow = client.post(f"/api/skus/{slow_id}/dataset/grow", json={"copies": 5}).json()
        dup = client.post(f"/api/skus/{slow_id}/dataset/grow", json={"copies": 5})
        worst = 0.0
        polls = 0
        while client.get(f"/api/dataset/grow/{slow['job_id']}").json()["state"] == "running" and polls < 600:
            t0 = time.perf_counter()
            h = client.get("/api/health")
            worst = max(worst, time.perf_counter() - t0)
            polls += 1
            time.sleep(0.05)
        finished = client.get(f"/api/dataset/grow/{slow['job_id']}").json()
        check("second grow job refused with 409 while running", dup.status_code == 409, dup.text)
        check("health stays quick while grow runs", h.status_code == 200 and worst < 1.0 and polls > 0, f"worst {worst:.3f}s over {polls} polls")
        check("slow grow job finished", finished["state"] == "done" and finished["made"] == 30, str(finished))
        client.delete(f"/api/skus/{slow_id}")
        check("remove copies", removed["removed"] == 10 and all(m.get("source_id") is None for m in left) and len(left) == 4, str((removed, len(left))))
        client.delete(f"/api/skus/{ds_id}")

        check("box saved on an unmarked frame", boxed.status_code == 200 and boxed.json()["bbox"] == [0.1, 0.1, 0.5, 0.5], boxed.text)
        adjusted = client.put(f"/api/samples/{sample_id}", json={"bbox": [0.2, 0.15, 0.6, 0.55]})
        again = client.put(f"/api/samples/{sample_id}", json={"bbox": [0.25, 0.15, 0.6, 0.5]})
        listed = next((m for m in client.get(f"/api/skus/{sku_row['id']}/samples").json().get("samples", []) if m["id"] == sample_id), None) if client.get(f"/api/skus/{sku_row['id']}/samples").status_code == 200 else None
        check(
            "auto-save can replace a box repeatedly (adjust, move)",
            adjusted.status_code == 200 and again.status_code == 200 and again.json()["bbox"] == [0.25, 0.15, 0.6, 0.5] and (listed is None or listed["bbox"] == [0.25, 0.15, 0.6, 0.5]),
            again.text,
        )
        outside = client.put(f"/api/samples/{sample_id}", json={"bbox": [0.6, 0.15, 0.2, 0.5]})
        check("box with flipped corners refused", outside.status_code == 400, outside.text)
        cleared = client.delete(f"/api/samples/{sample_id}/bbox")
        check("box cleared", cleared.status_code == 200 and cleared.json()["bbox"] is None, cleared.text)
        check("clear box on a missing frame", client.delete("/api/samples/999999/bbox").status_code == 404)
    finally:
        web.httpx.get = real_get
        web._ensure_poller = real_ensure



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


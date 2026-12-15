import hashlib
import json
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LICENSE = ROOT / "eca_demos" / "smart_iot" / "license.lic"


def normalize_demo_ns(raw: str) -> str:
    cleaned = "".join(char.lower() for char in raw if char.isalnum())
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return cleaned
    digest = hashlib.sha1(cleaned.encode("utf-8")).hexdigest()[:4]
    return f"{cleaned[:4]}{digest}"


DEMO_NS = normalize_demo_ns(os.getenv("DEMO_NS", "").strip())


def namespaced(name: str) -> str:
    return f"{name}_{DEMO_NS}" if DEMO_NS else name


def api_username() -> str:
    return os.getenv("API_USERNAME", "dashrt_demo@email.com")


def api_password() -> str:
    return os.getenv("API_PASSWORD", "dashrt_admin")


SOURCE_A_ID = namespaced("dashrt_src_a")
SOURCE_B_ID = namespaced("dashrt_src_b")
SOURCE_C_ID = namespaced("dashrt_src_c")
PAG_ID = namespaced("dashrt_pag")
CORE_ID = namespaced("dashrt_core")

SOURCE_A_TOPIC = namespaced("dashboard_rt_src_a_sub")
SOURCE_B_TOPIC = namespaced("dashboard_rt_src_b_sub")
SOURCE_C_TOPIC = namespaced("dashboard_rt_src_c_sub")
PAG_TOPIC = namespaced("dashboard_rt_pag_sub")
GOAL_TOPIC = f"{PAG_ID}_goal294ee212"
REASONING_TOPIC = f"{CORE_ID}_reasoning495dj583"
AGENT_TOPIC = f"{CORE_ID}_agent394fx313"


def required_topics() -> list[str]:
    return [
        SOURCE_A_TOPIC,
        SOURCE_B_TOPIC,
        SOURCE_C_TOPIC,
        PAG_TOPIC,
        GOAL_TOPIC,
        REASONING_TOPIC,
        AGENT_TOPIC,
    ]


def db_url() -> str:
    return os.getenv("DB_URL", "postgres://postgres:postgrespw@localhost:5432")


def kafka_url() -> str:
    return os.getenv("KAFKA_URL", "127.0.0.1:9092")


def vse_url() -> str:
    return os.getenv("VSE_URL", "http://localhost:6334")


def vse_config() -> dict:
    url = vse_url()
    return {
        "client_type": "qdrant",
        "url": url,
        "qdrant_config": {
            "vse_url": url,
            "similarity_metric": "euclid",
            "hnsw_config": {
                "full_scan_threshold": 10000,
                "max_indexing_threads": 0,
                "m": 16,
                "ef_construct": 100,
            },
            "wal_config": {
                "wal_capacity_mb": 32,
                "wal_segments_ahead": 0,
            },
            "optimizer_config": {
                "deleted_threshold": 0.2,
                "vacuum_min_vector_number": 1000,
                "default_segment_number": 0,
                "max_segment_size": None,
                "memmap_threshold": None,
                "indexing_threshold": 2000,
                "flush_interval_sec": 5,
                "max_optimization_threads": 1,
            },
            "shard_number": 1,
            "on_disk_payload": False,
            "timeout": 10,
        },
        "pgvector_config": None,
    }


def license_config() -> dict:
    license_path = os.getenv("LICENSE_PATH")
    if license_path:
        return {"online": None, "offline": {"license_file": license_path}}
    if DEFAULT_LICENSE.exists():
        return {"online": None, "offline": {"license_file": str(DEFAULT_LICENSE)}}
    return {"online": None, "offline": None}


def source_twin_config(
    module_id: str,
    topic: str,
    display_name: str,
    log_file: str,
) -> dict:
    return {
        "db_config": {
            "table": module_id,
            "uri": db_url(),
        },
        "vse_config": vse_config(),
        "log_config": {
            "level": "info",
            "log_file": log_file,
            "sentry": None,
        },
        "license_config": license_config(),
        "digital_twin_type": "streamer",
        "physical_twin_type": "sensor",
        "shape": [3, 3],
        "display_name": display_name,
        "module_id": module_id,
        "duration_threshold": "1s",
        "sync_rate": "250ms",
        "sync_once": False,
        "broker_config": {
            "url": kafka_url(),
            "subscribe": topic,
            "publish": "",
        },
        "ras_config": None,
        "in_twins": [],
        "out_twins": [],
    }


def pag_twin_config() -> dict:
    source_a = source_twin_config(
        SOURCE_A_ID,
        SOURCE_A_TOPIC,
        "Dashboard Source A",
        "/tmp/dashrt_source_a.log",
    )
    source_b = source_twin_config(
        SOURCE_B_ID,
        SOURCE_B_TOPIC,
        "Dashboard Source B",
        "/tmp/dashrt_source_b.log",
    )
    source_c = source_twin_config(
        SOURCE_C_ID,
        SOURCE_C_TOPIC,
        "Dashboard Source C",
        "/tmp/dashrt_source_c.log",
    )
    return {
        "db_config": {
            "table": PAG_ID,
            "uri": db_url(),
        },
        "vse_config": vse_config(),
        "log_config": {
            "level": "info",
            "log_file": "/tmp/dashrt_pag.log",
            "sentry": None,
        },
        "license_config": license_config(),
        "digital_twin_type": "reader",
        "physical_twin_type": "sensor",
        "shape": [3, 3],
        "display_name": "Dashboard PAG",
        "module_id": PAG_ID,
        "duration_threshold": "1s",
        "sync_rate": "250ms",
        "sync_once": False,
        "broker_config": {
            "url": kafka_url(),
            "subscribe": PAG_TOPIC,
            "publish": "",
        },
        "ras_config": None,
        "in_twins": [source_a, source_b, source_c],
        "out_twins": [],
    }


def core_config() -> dict:
    source_a = source_twin_config(
        SOURCE_A_ID,
        SOURCE_A_TOPIC,
        "Dashboard Source A",
        "/tmp/dashrt_source_a.log",
    )
    source_b = source_twin_config(
        SOURCE_B_ID,
        SOURCE_B_TOPIC,
        "Dashboard Source B",
        "/tmp/dashrt_source_b.log",
    )
    source_c = source_twin_config(
        SOURCE_C_ID,
        SOURCE_C_TOPIC,
        "Dashboard Source C",
        "/tmp/dashrt_source_c.log",
    )
    pag = pag_twin_config()
    return {
        "module_id": CORE_ID,
        "pag": PAG_ID,
        "recall": 12,
        "valence_threshold": -10.0,
        "range": 12,
        "sync_rate": "250ms",
        "duration_threshold": "1s",
        "sync_once": False,
        "twin_configs": [source_a, source_b, source_c, pag],
        "db_config": {
            "table": CORE_ID,
            "uri": db_url(),
        },
        "embedding_config": None,
        "document_config": None,
        "log_config": {
            "level": "info",
            "log_file": "/tmp/dashrt_core.log",
            "sentry": None,
        },
        "license_config": license_config(),
    }


def mono_config() -> dict:
    source_a = source_twin_config(
        SOURCE_A_ID,
        SOURCE_A_TOPIC,
        "Dashboard Source A",
        "/tmp/dashrt_source_a.log",
    )
    source_b = source_twin_config(
        SOURCE_B_ID,
        SOURCE_B_TOPIC,
        "Dashboard Source B",
        "/tmp/dashrt_source_b.log",
    )
    source_c = source_twin_config(
        SOURCE_C_ID,
        SOURCE_C_TOPIC,
        "Dashboard Source C",
        "/tmp/dashrt_source_c.log",
    )
    pag = pag_twin_config()
    return {
        "twins": [source_a, source_b, source_c, pag],
        "corepp_config": core_config(),
        "coreaa_config": None,
        "coreres_config": None,
        "coreus_config": None,
        "document_config": None,
        "log_config": {
            "level": "info",
            "log_file": "/tmp/dashrt_mono.log",
            "sentry": None,
        },
        "license_config": license_config(),
    }


def server_config() -> dict:
    return {
        "host": "0.0.0.0",
        "port": "2580",
        "cors_max_age": 3600,
        "user_config": {
            "username": api_username(),
            "password": api_password(),
            "db_config": {
                "table": "user_avenieca",
                "uri": db_url(),
            },
        },
        "cortex_config": core_config(),
        "log_config": {
            "level": "info",
            "log_file": "/tmp/dashrt_server.log",
            "sentry": None,
        },
        "license_config": license_config(),
    }


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "configs"
    out.mkdir(parents=True, exist_ok=True)
    write_json(
        out / "source_a_twin.json",
        {"twin": source_twin_config(SOURCE_A_ID, SOURCE_A_TOPIC, "Dashboard Source A", "/tmp/dashrt_source_a.log")},
    )
    write_json(
        out / "source_b_twin.json",
        {"twin": source_twin_config(SOURCE_B_ID, SOURCE_B_TOPIC, "Dashboard Source B", "/tmp/dashrt_source_b.log")},
    )
    write_json(
        out / "source_c_twin.json",
        {"twin": source_twin_config(SOURCE_C_ID, SOURCE_C_TOPIC, "Dashboard Source C", "/tmp/dashrt_source_c.log")},
    )
    write_json(out / "pag_twin.json", {"twin": pag_twin_config()})
    write_json(out / "core_pp.json", {"cortex": core_config()})
    write_json(out / "mono.json", {"mono": mono_config()})
    write_json(out / "server.json", {"server": server_config()})

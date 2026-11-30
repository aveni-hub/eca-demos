import argparse
import hashlib
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "avenieca-python"))

from avenieca import Signal
from avenieca.config.broker import Broker
from avenieca.producers import Event

from config import (
    PAG_ID,
    SOURCE_A_ID,
    SOURCE_B_ID,
    SOURCE_C_ID,
    SOURCE_A_TOPIC,
    SOURCE_B_TOPIC,
    SOURCE_C_TOPIC,
    api_password,
    api_username,
    kafka_url,
)
from seed_cortex_abstractions import seed_cortex_abstractions

API_BASE_URL = "http://127.0.0.1:2580"

CONFIG_DIR = Path(__file__).resolve().parent / "configs"
CURRENT_RUNTIME_FILE = Path(__file__).resolve().parent / ".current_runtime"
RUNTIME_GLOB = "/tmp/dashrt_runtime_*"


def one_hot(index: int) -> list[float]:
    return [1.0 if position == index else 0.0 for position in range(9)]


def classic_state_for_stream(stream_name: str, step: int) -> list[float]:
    if stream_name == "a":
        index = step % 9
    elif stream_name == "b":
        index = (8 - step) % 9
    else:
        bounce = [0, 4, 8, 4, 0, 3, 6, 3, 0]
        index = bounce[step % len(bounce)]
    return one_hot(index)


def rich_state_for_stream(stream_name: str, step: int) -> list[float]:
    if stream_name == "a":
        center_x = 1.0 + 0.92 * math.sin(step * 0.27)
        center_y = 1.0 + 0.88 * math.cos(step * 0.19 + 0.7)
        pulse = 0.58 + 0.42 * math.sin(step * 0.14 + 0.5)
        bias = 0.18
        sigma = 0.58
        harmonic_phase = 0.0
    elif stream_name == "b":
        center_x = 1.0 + 0.9 * math.cos(step * 0.23 + 1.4)
        center_y = 1.0 + 0.9 * math.sin(step * 0.31 + 0.2)
        pulse = 0.55 + 0.45 * math.cos(step * 0.11 + 1.1)
        bias = -0.12
        sigma = 0.63
        harmonic_phase = 1.7
    else:
        center_x = 1.0 + 0.78 * math.sin(step * 0.41 + 2.2)
        center_y = 1.0 + 0.96 * math.sin(step * 0.17 + 0.9)
        pulse = 0.52 + 0.48 * math.sin(step * 0.09 + 2.6)
        bias = 0.3
        sigma = 0.71
        harmonic_phase = 3.4

    values: list[float] = []
    for index in range(9):
        row = index // 3
        col = index % 3
        distance_sq = (row - center_y) ** 2 + (col - center_x) ** 2
        hotspot = math.exp(-distance_sq / sigma)
        harmonic = 0.5 + 0.5 * math.sin(step * 0.21 + index * 0.73 + harmonic_phase)
        diagonal = 0.5 + 0.5 * math.cos(step * 0.13 + (row + col) * 1.1 - bias)
        ripple = 0.5 + 0.5 * math.sin(step * 0.17 + (row - col) * 1.6 + bias)
        edge = 1.0 if row in (0, 2) or col in (0, 2) else 0.4

        value = (
            0.56 * hotspot
            + 0.18 * harmonic
            + 0.14 * diagonal
            + 0.12 * ripple
        )
        value = value * (0.72 + 0.28 * pulse) + edge * 0.05
        values.append(value)

    peak = max(values) or 1.0
    floor = min(values)
    span = peak - floor or 1.0
    normalized = [(value - floor) / span for value in values]
    return [round(value, 4) for value in normalized]


def state_for_stream(stream_name: str, step: int, pattern: str) -> list[float]:
    if pattern == "classic":
        return classic_state_for_stream(stream_name, step)
    return rich_state_for_stream(stream_name, step)


def load_twin_runtime(config_name: str, fallback_topic: str) -> tuple[str, str]:
    config_path = CONFIG_DIR / config_name
    if not config_path.exists():
        return kafka_url(), fallback_topic

    with config_path.open() as handle:
        payload = json.load(handle)

    twin = payload.get("twin", payload)
    broker_config = twin.get("broker_config") or {}
    return (
        broker_config.get("url", kafka_url()),
        broker_config.get("subscribe", fallback_topic),
    )


def load_twin_module_id(config_name: str, fallback_module_id: str) -> str:
    config_path = CONFIG_DIR / config_name
    if not config_path.exists():
        return fallback_module_id
    with config_path.open() as handle:
        payload = json.load(handle)
    twin = payload.get("twin", payload)
    return twin.get("module_id", fallback_module_id)


def build_event(url: str, topic: str) -> Event:
    return Event(
        config=Broker(
            url=url,
            digital_twin_topic=topic,
            physical_twin_topic="",
        )
    )


def latest_runtime_dir() -> Path | None:
    if CURRENT_RUNTIME_FILE.exists():
        configured = Path(CURRENT_RUNTIME_FILE.read_text().strip())
        if configured.is_dir():
            return configured
    candidates = sorted(Path("/tmp").glob("dashrt_runtime_*"), key=lambda path: path.stat().st_mtime)
    return candidates[-1] if candidates else None


def require_live_runtime() -> None:
    runtime_dir = latest_runtime_dir()
    if runtime_dir is None:
        raise SystemExit(
            "no dashboard runtime was found under /tmp/dashrt_runtime_*. "
            "Start it first with: bash run_split_demo.sh"
        )

    expected = [
        "source_a_twin",
        "source_b_twin",
        "source_c_twin",
        "pag_twin",
        "core_agent",
        "core_reasoning",
        "server",
    ]
    dead: list[str] = []
    for name in expected:
        pid_file = runtime_dir / "pids" / f"{name}.pid"
        if not pid_file.exists():
            dead.append(name)
            continue
        try:
            pid = int(pid_file.read_text().strip())
        except ValueError:
            dead.append(name)
            continue
        try:
            # Signal 0 checks process existence without killing it.
            import os

            os.kill(pid, 0)
        except OSError:
            dead.append(name)

    if dead:
        raise SystemExit(
            "dashboard runtime is not live. "
            f"dead or missing processes: {', '.join(dead)}. "
            "Restart it with: bash stop_split_demo.sh && bash run_split_demo.sh"
        )


def human_input_for_stream(stream_name: str, step: int) -> str:
    phase = step % 12
    if stream_name == "a":
        conditions = [
            "cool and clear",
            "warming slowly",
            "warm with light haze",
            "hot and dry",
            "cooling after peak",
            "stable evening air",
        ]
        return (
            f"North district observation A-{step:03d}: conditions are "
            f"{conditions[phase % len(conditions)]}; phase {phase}."
        )
    if stream_name == "b":
        traffic = [
            "free flowing",
            "building steadily",
            "dense near the interchange",
            "slowing through the center",
            "recovering after congestion",
            "light across all lanes",
        ]
        return (
            f"East transit observation B-{step:03d}: traffic is "
            f"{traffic[phase % len(traffic)]}; phase {phase}."
        )
    operations = [
        "packing queue is low",
        "packing queue is rising",
        "sorting line is near capacity",
        "dispatch activity is at peak",
        "backlog is clearing",
        "all stations are stable",
    ]
    return (
        f"Warehouse observation C-{step:03d}: "
        f"{operations[phase % len(operations)]}; phase {phase}."
    )


def ensure_source_inputs(steps: int) -> dict[tuple[str, int], int]:
    login = api_json(
        "/v1/auth/session/login",
        payload={"username": api_username(), "password": api_password()},
    )
    token = login["session_id"]
    modules = {
        "a": load_twin_module_id("source_a_twin.json", SOURCE_A_ID),
        "b": load_twin_module_id("source_b_twin.json", SOURCE_B_ID),
        "c": load_twin_module_id("source_c_twin.json", SOURCE_C_ID),
    }
    result: dict[tuple[str, int], int] = {}

    for stream_name, module_id in modules.items():
        existing = api_json(
            f"/v1/embedding/{urllib.parse.quote(module_id)}",
            token=token,
        )
        by_hash = {item["hash"]: item for item in existing}
        for step in range(steps):
            input_text = human_input_for_stream(stream_name, step)
            input_hash = hashlib.sha256(
                f"{module_id}:{input_text}".encode("utf-8")
            ).hexdigest()
            embedding = by_hash.get(input_hash)
            if embedding is None:
                embedding = api_json(
                    "/v1/embedding",
                    token=token,
                    payload={
                        "module_id": module_id,
                        "input": input_text,
                        "hash": input_hash,
                    },
                )
                by_hash[input_hash] = embedding
            result[(stream_name, step)] = int(embedding["id"])

    print(f"prepared {len(result)} human-readable source inputs")
    return result


def publish_stream(steps: int, interval_s: float, pattern: str) -> None:
    source_a_url, source_a_topic = load_twin_runtime("source_a_twin.json", SOURCE_A_TOPIC)
    source_b_url, source_b_topic = load_twin_runtime("source_b_twin.json", SOURCE_B_TOPIC)
    source_c_url, source_c_topic = load_twin_runtime("source_c_twin.json", SOURCE_C_TOPIC)

    streams = [
        ("a", source_a_topic, build_event(source_a_url, source_a_topic)),
        ("b", source_b_topic, build_event(source_b_url, source_b_topic)),
        ("c", source_c_topic, build_event(source_c_url, source_c_topic)),
    ]
    input_ids = ensure_source_inputs(steps)

    for step in range(steps):
        for stream_name, topic, event in streams:
            state = state_for_stream(stream_name, step, pattern)
            signal = Signal(
                state=state,
                valence=round(math.sin(step * 0.19 + len(stream_name)) * 4.0, 3),
                score=int((step * 3 + ord(stream_name)) % 17),
                emb_inp=input_ids[(stream_name, step)],
            )
            print(
                f"step={step:03d} topic={topic} "
                f"input={input_ids[(stream_name, step)]} state={state}"
            )
            future = event.publish(signal)
            _ = future.get(timeout=60)
        time.sleep(interval_s)


def api_json(path: str, token: str | None = None, payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = token
    request = urllib.request.Request(
        f"{API_BASE_URL}{path}",
        data=data,
        headers=headers,
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def verify_persisted_state(timeout_s: float = 20.0) -> None:
    login = api_json(
        "/v1/auth/session/login",
        payload={"username": api_username(), "password": api_password()},
    )
    token = login["session_id"]
    source_a_id = load_twin_module_id("source_a_twin.json", SOURCE_A_ID)
    source_b_id = load_twin_module_id("source_b_twin.json", SOURCE_B_ID)
    source_c_id = load_twin_module_id("source_c_twin.json", SOURCE_C_ID)
    pag_id = load_twin_module_id("pag_twin.json", PAG_ID)
    expected_modules = [source_a_id, source_b_id, source_c_id, pag_id]
    deadline = time.monotonic() + timeout_s
    counts: dict[str, int] = {}

    while time.monotonic() < deadline:
        overview = api_json("/v1/runtime/overview", token=token)
        counts = {
            module["module_id"]: int(module["ess_count"])
            for module in overview.get("modules", [])
        }
        if all(counts.get(module_id, 0) > 1 for module_id in expected_modules):
            break
        time.sleep(0.5)

    missing = [module_id for module_id in expected_modules if counts.get(module_id, 0) <= 1]
    if missing:
        raise SystemExit(
            "stream publish completed, but persisted ESS did not advance for: "
            + ", ".join(missing)
            + f". observed counts: {counts}"
        )

    pag_space = api_json(
        f"/v1/state-space/{pag_id}?limit=500&include_related=true",
        token=token,
    )
    aggregate_edges = [
        edge for edge in pag_space.get("edges", []) if edge.get("relation") == "aggregate"
    ]
    if not pag_space.get("ess") or not aggregate_edges:
        raise SystemExit(
            "ESS persisted, but the PAG state-space API did not return its ESS-to-ESS M2M graph"
        )
    if not pag_space.get("source_inputs"):
        raise SystemExit(
            "ESS persisted, but the PAG state-space API did not resolve the source input tags"
        )

    print("\nAPI verification passed")
    for module_id in expected_modules:
        print(f"  {module_id}: {counts[module_id]} persisted ESS")
    print(
        f"  {pag_id}: {len(pag_space['ess'])} visible state-space nodes, "
        f"{len(aggregate_edges)} aggregate M2M edges, "
        f"{len(pag_space['source_inputs'])} human-readable inputs"
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Publish a deterministic 3-stream, 3x3-state dashboard test sequence."
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=120,
        help="Number of timesteps to publish for each of the three source twins.",
    )
    parser.add_argument(
        "--skip-api-verification",
        action="store_true",
        help="Do not verify persisted ESS counts and PAG M2M edges through the server API.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=0.25,
        help="Seconds to wait between timesteps.",
    )
    parser.add_argument(
        "--pattern",
        choices=["rich", "classic"],
        default="rich",
        help="State generator to use. 'rich' creates higher-variance continuous fields for a more active state-space graph.",
    )
    parser.add_argument(
        "--skip-runtime-check",
        action="store_true",
        help="Publish even if the dashboard split runtime does not appear to be running.",
    )
    parser.add_argument(
        "--skip-cortex-abstractions",
        action="store_true",
        help="Do not create the cortex ESS and abstraction graph fixture after streaming.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.skip_runtime_check:
        require_live_runtime()
    publish_stream(args.steps, args.interval, args.pattern)
    if not args.skip_api_verification:
        try:
            verify_persisted_state()
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as error:
            raise SystemExit(f"API verification failed: {error}") from error
    if not args.skip_cortex_abstractions:
        try:
            seed_cortex_abstractions()
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as error:
            raise SystemExit(f"cortex abstraction fixture failed: {error}") from error
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

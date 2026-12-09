import argparse
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from kafka import KafkaProducer

from config import api_password, api_username, kafka_url


DEMO_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = DEMO_ROOT / "configs" / "core_pp.json"
DEFAULT_API_URL = "http://127.0.0.1:2580/v1"

OP_ROTATE_180 = 101
OP_TRANSLATE_RIGHT_1 = 113
OP_REFLECT_HORIZONTAL = 120

CLUSTER_CENTERS = [
    [0.92, 0.34, 0.10, 0.22, 0.46, 0.18, 0.08, 0.24, 0.38],
    [0.12, 0.28, 0.88, 0.20, 0.48, 0.26, 0.76, 0.22, 0.10],
    [0.18, 0.76, 0.24, 0.82, 0.18, 0.58, 0.22, 0.70, 0.36],
]


def api_request(
    api_url: str,
    method: str,
    path: str,
    token: str | None = None,
    payload: dict | None = None,
):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = token
    request = urllib.request.Request(
        f"{api_url.rstrip('/')}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")
            return json.loads(body) if body else None
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8")
        raise RuntimeError(
            f"{method} {path} failed with {error.code}: {body or error.reason}"
        ) from error


def load_core_module_id() -> str:
    if not CONFIG_PATH.exists():
        raise RuntimeError("core_pp.json is missing; start the dashboard runtime first")
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        config = json.load(handle)
    return config.get("cortex", config)["module_id"]


# Every cluster point is bound to its cluster's operator, so states shared with a
# sequence program are always ambiguous. These cue states are bound to one
# sequence program only, which gives each sequence program a situation of its own.
SEQUENCE_CUE_CENTERS = {
    "sequence_abc": [0.70, 0.10, 0.70, 0.10, 0.90, 0.10, 0.70, 0.10, 0.70],
    "sequence_patterns": [0.10, 0.80, 0.10, 0.80, 0.20, 0.80, 0.10, 0.80, 0.10],
}
CUE_POINTS = 4


def point_state(
    center: list[float], skew_index: int, point_index: int, point_count: int
) -> list[float]:
    angle = (2.0 * math.pi * point_index) / point_count
    state = []
    for dimension, value in enumerate(center):
        radial = 0.105 * math.sin(angle * (1 + dimension % 3) + dimension * 0.61)
        depth = 0.055 * math.cos(angle * (2 + dimension % 2) - dimension * 0.37)
        skew = 0.025 * math.sin((skew_index + 1) * (point_index + dimension + 1))
        state.append(round(min(1.0, max(0.0, value + radial + depth + skew)), 4))
    return state


def cluster_state(cluster_index: int, point_index: int, point_count: int) -> list[float]:
    return point_state(CLUSTER_CENTERS[cluster_index], cluster_index, point_index, point_count)


def cue_state(label: str, point_index: int) -> list[float]:
    skew_index = len(CLUSTER_CENTERS) + list(SEQUENCE_CUE_CENTERS).index(label)
    return point_state(SEQUENCE_CUE_CENTERS[label], skew_index, point_index, CUE_POINTS)


def abstraction_key(value: dict) -> tuple:
    # The definition is left out on purpose: it is a provenance anchor picked from the
    # newest window, which moves as the cortex runs, so a re-run would not recognise its
    # own abstractions. Seeded abstractions are told apart by structure instead: an
    # operator with no pattern or sequence, a pattern of operators, or a sequence.
    # Abstractions the engine learns have both a pattern and a sequence, so never clash.
    return (
        int(value["operator"]),
        tuple(int(item) for item in value.get("pattern_id") or []),
        tuple(int(item) for item in value.get("sequence") or []),
    )


def wait_for_provenance_anchors(
    api_url: str,
    token: str,
    core_module_id: str,
    timeout_s: float = 20.0,
) -> tuple[list[int], dict]:
    deadline = time.monotonic() + timeout_s
    state_space: dict = {}
    while time.monotonic() < deadline:
        state_space = api_request(
            api_url,
            "GET",
            (
                f"/state-space/{urllib.parse.quote(core_module_id)}"
                "?limit=500&include_related=true&provenance_depth=6"
            ),
            token=token,
        )
        anchors = sorted(
            {
                int(edge["target_id"])
                for edge in state_space.get("edges", [])
                if edge.get("target_kind") == "ess"
                and edge.get("target_module_id") == core_module_id
                and edge.get("source_kind") == "ess"
                and edge.get("relation")
                in {
                    "sampled_from",
                    "selected_from",
                    "derived_from",
                    "definition_output",
                    "composed_from",
                }
            }
        )
        if anchors and state_space.get("source_inputs"):
            return anchors, state_space
        time.sleep(0.5)
    raise RuntimeError(
        "no provenance-linked cortex ESS became available. Confirm core-agent is "
        "running and the source stream includes human-readable input records."
    )


def trigger_and_verify_reasoning(
    api_url: str,
    token: str,
    core_module_id: str,
    sequence: dict,
    timeout_s: float = 20.0,
) -> list[dict]:
    existing = api_request(
        api_url,
        "GET",
        f"/reasoning/{urllib.parse.quote(core_module_id)}?limit=2000",
        token=token,
    )
    after_id = max(
        (int(event["id"]) for event in existing.get("events", [])),
        default=0,
    )
    signal = {
        "db_id": int(sequence["id"]),
        "instance_id": int(sequence["instance_id"]),
        "goal": None,
        "attention": None,
        "module_id": core_module_id,
        "valence": None,
        "score": None,
        "state": [],
        "context": None,
        "emb_input": None,
    }
    producer = KafkaProducer(bootstrap_servers=kafka_url())
    try:
        producer.send(
            f"{core_module_id}_reasoning495dj583",
            json.dumps(signal).encode("utf-8"),
        ).get(timeout=10)
        producer.flush(timeout=10)
    finally:
        producer.close(timeout=10)

    required = {
        "candidates_ranked",
        "abstraction_selected",
        "goal_pushed",
        "subgoal_pushed",
        "operator_started",
        "operator_completed",
        "goal_completed",
    }
    deadline = time.monotonic() + timeout_s
    events: list[dict] = []
    while time.monotonic() < deadline:
        response = api_request(
            api_url,
            "GET",
            (
                f"/reasoning/{urllib.parse.quote(core_module_id)}"
                f"?after_id={after_id}&limit=2000"
            ),
            token=token,
        )
        events = response.get("events", [])
        event_types = {event["event_type"] for event in events}
        operator_completions = sum(
            event["event_type"] == "operator_completed" for event in events
        )
        goal_completions = sum(
            event["event_type"] == "goal_completed" for event in events
        )
        if (
            required.issubset(event_types)
            and operator_completions >= 3
            and goal_completions >= 2
        ):
            return events
        time.sleep(0.25)

    observed = sorted({event["event_type"] for event in events})
    raise RuntimeError(
        "reasoning trace did not reach abstraction selection and goal creation; "
        f"observed events: {observed or ['none']}"
    )


def seed_cortex_abstractions(
    api_url: str = DEFAULT_API_URL,
    points_per_cluster: int = 12,
) -> dict:
    core_module_id = load_core_module_id()
    login = api_request(
        api_url,
        "POST",
        "/auth/session/login",
        payload={"username": api_username(), "password": api_password()},
    )
    token = login["session_id"]
    provenance_anchors, _ = wait_for_provenance_anchors(
        api_url, token, core_module_id
    )

    def anchor(position: int) -> int:
        return provenance_anchors[position % len(provenance_anchors)]

    current_ess = api_request(
        api_url,
        "GET",
        f"/ess/{urllib.parse.quote(core_module_id)}",
        token=token,
    ) or []
    # The cortex keeps making copies of attended states, so one fixture state can have
    # many ESS. The oldest is the one an earlier run created and bound; reuse it.
    ess_by_state: dict[tuple, dict] = {}
    for item in sorted(current_ess, key=lambda value: int(value["id"])):
        ess_by_state.setdefault(
            tuple(round(float(value), 4) for value in item.get("state", [])), item
        )

    def ensure_ess(state: list[float], valence: float, score: int, context: str) -> dict:
        state_key = tuple(state)
        ess = ess_by_state.get(state_key)
        if ess is None:
            ess = api_request(
                api_url,
                "POST",
                "/ess",
                token=token,
                payload={
                    "module_id": core_module_id,
                    "state": state,
                    "index": list(range(9)),
                    "valence": valence,
                    "score": score,
                    "embedding_input": None,
                    "aggregate_id": [],
                    "aggregate_module_id": [],
                    "context": context,
                },
            )
            ess_by_state[state_key] = ess
        return ess

    ess_clusters: list[list[dict]] = []
    for cluster_index in range(len(CLUSTER_CENTERS)):
        cluster = []
        for point_index in range(points_per_cluster):
            cluster.append(
                ensure_ess(
                    cluster_state(cluster_index, point_index, points_per_cluster),
                    round((cluster_index - 1) * 2.5 + 0.4 + point_index * 0.12, 3),
                    5 + cluster_index * 7 + point_index,
                    f"dashboard_fixture:cluster_{cluster_index}:point_{point_index}",
                )
            )
        ess_clusters.append(cluster)

    sequence_cues: dict[str, list[dict]] = {
        label: [
            ensure_ess(
                cue_state(label, point_index),
                2.0,
                30 + point_index,
                f"dashboard_fixture:{label}_cue:point_{point_index}",
            )
            for point_index in range(CUE_POINTS)
        ]
        for label in SEQUENCE_CUE_CENTERS
    }

    existing = api_request(
        api_url,
        "GET",
        f"/abstraction/{urllib.parse.quote(core_module_id)}",
        token=token,
    ) or []
    abstraction_by_key: dict[tuple, dict] = {}
    for item in sorted(existing, key=lambda value: int(value["id"])):
        abstraction_by_key.setdefault(abstraction_key(item), item)
    abstractions: dict[str, dict] = {}
    created_abstractions: list[str] = []

    def create_or_reuse(
        label: str,
        definition: int,
        operator: int,
        *,
        pattern_ids: list[int] | None = None,
        sequence: list[int] | None = None,
        score: int,
        valence: float,
    ) -> dict:
        pattern_ids = pattern_ids or []
        sequence = sequence or []
        key = (operator, tuple(pattern_ids), tuple(sequence))
        abstraction = abstraction_by_key.get(key)
        if abstraction is None:
            abstraction = api_request(
                api_url,
                "POST",
                "/abstraction",
                token=token,
                payload={
                    "module_id": core_module_id,
                    "definition": definition,
                    "operator": operator,
                    "input": [],
                    "pattern_id": pattern_ids,
                    "pattern_pos": [],
                    "sequence": sequence,
                    "score": score,
                    "valence": valence,
                },
            )
            abstraction_by_key[key] = abstraction
            created_abstractions.append(label)
        abstractions[label] = abstraction
        return abstraction

    op_a = create_or_reuse(
        "rotate_180",
        anchor(1),
        OP_ROTATE_180,
        score=28,
        valence=3.2,
    )
    op_b = create_or_reuse(
        "translate_right",
        anchor(2),
        OP_TRANSLATE_RIGHT_1,
        score=34,
        valence=2.6,
    )
    op_c = create_or_reuse(
        "reflect_horizontal",
        anchor(3),
        OP_REFLECT_HORIZONTAL,
        score=31,
        valence=3.8,
    )

    pattern_ab = create_or_reuse(
        "pattern_ab",
        anchor(4),
        -1,
        pattern_ids=[op_a["id"], op_b["id"]],
        score=46,
        valence=4.4,
    )
    pattern_bc = create_or_reuse(
        "pattern_bc",
        anchor(5),
        -1,
        pattern_ids=[op_b["id"], op_c["id"]],
        score=43,
        valence=4.1,
    )
    pattern_ca = create_or_reuse(
        "pattern_ca",
        anchor(6),
        -1,
        pattern_ids=[op_c["id"], op_a["id"]],
        score=41,
        valence=3.9,
    )

    sequence_abc = create_or_reuse(
        "sequence_abc",
        anchor(0),
        -1,
        sequence=[op_a["id"], op_b["id"], op_c["id"]],
        score=82,
        valence=6.0,
    )
    sequence_patterns = create_or_reuse(
        "sequence_patterns",
        anchor(4),
        -1,
        sequence=[pattern_ab["id"], pattern_bc["id"], pattern_ca["id"]],
        score=55,
        valence=6.8,
    )

    state_space = api_request(
        api_url,
        "GET",
        f"/state-space/{urllib.parse.quote(core_module_id)}?limit=500&include_related=true&provenance_depth=6",
        token=token,
    )
    existing_bindings = {
        (int(edge["source_id"]), int(edge["target_id"]))
        for edge in state_space.get("edges", [])
        if edge.get("relation") == "abstraction-ess"
    }

    attention_sequences = api_request(
        api_url,
        "GET",
        f"/sequence/{urllib.parse.quote(core_module_id)}",
        token=token,
    ) or []
    if not attention_sequences:
        raise RuntimeError("no cortex attention sequence is available for reasoning")
    # Trigger through an attention ESS that an earlier run already bound to
    # sequence_abc. Binding the newest one on every run would tie more and more live
    # states to sequence_abc and make them ambiguous for the scenario driver.
    already_bound = [
        item
        for item in attention_sequences
        if (sequence_abc["id"], int(item["instance_id"])) in existing_bindings
    ]
    reasoning_sequence = max(
        already_bound or attention_sequences,
        key=lambda item: int(item["id"]),
    )
    reasoning_attention_ess_id = int(reasoning_sequence["instance_id"])

    binding_plan: dict[int, set[int]] = {
        op_a["id"]: {item["id"] for item in ess_clusters[0]},
        op_b["id"]: {item["id"] for item in ess_clusters[1]},
        op_c["id"]: {item["id"] for item in ess_clusters[2]},
        pattern_ab["id"]: {
            ess_clusters[cluster][index]["id"]
            for cluster in (0, 1)
            for index in range(0, points_per_cluster, 3)
        },
        pattern_bc["id"]: {
            ess_clusters[cluster][index]["id"]
            for cluster in (1, 2)
            for index in range(0, points_per_cluster, 3)
        },
        pattern_ca["id"]: {
            ess_clusters[cluster][index]["id"]
            for cluster in (2, 0)
            for index in range(0, points_per_cluster, 3)
        },
        sequence_abc["id"]: {
            ess_clusters[cluster][index]["id"]
            for cluster in range(3)
            for index in range(2, points_per_cluster, 4)
        },
        sequence_patterns["id"]: {
            ess_clusters[cluster][points_per_cluster // 2]["id"] for cluster in range(3)
        },
    }
    binding_plan[sequence_abc["id"]].update(item["id"] for item in sequence_cues["sequence_abc"])
    binding_plan[sequence_patterns["id"]].update(
        item["id"] for item in sequence_cues["sequence_patterns"]
    )
    # Definition ESS are live, provenance-linked cortex states. Bind each abstraction
    # to its own stored definition (never to a freshly recomputed anchor, which moves
    # between runs). sequence_abc's definition stays exclusive to sequence_abc.
    sequence_abc_definition = int(sequence_abc["definition"])
    for abstraction in abstractions.values():
        definition = int(abstraction["definition"])
        if definition != sequence_abc_definition or abstraction is sequence_abc:
            binding_plan[abstraction["id"]].add(definition)
    # Bind and trigger against the same concrete attention ESS so the trigger
    # reliably selects sequence_abc.
    binding_plan[sequence_abc["id"]].add(reasoning_attention_ess_id)

    created_bindings = 0
    for abstraction_id, ess_ids in binding_plan.items():
        for ess_id in sorted(ess_ids):
            if (abstraction_id, ess_id) in existing_bindings:
                continue
            api_request(
                api_url,
                "POST",
                f"/abstraction/{urllib.parse.quote(core_module_id)}/{abstraction_id}/ess/{ess_id}",
                token=token,
            )
            created_bindings += 1

    state_space = api_request(
        api_url,
        "GET",
        f"/state-space/{urllib.parse.quote(core_module_id)}?limit=500&include_related=true&provenance_depth=6",
        token=token,
    )
    abstraction_edges = [
        edge for edge in state_space.get("edges", []) if edge.get("relation") == "abstraction-ess"
    ]
    if len(state_space.get("abstractions", [])) < len(abstractions) or not abstraction_edges:
        raise RuntimeError("cortex abstraction state-space verification failed")
    if not state_space.get("source_inputs"):
        raise RuntimeError("cortex provenance did not resolve any source input records")

    reasoning_events = trigger_and_verify_reasoning(
        api_url,
        token,
        core_module_id,
        reasoning_sequence,
    )

    result = {
        "module_id": core_module_id,
        "ess_count": len(state_space.get("ess", [])),
        "abstraction_count": len(state_space.get("abstractions", [])),
        "binding_count": len(abstraction_edges),
        "created_abstractions": created_abstractions,
        "created_bindings": created_bindings,
        "provenance_anchor_count": len(provenance_anchors),
        "source_input_count": len(state_space.get("source_inputs", [])),
        "reasoning_event_count": len(reasoning_events),
        "reasoning_event_types": list(
            dict.fromkeys(event["event_type"] for event in reasoning_events)
        ),
    }
    print("\ncortex abstraction fixture ready")
    print(f"  module: {result['module_id']}")
    print(f"  cortex ESS: {result['ess_count']}")
    print(f"  abstractions: {result['abstraction_count']}")
    print(
        "  abstractions created this run: "
        + (", ".join(created_abstractions) or "none (all reused)")
    )
    print(f"  abstraction-to-ESS edges: {result['binding_count']} ({created_bindings} new)")
    print(f"  provenance-linked definitions: {result['provenance_anchor_count']}")
    print(f"  visible human source inputs: {result['source_input_count']}")
    print(
        "  reasoning trace: "
        + " -> ".join(result["reasoning_event_types"])
    )
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Seed a deterministic cortex abstraction graph through the ECA API."
    )
    parser.add_argument(
        "--api-url",
        default=os.getenv("DASHRT_API_URL", DEFAULT_API_URL),
        help="ECA API root, including /v1.",
    )
    parser.add_argument(
        "--points-per-cluster",
        type=int,
        default=12,
        choices=range(8, 25),
        metavar="8..24",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    seed_cortex_abstractions(args.api_url, args.points_per_cluster)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

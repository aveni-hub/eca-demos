"""Drive the dashboard demo through a curriculum of situations.

Each phase puts the three source twins into a situation the cortex already
recognises for one abstraction program, so exploration selects and runs that
program. The cortex recognises a situation when the current source states
exactly equal cortex ESS bound to an abstraction, so the states for a phase are
read from those bindings: only states that resolve to a single abstraction are
used, which keeps the situation unambiguous. An optional final phase feeds
states the cortex has never seen, to show what it does with novel input.

The cortex reasons once per new PAG state and then waits (the agent's idle
guard), so each published round normally produces one run. A run that finds
nothing to do ends the reasoning chain, so if a phase has selected nothing after
a few seconds the driver sends one trigger, the same way
seed_cortex_abstractions.py does.

Run it after the stack is up and the cortex has abstractions:

    bash run_local_stack.sh
    python run_demo.py --steps 40 --interval 0.25
    python scenario_driver.py
"""

import argparse
import collections
import json
import random
import sys
import time
import urllib.parse
from pathlib import Path

try:
    import psycopg
except ModuleNotFoundError as exc:
    raise SystemExit(
        "missing Python package 'psycopg'. Install it with `pip install \"psycopg[binary]\"`."
    ) from exc

from kafka import KafkaProducer

from config import api_password, api_username, db_url, kafka_url
from producer import (
    Signal,
    build_event,
    load_twin_runtime,
    require_live_runtime,
)
from seed_cortex_abstractions import DEFAULT_API_URL, api_request, load_core_module_id

CONFIG_DIR = Path(__file__).resolve().parent / "configs"
SOURCES = ("a", "b", "c")


class Api:
    def __init__(self, api_url: str):
        self.url = api_url
        self.token = api_request(
            api_url,
            "POST",
            "/auth/session/login",
            payload={"username": api_username(), "password": api_password()},
        )["session_id"]

    def get(self, path: str):
        return api_request(self.url, "GET", path, token=self.token)


def source_shape() -> int:
    twin = json.loads((CONFIG_DIR / "source_a_twin.json").read_text())["twin"]
    size = 1
    for dimension in twin["shape"]:
        size *= int(dimension)
    return size


def runnable(abstraction: dict) -> bool:
    return abstraction["operator"] != -1 or bool(abstraction["sequence"])


def describe(abstraction: dict) -> str:
    if abstraction["operator"] != -1:
        return f"operator {abstraction['operator']}"
    return "sequence " + "->".join(str(item) for item in abstraction["sequence"])


def exclusive_situations(core: str, width: int) -> dict[int, list[list[float]]]:
    """Map each abstraction to states that resolve to it and nothing else.

    The cortex pools the bindings of every cortex ESS with an identical state
    (equivalent-state binding), so a state is only unambiguous when all bound ESS
    sharing it point at the same single abstraction. Read from Postgres because
    the state-space API only returns bindings for the newest ESS, so older
    bindings such as the seeded ones drop out of it.
    """
    m2m = f"{core}_abs_to_{core}"
    with psycopg.connect(db_url()) as conn:
        rows = conn.execute(
            f'SELECT MIN(m.source_id), MIN(e.id), e.state FROM "{m2m}" m '
            f'JOIN "{core}" e ON e.id = m.target_id '
            "GROUP BY e.state HAVING COUNT(DISTINCT m.source_id) = 1 "
            "ORDER BY MIN(m.source_id), MIN(e.id)"
        ).fetchall()
    situations: dict[int, list[list[float]]] = collections.defaultdict(list)
    for abstraction_id, _ess_id, raw_state in rows:
        # The ESS table stores the state as JSON text.
        state = json.loads(raw_state) if isinstance(raw_state, str) else raw_state
        if state is not None and len(state) == width:
            situations[int(abstraction_id)].append([float(value) for value in state])
    return situations


def latest_event_id(core: str) -> int:
    with psycopg.connect(db_url()) as conn:
        row = conn.execute(f'SELECT COALESCE(MAX(id), 0) FROM "{core}_reasoning_event"').fetchone()
    return int(row[0])


def trigger_reasoning(api: Api, core: str) -> None:
    sequences = api.get(f"/sequence/{urllib.parse.quote(core)}") or []
    if not sequences:
        raise SystemExit("the cortex has no attention sequence yet; run run_demo.py first")
    sequence = max(sequences, key=lambda item: int(item["id"]))
    signal = {
        "db_id": int(sequence["id"]),
        "instance_id": int(sequence["instance_id"]),
        "goal": None,
        "attention": None,
        "module_id": core,
        "valence": None,
        "score": None,
        "state": [],
        "context": None,
        "emb_input": None,
    }
    producer = KafkaProducer(bootstrap_servers=kafka_url())
    try:
        producer.send(f"{core}_reasoning495dj583", json.dumps(signal).encode()).get(timeout=10)
        producer.flush(timeout=10)
    finally:
        producer.close(timeout=10)


def fetch_events(api: Api, core: str, after_id: int) -> list[dict]:
    response = api.get(
        f"/reasoning/{urllib.parse.quote(core)}?after_id={after_id}&limit=2000"
    )
    return response.get("events", [])


def run_phase(
    api: Api,
    core: str,
    events_by_source: dict,
    states: list[list[float]],
    rounds: int,
    interval: float,
    kick_after: float,
    settle: float,
    timeout: float,
) -> dict:
    after_id = latest_event_id(core)
    abstractions_before = {item["id"] for item in api.get(f"/abstraction/{urllib.parse.quote(core)}")}
    started = time.monotonic()
    kicked = False
    events: list[dict] = []

    # Each round gives every source a state from the situation. Rotating which
    # state each source gets makes every round a distinct PAG state.
    for round_index in range(rounds):
        for offset, source in enumerate(SOURCES):
            state = states[(round_index * len(SOURCES) + offset) % len(states)]
            events_by_source[source].publish(Signal(state=state, valence=1.0, score=1)).get(timeout=30)
        time.sleep(interval)

    last_change = time.monotonic()
    while time.monotonic() - started < timeout:
        new = fetch_events(api, core, events[-1]["id"] if events else after_id)
        if new:
            events.extend(new)
            last_change = time.monotonic()
        elif events and time.monotonic() - last_change >= settle:
            break
        # A run that finds nothing to do ends the reasoning chain, so new PAG
        # states stop starting runs. One trigger restarts it.
        no_selection = not any(event["event_type"] == "abstraction_selected" for event in events)
        if no_selection and not kicked and time.monotonic() - started >= kick_after:
            trigger_reasoning(api, core)
            kicked = True
            last_change = time.monotonic()
        time.sleep(0.25)

    selected = collections.Counter(
        event["abstraction_id"] for event in events if event["event_type"] == "abstraction_selected"
    )
    created = sorted(
        {item["id"] for item in api.get(f"/abstraction/{urllib.parse.quote(core)}")} - abstractions_before
    )
    count = lambda kind: sum(event["event_type"] == kind for event in events)
    return {
        "selected": dict(selected),
        "runs": count("exploration_started"),
        "operators_completed": count("operator_completed"),
        "operators_failed": count("operator_failed"),
        "goals_completed": count("goal_completed"),
        "goals_failed": count("goal_failed"),
        "abstractions_created": created,
        "kicked": kicked,
        "seconds": round(time.monotonic() - started, 1),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--rounds", type=int, default=3, help="PAG states published per phase (default 3)")
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between rounds (default 1)")
    parser.add_argument("--cycles", type=int, default=1, help="times to go through every program (default 1)")
    parser.add_argument("--no-novel", action="store_true", help="skip the final phase of never-seen states")
    parser.add_argument("--kick-after", type=float, default=6.0, help="seconds without a run before sending a trigger")
    parser.add_argument("--settle", type=float, default=4.0, help="quiet seconds that end a phase")
    parser.add_argument("--phase-timeout", type=float, default=90.0, help="upper bound on one phase")
    parser.add_argument("--report", type=Path, help="also write the results as JSON to this path")
    parser.add_argument("--api-url", default=DEFAULT_API_URL)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    require_live_runtime()
    api = Api(args.api_url)
    core = load_core_module_id()
    width = source_shape()

    abstractions = {item["id"]: item for item in api.get(f"/abstraction/{urllib.parse.quote(core)}") or []}
    if not abstractions:
        raise SystemExit("the cortex has no abstractions; run run_demo.py (which seeds them) first")
    situations = exclusive_situations(core, width)
    programs = [
        abstraction_id
        for abstraction_id in sorted(abstractions)
        if runnable(abstractions[abstraction_id]) and situations.get(abstraction_id)
    ]
    skipped = sorted(set(abstractions) - set(programs))
    if not programs:
        raise SystemExit("no runnable abstraction has an unambiguous situation (an ESS bound only to it)")

    print(f"cortex {core}: {len(abstractions)} abstractions, {len(programs)} with a situation to drive")
    for abstraction_id in skipped:
        abstraction = abstractions[abstraction_id]
        reason = "not a runnable program" if not runnable(abstraction) else "no ESS bound only to it"
        print(f"  skipping abstraction {abstraction_id} ({describe(abstraction)}): {reason}")

    events_by_source = {
        source: build_event(*load_twin_runtime(f"source_{source}_twin.json", "")) for source in SOURCES
    }
    phases: list[tuple[str, int | None, list[list[float]]]] = []
    for _ in range(args.cycles):
        for abstraction_id in programs:
            label = f"abstraction {abstraction_id} ({describe(abstractions[abstraction_id])})"
            phases.append((label, abstraction_id, situations[abstraction_id]))
    if not args.no_novel:
        generator = random.Random(7)
        novel = [[round(generator.random(), 4) for _ in range(width)] for _ in range(6)]
        phases.append(("novel states", None, novel))

    results = []
    for number, (label, target, states) in enumerate(phases, start=1):
        print(f"\nphase {number}/{len(phases)}: {label}")
        outcome = run_phase(
            api, core, events_by_source, states,
            args.rounds, args.interval, args.kick_after, args.settle, args.phase_timeout,
        )
        top = max(outcome["selected"], key=outcome["selected"].get) if outcome["selected"] else None
        outcome.update({"phase": label, "target": target, "top_selected": top})
        outcome["matched"] = None if target is None else top == target
        results.append(outcome)
        selected = ", ".join(f"{key}x{value}" for key, value in sorted(outcome["selected"].items(), key=lambda kv: str(kv[0])))
        print(
            f"  runs {outcome['runs']}  selected [{selected or 'none'}]  "
            f"goals completed {outcome['goals_completed']} failed {outcome['goals_failed']}  "
            f"operators ok {outcome['operators_completed']} failed {outcome['operators_failed']}"
            + (f"  new abstractions {outcome['abstractions_created']}" if outcome["abstractions_created"] else "")
            + ("  (sent a trigger)" if outcome["kicked"] else "")
        )
        if target is not None:
            print("  matched the situation's program" if outcome["matched"] else f"  MISMATCH: most selected was {top}")

    stack = api.get(f"/goal/{urllib.parse.quote(core)}/stack") or []
    program_phases = [result for result in results if result["target"] is not None]
    matched = sum(bool(result["matched"]) for result in program_phases)
    distinct = {result["top_selected"] for result in program_phases if result["matched"]}
    print("\nsummary")
    print(f"  program phases matched: {matched}/{len(program_phases)}")
    print(f"  distinct programs run: {len(distinct)}")
    print(f"  goals left on the stack: {len(stack)}")
    if args.report:
        args.report.write_text(json.dumps({"core": core, "phases": results, "goal_stack": len(stack)}, indent=2))
        print(f"  report written to {args.report}")

    ok = matched == len(program_phases) and not stack
    print("  result: " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

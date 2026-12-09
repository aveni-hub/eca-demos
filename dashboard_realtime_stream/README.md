# Dashboard Realtime Stream Demo

This lane is a dashboard-first runtime demo for `eca_demos`.

It brings up:

- three `3x3` source twins
- one PAG twin aggregating all three
- one cortex config exposed through the server
- the cortex agent and reasoning loops

Then it streams a deterministic `120`-step state sequence so the dashboard can show:

- live twin selection in the side panel
- changing ESS vectors in the graph
- realtime stream history updating as new ESS arrive
- a PCA-projected 3D semantic state-space for the selected twin
- the PAG's persisted ESS-to-ESS M2M links back to its three source twins
- a cortex abstraction cluster and abstraction-to-ESS graph
- live reasoning events highlighted through the abstraction graph
- recursive provenance from abstraction definitions to PAG ESS, source-twin ESS, and human-readable source inputs

## Story

Each source twin emits a `3x3` numeric state:

- by default, a richer continuous field with moving hotspots and oscillation for a more active state-space graph
- optionally, the old one-hot pattern if you want a simpler baseline

Every source state also references a stored, human-readable observation such as a district condition, transit condition, or warehouse condition. The text is source metadata; the numeric vector is deliberately not presented as its embedding. This lets the dashboard show what was observed without pretending that an abstract program has a direct natural-language meaning.

The PAG twin aggregates those three streams, and the server exposes the corresponding cortex config so the dashboard can visualize the full lane:

`source_a + source_b + source_c -> pag -> cortex`

The seeded abstractions use provenance-linked cortex ESS as their definitions. In the dashboard, selecting an abstraction therefore exposes its program structure and the source observations reachable through its definition lineage.

## Files

- `config.py`: generates all demo config files using local or remote service env vars
- `create_topics.py`: broker-agnostic Kafka topic creator
- `create-topics.sh`: thin shell wrapper around `create_topics.py`
- `producer.py`: publishes `120` timesteps across the three source topics
- `seed_cortex_abstractions.py`: creates a deterministic cortex ESS cloud and abstractions whose definitions are live, provenance-linked cortex ESS
- `run_demo.py`: thin wrapper around `producer.py`
- `scenario_driver.py`: drives the cortex through situations that each select a different abstraction program, and reports what ran
- `run_split_demo.sh`: starts the four twins plus the server with local binaries
- `stop_split_demo.sh`: stops the processes started by `run_split_demo.sh`
- `configs/`: generated twin, cortex, mono, and server configs

## Smoothest Path

For the dashboard demo, local services are the recommended path.

Start local Postgres, Kafka, Qdrant, then the twins and server:

```bash
cd /Users/ogbanugot/Workspace/aveni/eca_demos/dashboard_realtime_stream
bash run_local_stack.sh
```

This also starts the dashboard on `http://127.0.0.1:3100/dashboard`, or reuses it if it is already running. Set `DASHRT_DASHBOARD_PORT` before launch to choose another port.

If Docker Hub is flaky, you can pre-pull with retries:

```bash
cd /Users/ogbanugot/Workspace/aveni/eca_demos/dashboard_realtime_stream
bash pull_local_deps.sh
```

Log into the dashboard or Swagger with the generated server credentials:

```text
username: dashrt_demo@email.com
password: dashrt_admin
```

Then start the stream:

```bash
cd /Users/ogbanugot/Workspace/aveni/eca_demos/dashboard_realtime_stream
python run_demo.py --steps 120 --interval 0.25
```

The producer finishes by checking the API. A healthy run prints persisted ESS counts for all four twins plus the PAG state-space node and M2M edge counts. It also requires a terminal reasoning trace: abstraction selection, root goal, subgoal, three completed operators, and completion of both goals. Treat that message as the demo's ingest and reasoning verification; use `--skip-api-verification` only when intentionally testing Kafka without the server.

The default run then creates `36` cortex ESS arranged into three numeric clusters, three transform abstractions, three pattern abstractions, and two sequence abstractions. It binds them through the abstraction-to-ESS M2M API and verifies the graph response. Select the cortex twin in the dashboard, then switch between `abstraction cluster` and `abstraction graph`.

To create or repair only the cortex abstraction fixture without replaying the source stream:

```bash
cd /Users/ogbanugot/Workspace/aveni/eca_demos/dashboard_realtime_stream
python seed_cortex_abstractions.py
```

It is safe to re-run at any time, including after reasoning has learned new abstractions. It reuses the fixture abstractions, ESS and bindings it created before, adds only what is missing, and prints what it created.

To verify the websocket path independently, including live ESS events and runtime count pushes:

```bash
cd /Users/ogbanugot/Workspace/aveni/eca_demos/dashboard_realtime_stream
node verify_realtime.mjs
```

To watch the cortex run different abstraction programs, drive it through a curriculum of situations after `run_demo.py` has finished:

```bash
cd /Users/ogbanugot/Workspace/aveni/eca_demos/dashboard_realtime_stream
python scenario_driver.py            # one pass through every drivable program
python scenario_driver.py --cycles 3 # repeat the pass three times
```

Each phase sets the three source twins to states the cortex already binds to one program (read from the abstraction-to-ESS bindings), so exploration selects and runs that program; a final phase feeds never-seen states. It prints what was selected, which goals completed or failed and any new abstractions, and exits non-zero if a phase ran the wrong program or a goal is left on the stack. It needs `psycopg` (`pip install "psycopg[binary]"`) because older bindings are not returned by the state-space API. Programs whose bound states are shared with another abstraction are skipped and listed.

The cortex reasons once per new PAG state and then waits for the next one, so it is quiet between phases.

The seed gives each sequence program a few cue states bound only to it, so `sequence_abc` runs as a goal, a sub-goal and three operator stages. `sequence_patterns` is expected to fail: its stages are pattern abstractions with no operator to execute, so the sub-goal and its parent are marked failed. A failed run ends the reasoning chain, and the driver restarts it with one trigger in the next phase.

If you want the older simpler one-hot motion instead:

```bash
cd /Users/ogbanugot/Workspace/aveni/eca_demos/dashboard_realtime_stream
python run_demo.py --steps 120 --interval 0.25 --pattern classic
```

To stop the background processes and local deps:

```bash
cd /Users/ogbanugot/Workspace/aveni/eca_demos/dashboard_realtime_stream
bash stop_local_stack.sh
```

## Remote Path

If you still want to use shared remote services, export them first:

```bash
export DB_URL="postgres://postgres:postgrespw@ec2-18-224-246-14.us-east-2.compute.amazonaws.com:5432"
export KAFKA_URL="ec2-18-224-246-14.us-east-2.compute.amazonaws.com:9092"
export VSE_URL="http://ec2-18-224-246-14.us-east-2.compute.amazonaws.com:6334"
export LICENSE_PATH="/Users/ogbanugot/Workspace/aveni/eca_demos/smart_iot/license.lic"
```

Make sure your Python env has the helper dependencies:

```bash
pip install -e /Users/ogbanugot/Workspace/aveni/avenieca-python
pip install kafka-python
```

Start the runtime:

```bash
cd /Users/ogbanugot/Workspace/aveni/eca_demos/dashboard_realtime_stream
bash run_split_demo.sh
```

## Manual Path

Generate the configs:

```bash
cd /Users/ogbanugot/Workspace/aveni
python eca_demos/dashboard_realtime_stream/config.py
```

Create the topics:

```bash
bash eca_demos/dashboard_realtime_stream/create-topics.sh localhost:9092
```

Start the four twins, cortex agent, cortex reasoning loop, and server in separate terminals:

```bash
cd /Users/ogbanugot/Workspace/aveni/avenieca
export LIBRARY_PATH=/opt/homebrew/opt/openblas/lib:${LIBRARY_PATH}
./target/release/avenieca twin --config ../eca_demos/dashboard_realtime_stream/configs/source_a_twin.json
```

```bash
cd /Users/ogbanugot/Workspace/aveni/avenieca
export LIBRARY_PATH=/opt/homebrew/opt/openblas/lib:${LIBRARY_PATH}
./target/release/avenieca twin --config ../eca_demos/dashboard_realtime_stream/configs/source_b_twin.json
```

```bash
cd /Users/ogbanugot/Workspace/aveni/avenieca
export LIBRARY_PATH=/opt/homebrew/opt/openblas/lib:${LIBRARY_PATH}
./target/release/avenieca twin --config ../eca_demos/dashboard_realtime_stream/configs/source_c_twin.json
```

```bash
cd /Users/ogbanugot/Workspace/aveni/avenieca
export LIBRARY_PATH=/opt/homebrew/opt/openblas/lib:${LIBRARY_PATH}
./target/release/avenieca twin --config ../eca_demos/dashboard_realtime_stream/configs/pag_twin.json
```

```bash
cd /Users/ogbanugot/Workspace/aveni/avenieca
export LIBRARY_PATH=/opt/homebrew/opt/openblas/lib:${LIBRARY_PATH}
./target/release/avenieca core-agent --config ../eca_demos/dashboard_realtime_stream/configs/core_pp.json
```

```bash
cd /Users/ogbanugot/Workspace/aveni/avenieca
export LIBRARY_PATH=/opt/homebrew/opt/openblas/lib:${LIBRARY_PATH}
./target/release/avenieca core-reasoning --config ../eca_demos/dashboard_realtime_stream/configs/core_pp.json
```

```bash
cd /Users/ogbanugot/Workspace/aveni/avenieca
export LIBRARY_PATH=/opt/homebrew/opt/openblas/lib:${LIBRARY_PATH}
./target/release/server --config ../eca_demos/dashboard_realtime_stream/configs/server.json
```

Start the stream from one more terminal:

```bash
cd /Users/ogbanugot/Workspace/aveni/eca_demos/dashboard_realtime_stream
python run_demo.py --steps 120 --interval 0.25
```

## What To Look For In The Dashboard

- the left twin panel should show all three sources, the PAG, and the cortex module
- selecting a twin should open its ESS cluster by default
- selecting the PAG should enable `ESS graph`, with source ESS color-coded and linked to aggregate ESS using persisted M2M rows
- twins with abstractions should enable abstraction cluster and abstraction-to-ESS graph modes
- selecting an abstraction should show its definition, operator or sequence program, and source observations reached through provenance
- the reasoning trace should highlight selection, root goal, subgoal, each operator stage, and goal completion in realtime
- clicking a node should move its full details into the inspector; long vectors are expandable rather than dumped into the twin list
- switch from `orbit` to `box select`, drag over points, and inspect the calculated centroid
- use the time presets, custom bounds, and result limit to slice the state-space
- the stream panel should append new ESS updates as the publisher runs

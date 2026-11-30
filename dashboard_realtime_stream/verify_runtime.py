import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from config import api_password, api_username


API_BASE_URL = "http://127.0.0.1:2580"
CONFIG_DIR = Path(__file__).resolve().parent / "configs"


def api_json(path: str, token: str | None = None, payload: dict | None = None) -> dict:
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


def load_module_id(config_name: str) -> str:
    with (CONFIG_DIR / config_name).open(encoding="utf-8") as handle:
        payload = json.load(handle)
    if "twin" in payload:
        return payload["twin"]["module_id"]
    return payload["server"]["cortex_config"]["module_id"]


def main() -> int:
    expected = {
        load_module_id("source_a_twin.json"),
        load_module_id("source_b_twin.json"),
        load_module_id("source_c_twin.json"),
        load_module_id("pag_twin.json"),
        load_module_id("server.json"),
    }
    deadline = time.monotonic() + 20
    observed: set[str] = set()
    last_error: Exception | None = None

    while time.monotonic() < deadline:
        try:
            login = api_json(
                "/v1/auth/session/login",
                payload={"username": api_username(), "password": api_password()},
            )
            overview = api_json("/v1/runtime/overview", token=login["session_id"])
            modules = overview.get("modules", [])
            observed = {module["module_id"] for module in modules}
            if expected <= observed:
                print("runtime overview is ready")
                for module in modules:
                    print(
                        f"  {module['module_id']}: "
                        f"{module.get('ess_count', 0)} ESS, "
                        f"{module.get('abstraction_count', 0)} abstractions"
                    )
                return 0
        except (OSError, KeyError, ValueError, urllib.error.URLError) as exc:
            last_error = exc
        time.sleep(0.5)

    missing = sorted(expected - observed)
    detail = f"; last API error: {last_error}" if last_error else ""
    raise SystemExit(
        "runtime overview did not expose the configured twins; "
        f"missing: {', '.join(missing) or 'none'}{detail}"
    )


if __name__ == "__main__":
    raise SystemExit(main())

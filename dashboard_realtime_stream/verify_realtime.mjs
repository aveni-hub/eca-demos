import { spawn } from "node:child_process";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";


const ROOT = dirname(fileURLToPath(import.meta.url));
const API_BASE_URL = "http://127.0.0.1:2580";
const require = createRequire(join(ROOT, "../../eca-dashboard/package.json"));
const WebSocket = require("ws");


async function readTwin(name) {
  const text = await readFile(join(ROOT, "configs", `${name}.json`), "utf8");
  return JSON.parse(text).twin;
}


async function apiJson(path, token, init = {}) {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: token } : {}),
      ...init.headers,
    },
  });
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(`${path} returned ${response.status}: ${JSON.stringify(payload)}`);
  }
  return payload;
}


async function publishOneStep() {
  await new Promise((resolve, reject) => {
    const child = spawn(
      process.env.PYTHON_BIN || "python",
      [
        "run_demo.py",
        "--steps",
        "1",
        "--interval",
        "0",
        "--skip-api-verification",
        "--skip-cortex-abstractions",
      ],
      { cwd: ROOT, stdio: "inherit" },
    );
    child.once("error", reject);
    child.once("exit", (code) => {
      if (code === 0) resolve();
      else reject(new Error(`one-step producer exited with status ${code}`));
    });
  });
}


async function messageText(data) {
  if (typeof data === "string") return data;
  if (data instanceof Blob) return data.text();
  if (data instanceof ArrayBuffer) return Buffer.from(data).toString("utf8");
  if (ArrayBuffer.isView(data)) {
    return Buffer.from(data.buffer, data.byteOffset, data.byteLength).toString("utf8");
  }
  return String(data);
}


async function main() {
  const sourceTwins = await Promise.all([
    readTwin("source_a_twin"),
    readTwin("source_b_twin"),
    readTwin("source_c_twin"),
  ]);
  const login = await apiJson("/v1/auth/session/login", null, {
    method: "POST",
    body: JSON.stringify({
      username: process.env.API_USERNAME || "dashrt_demo@email.com",
      password: process.env.API_PASSWORD || "dashrt_admin",
    }),
  });
  const before = await apiJson("/v1/runtime/overview", login.session_id);
  const beforeByDataModule = new Map(
    before.modules.map((module) => [module.data_module_id, module]),
  );
  const expectedIds = new Set(sourceTwins.map((twin) => twin.module_id));
  const receivedIds = new Set();
  let runtimeAdvanced = false;
  const wsUrl = new URL(API_BASE_URL.replace(/^http/, "ws"));
  wsUrl.pathname = "/v1/ws";
  wsUrl.searchParams.set("token", login.session_id);
  const socket = new WebSocket(wsUrl);

  const completed = new Promise((resolve, reject) => {
    const timeout = setTimeout(() => {
      reject(
        new Error(
          `websocket timeout; ESS received=${[...receivedIds].join(",") || "none"}, ` +
            `runtimeAdvanced=${runtimeAdvanced}`,
        ),
      );
    }, 20_000);

    const maybeResolve = () => {
      if (receivedIds.size === expectedIds.size && runtimeAdvanced) {
        clearTimeout(timeout);
        resolve();
      }
    };

    socket.on("message", async (frame) => {
      try {
        const envelope = JSON.parse(await messageText(frame));
        const data = envelope.data;
        if (data?.modules) {
          runtimeAdvanced = sourceTwins.every((twin) => {
            const current = data.modules.find(
              (module) => module.data_module_id === twin.module_id,
            );
            const previous = beforeByDataModule.get(twin.module_id);
            return current && previous && current.ess_count > previous.ess_count;
          });
        } else if (data?.module_id && expectedIds.has(data.module_id)) {
          receivedIds.add(data.module_id);
        }
        maybeResolve();
      } catch (error) {
        clearTimeout(timeout);
        reject(error);
      }
    });
    socket.on("error", () => {
      clearTimeout(timeout);
      reject(new Error("websocket transport error"));
    });
  });

  await new Promise((resolve, reject) => {
    socket.once("open", resolve);
    socket.once("error", reject);
  });
  socket.send(
    `/model ${JSON.stringify({
      module_id: "runtime",
      object: "runtime",
      sync_rate: "250ms",
      sync_once: false,
      pretty: false,
    })}`,
  );
  for (const twin of sourceTwins) {
    const module = beforeByDataModule.get(twin.module_id);
    socket.send(
      `/model ${JSON.stringify({
        module_id: twin.module_id,
        object: "ess",
        sync_rate: "250ms",
        sync_once: false,
        pretty: false,
        after_id: module?.latest_ess?.id,
      })}`,
    );
  }

  try {
    const settleMs = Number(process.env.WS_SETTLE_MS || 2_000);
    await new Promise((resolve) => setTimeout(resolve, settleMs));
    await publishOneStep();
    await completed;
  } finally {
    socket.close();
  }

  const after = await apiJson("/v1/runtime/overview", login.session_id);
  console.log("realtime websocket verification passed");
  for (const twin of sourceTwins) {
    const module = after.modules.find(
      (candidate) => candidate.data_module_id === twin.module_id,
    );
    console.log(`  ${twin.module_id}: ${module?.ess_count ?? 0} ESS, live event received`);
  }
  console.log("  runtime overview count update received without polling");
}


main().catch((error) => {
  console.error(error instanceof Error ? error.message : error);
  process.exitCode = 1;
});

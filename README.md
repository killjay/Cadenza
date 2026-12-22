# CADenza

Browser CAD for people who do not know CAD. Natural language in, exact B-rep
out, edited by pointing at the model and saying what you want.

You describe a part — or drop a dimensioned drawing into the composer — and an
agent writes a **JSON ledger** describing it. A deterministic translator turns
that ledger into real [build123d](https://build123d.readthedocs.io) geometry and
exports GLB (for the viewport) and STEP (for manufacturing). To edit, click a
face in the 3D view and say what should change.

The load-bearing invariant: **the model never emits code.** Agents only ever
produce structured proposals or typed commands, compiled into ledger changes, which are schema-validated before
anything runs. There is no `exec`, no sandbox, and no path where a model writes
Python that the server executes. See [ARCHITECTURE.md](ARCHITECTURE.md) §1.

---

Reviewers: open [the product walkthrough](docs/product_walkthrough.html) in a browser. This is an early-alpha checkpoint; use a separate checkout and record its commit.

## Running it on localhost

### Windows: launch your existing checkout

If you have already installed the dependencies, use these steps each time you
want to test. For a fresh checkout, complete the setup steps below first.
Both the backend and frontend must stay running in **separate PowerShell terminals**.
Replace the checkout path if yours is different.

**1. Start the backend in terminal 1:**

```powershell
Set-Location "C:\Users\Yedokth\Desktop\Git_proj\Cadenza"
.\.venv\Scripts\python.exe -m uvicorn cadenza_backend.app:app --host 127.0.0.1 --port 8000
```

Wait for `Application startup complete`. Use the root `.venv`; activation is
not required. This command intentionally leaves automatic reload off so edits
to backend files do not interrupt a manual test session.

**2. Start the frontend in terminal 2:**

```powershell
Set-Location "C:\Users\Yedokth\Desktop\Git_proj\Cadenza\web"
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

**3. Open <http://127.0.0.1:5173/> in your browser.**

This is the interactive application. The separate evaluation/Observer viewer
is for watching test runs. Keep both terminals open while using the application.
If a port is already in use, stop the old server with `Ctrl+C` in its terminal
before starting this checkout. `--strictPort` prevents an unnoticed switch to
another frontend address.

**4. Check the backend before submitting an AI prompt.** In another PowerShell
terminal, run:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health | ConvertTo-Json -Depth 4
```

Look for `status: "ok"`, `geometry: "build123d"`, and `ai_available: true`.
This checks configuration; it does not verify API credit or make a paid AI call.
If AI is unavailable, set `ANTHROPIC_API_KEY` (or another supported provider key)
in the repository-root `.env` and restart the backend. Keep an existing `.env`;
do not overwrite it with the example. A `backend/.env`, if present, overrides
the root file; environment variables can also override file settings.

**5. Test, save, and restart safely.**

- Use a fresh project for a clean test, or open a previously saved project.
- Review proposed changes and choose **Apply** or **Cancel** when offered.
- **Save your project before refreshing the browser or restarting either server.**
  Pending previews and conversational context do not survive reconnect/restart.
- To load backend changes or changed API settings, press `Ctrl+C` in terminal 1,
  rerun its command, refresh the browser, and reopen your saved project.
- To stop the application, save first, then press `Ctrl+C` in both server terminals.
- If a test fails, download diagnostics from the UI and record the prompt,
  expected result, and a screenshot. See the [testing guide](docs/real_world_human_testing.html).

### Prerequisites

| | Version | Notes |
|---|---|---|
| Python | **3.11+** (3.12 tested) | macOS system Python is 3.9 — too old. Use `uv`, pyenv or Homebrew. |
| Node.js | **22.12+** (or compatible 24.x) | |
| [`uv`](https://docs.astral.sh/uv/) | any recent | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |

An API key for **Anthropic**, **OpenRouter**, or **DeepSeek**. Without one the
server still starts and the transport still works, but no agent turn can run.
Image input needs Anthropic or OpenRouter — DeepSeek's chat endpoint is
text-only and vision turns are automatically rerouted off it.

### 1. Clone and configure

```bash
git clone https://github.com/killjay/Cadenza.git
cd Cadenza

cp .env.example .env
$EDITOR .env          # set ANTHROPIC_API_KEY=sk-ant-…
```

### 2. Build the Python environment

For Windows PowerShell, create the root configuration only if it does not exist,
then edit it locally (never share or commit API keys):

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Use one root `.venv` containing shared contracts, geometry and backend. Native CAD
runs in child workers using the backend's interpreter, so that interpreter must
contain build123d. From the repository root:

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ./shared -e ./geometry_engine -e ./backend
```

Windows PowerShell equivalent (no activation required):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ./shared -e ./geometry_engine -e ./backend
```

That installs the three local packages as editable (`cadenza-contracts`,
`cadenza-geometry`, `cadenza-backend`) and pulls FastAPI, uvicorn, anthropic,
websockets and build123d in behind them.

### 3. Install the web dependencies

```bash
cd web && npm ci && cd ..
```

Windows PowerShell (also works without `&&` support):

```powershell
Set-Location web
npm ci
Set-Location ..
```

`occt-wasm` ships a ~22 MB `.wasm` payload, so the first install is not fast.

### 4. Start both processes

**Shell 1 — API server (port 8000):**

```bash
.venv/bin/python -m uvicorn cadenza_backend.app:app --reload --port 8000
```

**Shell 2 — web dev server (port 5173):**

```bash
cd web && npm run dev
```

Then open <http://localhost:5173>. Vite proxies `/ws` and `/api` through to
port 8000, so the browser only ever talks to 5173 — no CORS setup needed for
local development.

### 5. Verify the geometry kernel actually loaded

```bash
curl -s localhost:8000/health
```

```jsonc
{ "geometry": "build123d", "stubbed": ["wire envelope"] }              // ✅ real geometry
{ "geometry": "stub (ModuleNotFoundError: …)", "stubbed": ["geometry build", …] }  // ❌ wrong interpreter
```

If you get the second one, you are running the server from an environment
without build123d (most likely `backend/.venv`). The degradation is deliberate —
a venv without OCCT can still run the transport, the agents and some transport tests — but the viewport will stay empty and the transcript will say it *"built
this without a geometry kernel."*

### Try it

Type a part description into the right-hand pane — *"a 100×100×20 plate with a
20 mm hole in the centre"* — or attach a sketch with the paperclip, drag an
image onto the pane, or ⌘V a screenshot. Any image routes the turn to the
Draftsman. Dimensioned engineering drawings work far better than photographs;
see [ARCHITECTURE.md](ARCHITECTURE.md) §7 for why a photo of a real object is
declined rather than approximated.

Capabilities differ by workflow. New Part supports box, cylinder and hole creation;
existing source controls also expose supported patterns and profile-based features.
See the walkthrough for current boundaries, including known selected-edge and shell gaps.

---

## Tests

No test makes a real model call — the provider is faked throughout, so the suite
is free and runs offline.

```bash
cd backend  && ../.venv/bin/python -m pytest -q
cd shared   && ../.venv/bin/python -m pytest -q
cd geometry_engine && ../.venv/bin/python -m pytest -q
cd web      && npm run typecheck && npm run build
```

Because the provider is faked, the suite **cannot** tell you whether the
Draftsman reads drawings correctly. Only a live run can, and there is no
substitute for looking at the part it produced.

---

## Layout

```
shared/     Ledger schema, patch semantics, WS frame definitions, error codes,
            golden fixtures — plus shared/ts/, the TypeScript mirror the web
            client imports as @cadenza/shared. Single source of truth.
backend/    FastAPI app, /ws transport, session + revision store, coordinator,
            and the agent personas. Never imports build123d.
geometry_engine/ Ledger → build123d translator, GLB/STEP export, spatial lookup,
            face attribution. Never imports FastAPI or an LLM SDK.
web/        React 19 + Three.js viewport, WS client, Point & Speak UI.
```

One WebSocket carries everything: text frames are the JSON control plane, binary
frames carry GLB and STEP bytes.

See the [agent index](docs/agents.md) for card and client locations, tool access,
and allowed handoffs.

Backend code is grouped under `backend/cadenza_backend/`:

| Package | Owns |
| --- | --- |
| `design/`, `parts/`, `assembly/`, `sketch/` | CAD commands and their prompt, preview, and planning workflows |
| `agents/`, `orchestration/` | Agent cards, clients, tool permissions, conversation, and routing |
| `tools/` | Functions agents can call during interpretation |
| `geometry_gateway/` | Native worker launch and communication |
| `state/` | Sessions, ledgers, saved projects, and artifacts |
| `diagnostics/`, `evaluation/` | Request tracing and offline or live evaluation |

The server entry point is `cadenza_backend.app:app`. The geometry kernel and
shared contracts are still separate top-level packages.

| Doc | What's in it |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Decisions and why they went that way |
| [CONTRACTS.md](CONTRACTS.md) | Interface detail — schemas, frames, error codes |
| [RUNNING.md](RUNNING.md) | Operational notes and troubleshooting |
| [WORKSTREAMS.md](WORKSTREAMS.md) | Who builds what |

---

## Troubleshooting

**Viewport stays empty, transcript says "built this without a geometry kernel"**
Wrong interpreter — see step 5. Run from the root `.venv`.

**`ModuleNotFoundError: cadenza_contracts`**
The editable installs didn't take. Re-run the `uv pip install -e` line from
step 2.

**Agent turns fail immediately**
No API key. Check `.env` has a non-empty `ANTHROPIC_API_KEY` (or OpenRouter /
DeepSeek), and restart the server — settings are cached at process start.

**Dropping an image does nothing**
Vision needs Anthropic or OpenRouter. A DeepSeek-only configuration has no
vision-capable provider to route to.

**WebSocket won't connect**
Check that the API server is running on port 8000 and that you opened the URL
printed by the intended frontend terminal. Vite proxies requests to the backend;
both processes must be running.

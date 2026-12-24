# IGA Non-Planar 3D Print Simulator

Interactive dark-mode CoreXY non-planar conformal toolpath simulator with a FastAPI slicing backend and React Three Fiber 3D frontend.

## Features

- **Conformal Wave Slicer (FastAPI + NumPy)**: Generates non-planar spiral layers with exact surface normals, slope-compensated extrusion rates (`e_rate`), normalized Viridis scalar fields, and relative-extrusion (`M83`) CoreXY G-code.
- **Instanced 3D Toolpath Visualization**: Single `THREE.InstancedMesh` filament bead renderer synced to playback inside `useFrame` with zero geometry rebuilds, plus instant toggle to `LineSegments` centerlines and dashed travel moves.
- **CoreXY Printer Kinematics**: Animated X-gantry (`Y`), toolhead (`X, Y`), and heated bed (`-Z`) with automatic `/models/CoreXY_3D_Printer.glb` loading via `useGLTF` and a full procedural CoreXY fallback.
- **Engineering UI Overlay**:
  - `HudOverlay`: Live `X`, `Y`, `Z` (mm), `E-rate`, `Field Val`, Viridis legend, and active segment counter.
  - `TimelineBar`: Play/Pause, Reset, `1x` / `5x` / `20x` / `50x` playback speeds, and interactive timeline scrubber.
  - `SlicerPanel`: Collapsible drawer with sliders (`amplitude`, `frequency`, `layer_count`, `layer_height`, `nozzle_diameter`, `step_size`), **Re-Slice**, and **Download .gcode**.
  - `GcodeTerminal`: Collapsible windowed G-code stream synchronized with active playback and click-to-seek on motion commands.

## Quick Start

### 1. Run the FastAPI Backend (`venv_ai`)

From `./iga_print_simulator`:

```bash
source ../../venv_ai/bin/activate
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Or without activating the environment:

```bash
../../venv_ai/bin/uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Verify the API is up:

```bash
curl http://127.0.0.1:8000/api/health
```

### 2. Run the Vite Frontend

In a second terminal, from `./iga_print_simulator/frontend`:

```bash
npm install
npm run dev
```

Open [http://localhost:5173](http://localhost:5173) in your browser.

To point the frontend at a different backend URL, set `VITE_API_BASE_URL` before running Vite (defaults to `http://localhost:8000`).

### 3. Production Build

```bash
cd ./iga_print_simulator/frontend
npm run build
```

### 4. Production Deployment with Docker Compose

From `./iga_print_simulator`:

```bash
cp .env.example .env
# Edit .env to set JWT_SECRET and POSTGRES_PASSWORD
docker compose build
docker compose up -d
```

Open [http://localhost:8080](http://localhost:8080) (served by `nginx`, routing `/api/` and `/health/` to `api:8000` and `/` to the static React build).

Check health and logs:

```bash
curl http://localhost:8080/health/live
curl http://localhost:8080/health/ready
docker compose logs -f api worker
```

Stop and tear down containers:

```bash
docker compose down
```

## Optional CoreXY GLB Model

Drop a custom CoreXY printer `.glb` at `frontend/public/models/CoreXY_3D_Printer.glb`. On load, `PrinterRig.tsx` logs all discovered mesh/group node names as a `console.table` in DevTools so you can match them in `PRINTER_NODES`. See `frontend/public/models/README.md` for details.

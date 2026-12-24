# CoreXY 3D Printer GLB Asset

Drop your CoreXY 3D printer model here as:

```text
frontend/public/models/CoreXY_3D_Printer.glb
```

Until this file is present, `src/components/PrinterRig.tsx` automatically renders the procedural CoreXY frame, Y-rails, moving X-gantry, moving toolhead/nozzle, and Z-stage heated bed.

## Inspecting Node Names

1. Place `CoreXY_3D_Printer.glb` in this folder and reload the app.
2. Open your browser DevTools Console.
3. Expand the collapsed log group `[PrinterRig] Loaded /models/CoreXY_3D_Printer.glb (...)` to view the full `console.table` of every named mesh/group and its parent.
4. Update `PRINTER_NODES` (and `PRINTER_RIG_CONFIG.glbToMmScale` / `glbRestNozzleMm` if needed) in `src/components/PrinterRig.tsx` to match your `.glb` node names:
   - `frame`: static outer frame
   - `xGantry`: X-gantry rail (moves in Y)
   - `toolhead`: toolhead / nozzle carriage (moves in X and Y)
   - `heatedBed`: heated bed (moves in -Z opposite to active nozzle Z)

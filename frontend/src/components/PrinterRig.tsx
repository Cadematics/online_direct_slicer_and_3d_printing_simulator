import { useGLTF } from '@react-three/drei'
import { useFrame } from '@react-three/fiber'
import {
  Component,
  Suspense,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import * as THREE from 'three'
import { useSimStore } from '../store/useSimStore'

const PRINTER_MODEL_URL = '/models/CoreXY_3D_Printer.glb'

/**
 * Node name mapping for `/models/CoreXY_3D_Printer.glb`.
 *
 * Drop your `.glb` file into `frontend/public/models/CoreXY_3D_Printer.glb`,
 * open the browser DevTools console, and inspect the `[PrinterRig] GLB nodes`
 * table printed on load. Update the names below to match your Blender/FreeCAD
 * object/group names.
 */
const PRINTER_NODES = {
  /** Static outer CoreXY frame / enclosure */
  frame: 'CoreXY_Frame',
  /** Horizontal X-gantry rail assembly (translates along Y) */
  xGantry: 'X_Gantry',
  /** Extruder toolhead / nozzle carriage (translates along X and Y) */
  toolhead: 'Toolhead_Carriage',
  /** Heated build plate / Z-stage (translates along -Z opposite to nozzle Z) */
  heatedBed: 'Heated_Bed',
} as const

interface PrinterRigConfig {
  /** Scale factor to convert GLB asset units into printer millimeters (1000 for meter-authored glTF, 1 for mm-authored). */
  glbToMmScale: number
  /** Printer XY reference coordinate (mm) corresponding to the GLB toolhead's rest pose. */
  glbRestNozzleMm: [number, number, number]
  /** Print all GLB scene-graph node names to the browser console when loaded. */
  logNodesToConsole: boolean
}

const PRINTER_RIG_CONFIG: PrinterRigConfig = {
  glbToMmScale: 1000,
  glbRestNozzleMm: [125, 125, 0],
  logNodesToConsole: true,
}

type GlbStatus = 'checking' | 'available' | 'missing'

function useGlbAvailability(url: string): GlbStatus {
  const [status, setStatus] = useState<GlbStatus>('checking')

  useEffect(() => {
    let cancelled = false

    async function probe() {
      try {
        const res = await fetch(url, { method: 'HEAD', cache: 'no-store' })
        const contentType = (res.headers.get('content-type') ?? '').toLowerCase()
        // Vite's SPA fallback serves index.html (text/html) with HTTP 200 for missing public files
        const isValidAsset = res.ok && !contentType.includes('text/html')
        if (!cancelled) {
          setStatus(isValidAsset ? 'available' : 'missing')
        }
      } catch {
        if (!cancelled) {
          setStatus('missing')
        }
      }
    }

    void probe()
    return () => {
      cancelled = true
    }
  }, [url])

  return status
}

interface ErrorBoundaryProps {
  fallback: ReactNode
  children: ReactNode
}

interface ErrorBoundaryState {
  hasError: boolean
}

class GlbErrorBoundary extends Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = { hasError: false }

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true }
  }

  componentDidCatch(error: Error) {
    console.warn(
      `[PrinterRig] Failed to load ${PRINTER_MODEL_URL}; falling back to procedural CoreXY rig.`,
      error,
    )
  }

  render() {
    if (this.state.hasError) {
      return this.props.fallback
    }
    return this.props.children
  }
}

export function HeatedBedPlate({
  bedSize,
  cleanOnly = false,
}: {
  bedSize: number
  cleanOnly?: boolean
}) {
  const half = bedSize * 0.5

  const { minorGeo, majorGeo, borderGeo, axesGeo } = useMemo(() => {
    const minorVerts: number[] = []
    const majorVerts: number[] = []
    const zGrid = 0.08

    for (let pos = 0; pos <= bedSize; pos += 10) {
      const isMajor = pos % 50 === 0
      const target = isMajor ? majorVerts : minorVerts
      target.push(0, pos, zGrid, bedSize, pos, zGrid)
      target.push(pos, 0, zGrid, pos, bedSize, zGrid)
    }

    const minor = new THREE.BufferGeometry()
    minor.setAttribute(
      'position',
      new THREE.Float32BufferAttribute(minorVerts, 3),
    )

    const major = new THREE.BufferGeometry()
    major.setAttribute(
      'position',
      new THREE.Float32BufferAttribute(majorVerts, 3),
    )

    const zBorder = 0.14
    const border = new THREE.BufferGeometry()
    border.setAttribute(
      'position',
      new THREE.Float32BufferAttribute(
        [
          0, 0, zBorder, bedSize, 0, zBorder,
          bedSize, 0, zBorder, bedSize, bedSize, zBorder,
          bedSize, bedSize, zBorder, 0, bedSize, zBorder,
          0, bedSize, zBorder, 0, 0, zBorder,
        ],
        3,
      ),
    )

    const axisLen = 24
    const axes = new THREE.BufferGeometry()
    axes.setAttribute(
      'position',
      new THREE.Float32BufferAttribute(
        [
          0, 0, 0.2, axisLen, 0, 0.2,
          0, 0, 0.2, 0, axisLen, 0.2,
          0, 0, 0.2, 0, 0, axisLen,
        ],
        3,
      ),
    )
    axes.setAttribute(
      'color',
      new THREE.Float32BufferAttribute(
        [
          0.95, 0.3, 0.3, 0.95, 0.3, 0.3,
          0.25, 0.85, 0.45, 0.25, 0.85, 0.45,
          0.3, 0.6, 0.98, 0.3, 0.6, 0.98,
        ],
        3,
      ),
    )

    return {
      minorGeo: minor,
      majorGeo: major,
      borderGeo: border,
      axesGeo: axes,
    }
  }, [bedSize])

  useEffect(() => {
    return () => {
      minorGeo.dispose()
      majorGeo.dispose()
      borderGeo.dispose()
      axesGeo.dispose()
    }
  }, [minorGeo, majorGeo, borderGeo, axesGeo])

  return (
    <group>
      {/* Heated build plate slab with top surface at Z = 0 */}
      <mesh position={[half, half, -2.0]} receiveShadow>
        <boxGeometry args={[bedSize, bedSize, 4.0]} />
        <meshStandardMaterial
          color="#131a26"
          roughness={0.62}
          metalness={0.35}
        />
      </mesh>

      {/* Heated bed sub-carriage plate & Z-stage arms (hidden in Prepare clean build plate view) */}
      {!cleanOnly && (
        <>
          <mesh position={[half, half, -5.5]}>
            <boxGeometry args={[bedSize + 10, bedSize + 10, 3.0]} />
            <meshStandardMaterial
              color="#0f172a"
              roughness={0.7}
              metalness={0.55}
            />
          </mesh>

          <mesh position={[-12, half, -7.0]}>
            <boxGeometry args={[18, 28, 6.0]} />
            <meshStandardMaterial color="#334155" metalness={0.75} roughness={0.35} />
          </mesh>
          <mesh position={[bedSize + 12, half, -7.0]}>
            <boxGeometry args={[18, 28, 6.0]} />
            <meshStandardMaterial color="#334155" metalness={0.75} roughness={0.35} />
          </mesh>
        </>
      )}

      {/* Minor 10 mm grid */}
      <lineSegments geometry={minorGeo}>
        <lineBasicMaterial color="#1e293b" transparent opacity={0.7} />
      </lineSegments>

      {/* Major 50 mm grid */}
      <lineSegments geometry={majorGeo}>
        <lineBasicMaterial color="#334155" transparent opacity={0.95} />
      </lineSegments>

      {/* Build area outline */}
      <lineSegments geometry={borderGeo}>
        <lineBasicMaterial color="#38bdf8" transparent opacity={0.55} />
      </lineSegments>

      {/* Printer origin axes */}
      <lineSegments geometry={axesGeo}>
        <lineBasicMaterial vertexColors />
      </lineSegments>
    </group>
  )
}

interface RigChildProps {
  bedSize: number
  children?: ReactNode
}

function ProceduralPrinterRig({ bedSize, children }: RigChildProps) {
  const xGantryRef = useRef<THREE.Group>(null)
  const toolheadRef = useRef<THREE.Group>(null)
  const heatedBedRef = useRef<THREE.Group>(null)

  const half = bedSize * 0.5
  const margin = 34
  const xMin = -margin
  const xMax = bedSize + margin
  const yMin = -margin
  const yMax = bedSize + margin
  const frameSpan = bedSize + margin * 2
  const zBottom = -165
  const zTop = 74
  const frameHeight = zTop - zBottom
  const zMid = 0.5 * (zBottom + zTop)
  const extrusionSize = 14
  const gantryZ = 32

  useFrame((_, delta) => {
    const state = useSimStore.getState()
    state.stepTime(delta)

    const [nx, ny, nz] = useSimStore.getState().nozzlePos

    // CoreXY kinematics:
    // - X-gantry rail translates in Y
    // - Toolhead carriage translates in X and Y (nozzle tip fixed at Z = 0)
    // - Heated bed (and printed part) translates in -Z so nozzle stays flush on curved layers
    if (xGantryRef.current) {
      xGantryRef.current.position.y = ny
    }
    if (toolheadRef.current) {
      toolheadRef.current.position.x = nx
      toolheadRef.current.position.y = ny
    }
    if (heatedBedRef.current) {
      heatedBedRef.current.position.z = -nz
    }
  })

  return (
    <group name="Procedural_CoreXY_Rig">
      {/* Static 2020 aluminum extrusion frame + Y rails + Z leadscrews */}
      <group name={PRINTER_NODES.frame}>
        {/* 4 vertical corner extrusions */}
        {(
          [
            [xMin, yMin],
            [xMax, yMin],
            [xMin, yMax],
            [xMax, yMax],
          ] as const
        ).map(([cx, cy], idx) => (
          <mesh key={`post-${idx}`} position={[cx, cy, zMid]}>
            <boxGeometry args={[extrusionSize, extrusionSize, frameHeight]} />
            <meshStandardMaterial
              color="#1e293b"
              metalness={0.78}
              roughness={0.34}
            />
          </mesh>
        ))}

        {/* Bottom & top perimeter beams (along X) */}
        {(
          [
            [yMin, zBottom],
            [yMax, zBottom],
            [yMin, zTop],
            [yMax, zTop],
          ] as const
        ).map(([cy, cz], idx) => (
          <mesh key={`beam-x-${idx}`} position={[half, cy, cz]}>
            <boxGeometry
              args={[frameSpan + extrusionSize, extrusionSize, extrusionSize]}
            />
            <meshStandardMaterial
              color="#1e293b"
              metalness={0.78}
              roughness={0.34}
            />
          </mesh>
        ))}

        {/* Bottom & top perimeter beams (along Y) */}
        {(
          [
            [xMin, zBottom],
            [xMax, zBottom],
            [xMin, zTop],
            [xMax, zTop],
          ] as const
        ).map(([cx, cz], idx) => (
          <mesh key={`beam-y-${idx}`} position={[cx, half, cz]}>
            <boxGeometry
              args={[extrusionSize, frameSpan + extrusionSize, extrusionSize]}
            />
            <meshStandardMaterial
              color="#1e293b"
              metalness={0.78}
              roughness={0.34}
            />
          </mesh>
        ))}

        {/* Left & right fixed Y linear rails */}
        {([-18, bedSize + 18] as const).map((rx, idx) => (
          <mesh key={`y-rail-${idx}`} position={[rx, half, gantryZ]}>
            <boxGeometry args={[7, bedSize + 40, 7]} />
            <meshStandardMaterial
              color="#94a3b8"
              metalness={0.88}
              roughness={0.22}
            />
          </mesh>
        ))}

        {/* Twin vertical Z leadscrews (rotated so cylinder axis is Z) */}
        {([-18, bedSize + 18] as const).map((rx, idx) => (
          <mesh
            key={`z-screw-${idx}`}
            position={[rx, half, zMid - 10]}
            rotation={[Math.PI / 2, 0, 0]}
          >
            <cylinderGeometry args={[3.5, 3.5, frameHeight - 28, 12]} />
            <meshStandardMaterial
              color="#cbd5e1"
              metalness={0.9}
              roughness={0.25}
            />
          </mesh>
        ))}
      </group>

      {/* Moving X-gantry rail (translates along Y) */}
      <group
        ref={xGantryRef}
        name={PRINTER_NODES.xGantry}
        position={[0, half, 0]}
      >
        {/* Main carbon/aluminum X beam */}
        <mesh position={[half, 0, gantryZ]} castShadow>
          <boxGeometry args={[bedSize + 46, 12, 12]} />
          <meshStandardMaterial
            color="#334155"
            metalness={0.72}
            roughness={0.32}
          />
        </mesh>
        {/* Polished MGN linear rail along X */}
        <mesh position={[half, -6.5, gantryZ]}>
          <boxGeometry args={[bedSize + 36, 3, 7]} />
          <meshStandardMaterial
            color="#cbd5e1"
            metalness={0.92}
            roughness={0.18}
          />
        </mesh>
        {/* Left & right CoreXY XY-joiner blocks */}
        {([-18, bedSize + 18] as const).map((jx, idx) => (
          <mesh key={`xy-joiner-${idx}`} position={[jx, 0, gantryZ]}>
            <boxGeometry args={[18, 22, 18]} />
            <meshStandardMaterial
              color="#0284c7"
              metalness={0.35}
              roughness={0.45}
            />
          </mesh>
        ))}
      </group>

      {/* Moving toolhead / nozzle carriage (translates along X and Y; tip at Z = 0) */}
      <group
        ref={toolheadRef}
        name={PRINTER_NODES.toolhead}
        position={[half, half, 0]}
      >
        {/* Brass conical nozzle tip (apex at local Z = 0) */}
        <mesh position={[0, 0, 5]} rotation={[-Math.PI / 2, 0, 0]} castShadow>
          <coneGeometry args={[3.5, 10, 24]} />
          <meshStandardMaterial
            color="#eab308"
            metalness={0.86}
            roughness={0.22}
          />
        </mesh>
        {/* Heater block */}
        <mesh position={[0, 0, 14]} castShadow>
          <boxGeometry args={[14, 14, 8]} />
          <meshStandardMaterial
            color="#dc2626"
            metalness={0.3}
            roughness={0.5}
          />
        </mesh>
        {/* Toolhead body & cooling shroud mounted onto X-gantry */}
        <mesh position={[0, 0, 31]} castShadow>
          <boxGeometry args={[26, 28, 26]} />
          <meshStandardMaterial
            color="#1e293b"
            metalness={0.55}
            roughness={0.4}
          />
        </mesh>
        {/* Subtle status LED strip on front of toolhead */}
        <mesh position={[0, -14.2, 31]}>
          <boxGeometry args={[16, 1, 2.5]} />
          <meshStandardMaterial
            color="#38bdf8"
            emissive="#38bdf8"
            emissiveIntensity={1.6}
          />
        </mesh>
      </group>

      {/* Moving heated bed & printed toolpath (translates along -Z opposite to nozzle Z) */}
      <group
        ref={heatedBedRef}
        name={PRINTER_NODES.heatedBed}
        position={[0, 0, -10]}
      >
        <HeatedBedPlate bedSize={bedSize} />
        {children}
      </group>
    </group>
  )
}

interface NodeBinding {
  obj: THREE.Object3D
  restPos: THREE.Vector3
}

function GltfPrinterRig({ bedSize, children }: RigChildProps) {
  const gltf = useGLTF(PRINTER_MODEL_URL)
  const clonedScene = useMemo(() => gltf.scene.clone(true), [gltf.scene])

  const toolpathBedRef = useRef<THREE.Group>(null)
  const bindingsRef = useRef<{
    xGantry: NodeBinding | null
    toolhead: NodeBinding | null
    heatedBed: NodeBinding | null
  }>({ xGantry: null, toolhead: null, heatedBed: null })

  useEffect(() => {
    const discovered: Array<{ name: string; type: string; parent: string }> = []
    clonedScene.traverse((obj) => {
      if (obj.name) {
        discovered.push({
          name: obj.name,
          type: obj.type,
          parent: obj.parent?.name || '(root)',
        })
      }
    })

    const bind = (name: string): NodeBinding | null => {
      const obj = clonedScene.getObjectByName(name)
      if (!obj) return null
      return { obj, restPos: obj.position.clone() }
    }

    const xGantry = bind(PRINTER_NODES.xGantry)
    const toolhead = bind(PRINTER_NODES.toolhead)
    const heatedBed = bind(PRINTER_NODES.heatedBed)
    const frameFound = Boolean(clonedScene.getObjectByName(PRINTER_NODES.frame))

    bindingsRef.current = { xGantry, toolhead, heatedBed }

    if (PRINTER_RIG_CONFIG.logNodesToConsole) {
      console.groupCollapsed(
        `[PrinterRig] Loaded ${PRINTER_MODEL_URL} (${discovered.length} named nodes)`,
      )
      console.table(discovered)
      console.info('PRINTER_NODES binding status:', {
        frame: frameFound ? PRINTER_NODES.frame : 'NOT FOUND',
        xGantry: xGantry ? PRINTER_NODES.xGantry : 'NOT FOUND',
        toolhead: toolhead ? PRINTER_NODES.toolhead : 'NOT FOUND',
        heatedBed: heatedBed ? PRINTER_NODES.heatedBed : 'NOT FOUND',
      })
      console.groupEnd()
    }
  }, [clonedScene])

  useFrame((_, delta) => {
    const state = useSimStore.getState()
    state.stepTime(delta)

    const [nx, ny, nz] = useSimStore.getState().nozzlePos
    const [rx, ry, rz] = PRINTER_RIG_CONFIG.glbRestNozzleMm
    const mmToModel = 1 / PRINTER_RIG_CONFIG.glbToMmScale

    const dx = (nx - rx) * mmToModel
    const dy = (ny - ry) * mmToModel
    const dz = (nz - rz) * mmToModel

    const { xGantry, toolhead, heatedBed } = bindingsRef.current

    // In glTF (Y-up), printer X -> +X, printer Y -> -Z, printer Z -> +Y
    if (xGantry) {
      xGantry.obj.position.z = xGantry.restPos.z - dy
    }
    if (toolhead) {
      toolhead.obj.position.x = toolhead.restPos.x + dx
      toolhead.obj.position.z = toolhead.restPos.z - dy
    }
    if (heatedBed) {
      heatedBed.obj.position.y = heatedBed.restPos.y - dz
    }

    // Keep printed toolpath moving in -Z flush with the GLB heated bed
    if (toolpathBedRef.current) {
      toolpathBedRef.current.position.z = -nz
    }
  })

  const half = bedSize * 0.5

  return (
    <group name="GLTF_CoreXY_Rig">
      {/* Rotate glTF Y-up model into our printer Z-up millimeter root */}
      <group
        position={[half, half, 0]}
        rotation={[Math.PI / 2, 0, 0]}
        scale={PRINTER_RIG_CONFIG.glbToMmScale}
      >
        <primitive object={clonedScene} />
      </group>

      {/* Printed toolpath synchronized with the bed's Z-stage motion */}
      <group ref={toolpathBedRef} position={[0, 0, -10]}>
        {children}
      </group>
    </group>
  )
}

export interface PrinterRigProps {
  children?: ReactNode
}

export function PrinterRig({ children }: PrinterRigProps) {
  const bedSize = useSimStore((s) => s.sliceParams.bed_size_xy)
  const glbStatus = useGlbAvailability(PRINTER_MODEL_URL)

  const fallbackRig = (
    <ProceduralPrinterRig bedSize={bedSize}>{children}</ProceduralPrinterRig>
  )

  if (glbStatus !== 'available') {
    return fallbackRig
  }

  return (
    <GlbErrorBoundary fallback={fallbackRig}>
      <Suspense fallback={fallbackRig}>
        <GltfPrinterRig bedSize={bedSize}>{children}</GltfPrinterRig>
      </Suspense>
    </GlbErrorBoundary>
  )
}

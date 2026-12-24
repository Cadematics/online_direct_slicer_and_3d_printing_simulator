import { OrbitControls } from '@react-three/drei'
import { Canvas, useFrame, useThree } from '@react-three/fiber'
import { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import type { OrbitControls as OrbitControlsImpl } from 'three-stdlib'
import { useSimStore } from '../store/useSimStore'
import type { CameraPreset } from '../types/slicer'
import { PrepareStage } from './PrepareStage'
import { PrinterRig } from './PrinterRig'
import { ToolpathRenderer } from './ToolpathRenderer'

const MM_TO_SCENE = 0.01

const CAMERA_PRESETS: Record<
  CameraPreset,
  { position: [number, number, number]; target: [number, number, number] }
> = {
  ISO: { position: [2.95, 2.25, 2.95], target: [0, -0.15, 0] },
  TOP: { position: [0, 4.3, 0.001], target: [0, 0, 0] },
  FRONT: { position: [0, 0.45, 3.85], target: [0, -0.15, 0] },
}

function CameraRig({
  preset,
  presetVersion,
}: {
  preset: CameraPreset
  presetVersion: number
}) {
  const controlsRef = useRef<OrbitControlsImpl>(null)
  const { camera } = useThree()
  const isAnimatingRef = useRef(false)
  const targetPosRef = useRef(new THREE.Vector3(...CAMERA_PRESETS.ISO.position))
  const targetLookRef = useRef(new THREE.Vector3(...CAMERA_PRESETS.ISO.target))

  useEffect(() => {
    const cfg = CAMERA_PRESETS[preset]
    targetPosRef.current.set(...cfg.position)
    targetLookRef.current.set(...cfg.target)
    isAnimatingRef.current = true
  }, [preset, presetVersion])

  useFrame((_, delta) => {
    if (!isAnimatingRef.current || !controlsRef.current) return
    const alpha = 1 - Math.exp(-delta * 8)

    camera.position.lerp(targetPosRef.current, alpha)
    controlsRef.current.target.lerp(targetLookRef.current, alpha)
    controlsRef.current.update()

    if (
      camera.position.distanceTo(targetPosRef.current) < 0.005 &&
      controlsRef.current.target.distanceTo(targetLookRef.current) < 0.005
    ) {
      camera.position.copy(targetPosRef.current)
      controlsRef.current.target.copy(targetLookRef.current)
      controlsRef.current.update()
      isAnimatingRef.current = false
    }
  })

  return (
    <OrbitControls
      ref={controlsRef}
      makeDefault
      enableDamping
      dampingFactor={0.08}
      minDistance={0.4}
      maxDistance={12}
      maxPolarAngle={Math.PI * 0.6}
      onStart={() => {
        isAnimatingRef.current = false
      }}
    />
  )
}

export function Viewport() {
  const bedSize = useSimStore((s) => s.sliceParams.bed_size_xy)
  const viewMode = useSimStore((s) => s.viewMode)
  const [preset, setPreset] = useState<CameraPreset>('ISO')
  const [presetVersion, setPresetVersion] = useState(0)

  const halfScene = (bedSize * MM_TO_SCENE) / 2

  const handleSelectPreset = (next: CameraPreset) => {
    setPreset(next)
    setPresetVersion((v) => v + 1)
  }

  return (
    <div className="relative h-full w-full select-none bg-[#090d16]">
      <Canvas
        shadows
        dpr={[1, 2]}
        camera={{
          position: CAMERA_PRESETS.ISO.position,
          fov: 42,
          near: 0.02,
          far: 100,
        }}
      >
        <color attach="background" args={['#090d16']} />
        <fog attach="fog" args={['#090d16', 9, 22]} />

        {/* Subtle dark-mode engineering lighting */}
        <ambientLight intensity={0.48} color="#cbd5e1" />
        <hemisphereLight args={['#94a3b8', '#0f172a', 0.55]} />
        <directionalLight
          position={[3.8, 6.0, 3.4]}
          intensity={1.4}
          color="#f8fafc"
          castShadow
          shadow-mapSize-width={1024}
          shadow-mapSize-height={1024}
        />
        <directionalLight
          position={[-3.2, 2.2, -2.8]}
          intensity={0.48}
          color="#38bdf8"
        />

        {/* Two-stage workspace: clean build plate + part gizmo in Prepare, rigged PrinterRig in Simulate */}
        {viewMode === 'prepare' ? (
          <PrepareStage mmToScene={MM_TO_SCENE} />
        ) : (
          <group
            rotation={[-Math.PI / 2, 0, 0]}
            position={[-halfScene, 0, halfScene]}
            scale={MM_TO_SCENE}
          >
            <PrinterRig>
              <ToolpathRenderer />
            </PrinterRig>
          </group>
        )}

        <CameraRig preset={preset} presetVersion={presetVersion} />
      </Canvas>

      {/* Camera preset toolbar */}
      <div
        role="toolbar"
        aria-label="Camera presets"
        className="absolute bottom-20 left-4 z-10 flex items-center gap-1 rounded-lg border border-slate-700/70 bg-slate-900/85 p-1 shadow-lg backdrop-blur-md"
      >
        {(['ISO', 'TOP', 'FRONT'] as const).map((mode) => (
          <button
            key={mode}
            type="button"
            aria-pressed={preset === mode}
            onClick={() => handleSelectPreset(mode)}
            className="min-h-8 min-w-12 rounded-md px-2.5 py-1 text-xs font-semibold tracking-wider text-slate-300 transition hover:bg-slate-800 hover:text-white aria-pressed:bg-sky-500/20 aria-pressed:text-sky-300 aria-pressed:ring-1 aria-pressed:ring-sky-400/50"
          >
            {mode}
          </button>
        ))}
      </div>
    </div>
  )
}

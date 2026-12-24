import { TransformControls } from '@react-three/drei'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as THREE from 'three'
import { STLLoader } from 'three-stdlib'
import { useSimStore } from '../store/useSimStore'
import type { Vec3 } from '../types/slicer'
import { HeatedBedPlate } from './PrinterRig'
import { ToolpathRenderer } from './ToolpathRenderer'

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'
const DEG2RAD = Math.PI / 180
const RAD2DEG = 180 / Math.PI

function round2(v: number): number {
  return Math.round(v * 100) / 100
}

function buildParametricPreviewGeometry(
  radius: number,
  amplitude: number,
  frequency: number,
  layerCount: number,
  layerHeight: number,
): THREE.BufferGeometry {
  const nTheta = 48
  const nRings = 14
  const baseH = Math.max(layerCount * layerHeight, layerHeight * 2)
  const sigma2 = 0.65 * 0.65
  const kR = 2 * Math.PI * frequency
  const kXY = Math.PI * frequency

  const topXY: [number, number][] = [[0, 0]]
  for (let ri = 1; ri <= nRings; ri++) {
    const r = (radius * ri) / nRings
    for (let j = 0; j < nTheta; j++) {
      const th = (2 * Math.PI * j) / nTheta
      topXY.push([r * Math.cos(th), r * Math.sin(th)])
    }
  }

  const rawWave = new Float64Array(topXY.length)
  let minWave = Infinity
  for (let i = 0; i < topXY.length; i++) {
    const [x, y] = topXY[i]
    const uu = x / Math.max(radius, 1e-6)
    const vv = y / Math.max(radius, 1e-6)
    const r2 = uu * uu + vv * vv
    const rNorm = Math.sqrt(r2)
    const env = Math.exp((-0.5 * r2) / sigma2)
    const w =
      amplitude *
      (0.85 * Math.cos(kR * rNorm) +
        0.15 * Math.sin(kXY * uu) * Math.cos(kXY * vv)) *
      env
    rawWave[i] = w
    if (w < minWave) minWave = w
  }

  const nTop = topXY.length
  const totalVerts = nTop + 1 + nTheta
  const positions = new Float32Array(totalVerts * 3)

  for (let i = 0; i < nTop; i++) {
    positions[i * 3] = topXY[i][0]
    positions[i * 3 + 1] = topXY[i][1]
    positions[i * 3 + 2] = baseH + (rawWave[i] - minWave)
  }

  // Bottom center vertex at Z = 0
  const botCenterIdx = nTop
  positions[botCenterIdx * 3] = 0
  positions[botCenterIdx * 3 + 1] = 0
  positions[botCenterIdx * 3 + 2] = 0

  // Bottom outer ring at Z = 0
  const botOuterStart = nTop + 1
  const topOuterStart = 1 + (nRings - 1) * nTheta
  for (let j = 0; j < nTheta; j++) {
    const idx = botOuterStart + j
    positions[idx * 3] = topXY[topOuterStart + j][0]
    positions[idx * 3 + 1] = topXY[topOuterStart + j][1]
    positions[idx * 3 + 2] = 0
  }

  const indices: number[] = []
  for (let j = 0; j < nTheta; j++) {
    const jn = (j + 1) % nTheta
    indices.push(0, 1 + j, 1 + jn)
  }
  for (let ri = 0; ri < nRings - 1; ri++) {
    const r0 = 1 + ri * nTheta
    const r1 = 1 + (ri + 1) * nTheta
    for (let j = 0; j < nTheta; j++) {
      const jn = (j + 1) % nTheta
      indices.push(r0 + j, r1 + j, r1 + jn)
      indices.push(r0 + j, r1 + jn, r0 + jn)
    }
  }
  for (let j = 0; j < nTheta; j++) {
    const jn = (j + 1) % nTheta
    const b0 = botOuterStart + j
    const b1 = botOuterStart + jn
    const t0 = topOuterStart + j
    const t1 = topOuterStart + jn
    indices.push(b0, b1, t1)
    indices.push(b0, t1, t0)
  }
  for (let j = 0; j < nTheta; j++) {
    const jn = (j + 1) % nTheta
    indices.push(botCenterIdx, botOuterStart + jn, botOuterStart + j)
  }

  const geo = new THREE.BufferGeometry()
  geo.setAttribute('position', new THREE.BufferAttribute(positions, 3))
  geo.setIndex(indices)
  geo.computeVertexNormals()
  geo.computeBoundingBox()
  return geo
}

function computeLocalTransformedBounds(
  geometry: THREE.BufferGeometry,
  pos: Vec3,
  rotDeg: Vec3,
  scale: Vec3,
): { bboxMm: Vec3; minZMm: number } {
  geometry.computeBoundingBox()
  const bb = geometry.boundingBox
  if (!bb) {
    return { bboxMm: [0, 0, 0], minZMm: pos[2] }
  }

  const mat = new THREE.Matrix4()
  const quat = new THREE.Quaternion().setFromEuler(
    new THREE.Euler(
      rotDeg[0] * DEG2RAD,
      rotDeg[1] * DEG2RAD,
      rotDeg[2] * DEG2RAD,
      'XYZ',
    ),
  )
  mat.compose(
    new THREE.Vector3(pos[0], pos[1], pos[2]),
    quat,
    new THREE.Vector3(scale[0], scale[1], scale[2]),
  )

  // Compute tight transformed bounding box from actual vertices (sampled if very dense)
  const posAttr = geometry.getAttribute('position')
  const v = new THREE.Vector3()
  let minX = Infinity
  let minY = Infinity
  let minZ = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  let maxZ = -Infinity

  const stride = Math.max(1, Math.floor(posAttr.count / 4000))
  for (let i = 0; i < posAttr.count; i += stride) {
    v.fromBufferAttribute(posAttr, i).applyMatrix4(mat)
    if (v.x < minX) minX = v.x
    if (v.y < minY) minY = v.y
    if (v.z < minZ) minZ = v.z
    if (v.x > maxX) maxX = v.x
    if (v.y > maxY) maxY = v.y
    if (v.z > maxZ) maxZ = v.z
  }

  return {
    bboxMm: [
      round2(Math.max(maxX - minX, 0)),
      round2(Math.max(maxY - minY, 0)),
      round2(Math.max(maxZ - minZ, 0)),
    ],
    minZMm: round2(Number.isFinite(minZ) ? minZ : pos[2]),
  }
}

export interface PrepareStageProps {
  mmToScene: number
}

export function PrepareStage({ mmToScene }: PrepareStageProps) {
  const bedSize = useSimStore((s) => s.sliceParams.bed_size_xy)
  const printRadius = useSimStore((s) => s.sliceParams.print_radius)
  const amplitude = useSimStore((s) => s.sliceParams.amplitude)
  const frequency = useSimStore((s) => s.sliceParams.frequency)
  const layerCount = useSimStore((s) => s.sliceParams.layer_count)
  const layerHeight = useSimStore((s) => s.sliceParams.layer_height)
  const partPosition = useSimStore((s) => s.sliceParams.part_position)
  const partRotationDeg = useSimStore((s) => s.sliceParams.part_rotation_deg)
  const partScale = useSimStore((s) => s.sliceParams.part_scale)
  const uploadedGeometry = useSimStore((s) => s.uploadedGeometry)
  const transformMode = useSimStore((s) => s.transformMode)
  const showPrepareToolpath = useSimStore((s) => s.showPrepareToolpath)
  const hasSlice = useSimStore((s) => Boolean(s.data && s.data.segments.length > 0))

  const setPartTransform = useSimStore((s) => s.setPartTransform)
  const setPartBounds = useSimStore((s) => s.setPartBounds)

  const [partGroup, setPartGroup] = useState<THREE.Group | null>(null)
  const [uploadedMesh, setUploadedMesh] = useState<{
    uploadId: string
    geometry: THREE.BufferGeometry
  } | null>(null)
  const isDraggingRef = useRef(false)

  // Load normalized binary STL from backend whenever a user geometry is uploaded
  useEffect(() => {
    const uploadId = uploadedGeometry?.upload_id
    if (!uploadId) return

    let cancelled = false
    let loadedGeo: THREE.BufferGeometry | null = null
    const loader = new STLLoader()

    async function loadMesh(targetId: string) {
      try {
        const res = await fetch(`${API_BASE_URL}/api/upload/${targetId}/mesh`)
        if (!res.ok) return
        const buf = await res.arrayBuffer()
        if (cancelled) return
        const parsed = loader.parse(buf)
        parsed.computeVertexNormals()
        parsed.computeBoundingBox()
        loadedGeo = parsed
        setUploadedMesh({ uploadId: targetId, geometry: parsed })
      } catch {
        // Fallback to parametric shell if mesh fetch fails
      }
    }

    void loadMesh(uploadId)
    return () => {
      cancelled = true
      loadedGeo?.dispose()
    }
  }, [uploadedGeometry?.upload_id])

  const uploadedStlGeo =
    uploadedGeometry?.upload_id &&
    uploadedMesh?.uploadId === uploadedGeometry.upload_id
      ? uploadedMesh.geometry
      : null

  const parametricGeo = useMemo(
    () =>
      buildParametricPreviewGeometry(
        printRadius,
        amplitude,
        frequency,
        layerCount,
        layerHeight,
      ),
    [printRadius, amplitude, frequency, layerCount, layerHeight],
  )

  useEffect(() => {
    return () => {
      parametricGeo.dispose()
    }
  }, [parametricGeo])

  const activeGeo = uploadedStlGeo ?? parametricGeo
  const halfBed = bedSize * 0.5
  const halfScene = (bedSize * mmToScene) / 2

  // Sync store transform -> Three.js group when not actively dragging the gizmo
  useEffect(() => {
    if (!partGroup || isDraggingRef.current) return
    partGroup.position.set(
      halfBed + partPosition[0],
      halfBed + partPosition[1],
      partPosition[2],
    )
    partGroup.rotation.set(
      partRotationDeg[0] * DEG2RAD,
      partRotationDeg[1] * DEG2RAD,
      partRotationDeg[2] * DEG2RAD,
      'XYZ',
    )
    partGroup.scale.set(partScale[0], partScale[1], partScale[2])
    partGroup.updateMatrixWorld(true)
  }, [partGroup, halfBed, partPosition, partRotationDeg, partScale])

  // Recompute live X x Y x Z mm dimensions & minZ whenever geometry or transform changes
  useEffect(() => {
    const { bboxMm, minZMm } = computeLocalTransformedBounds(
      activeGeo,
      partPosition,
      partRotationDeg,
      partScale,
    )
    setPartBounds(bboxMm, minZMm)
  }, [activeGeo, partPosition, partRotationDeg, partScale, setPartBounds])

  const handleObjectChange = useCallback(() => {
    if (!partGroup) return
    const nextPos: Vec3 = [
      round2(partGroup.position.x - halfBed),
      round2(partGroup.position.y - halfBed),
      round2(partGroup.position.z),
    ]
    const nextRot: Vec3 = [
      round2(partGroup.rotation.x * RAD2DEG),
      round2(partGroup.rotation.y * RAD2DEG),
      round2(partGroup.rotation.z * RAD2DEG),
    ]
    const nextScale: Vec3 = [
      round2(Math.min(Math.max(partGroup.scale.x, 0.1), 10)),
      round2(Math.min(Math.max(partGroup.scale.y, 0.1), 10)),
      round2(Math.min(Math.max(partGroup.scale.z, 0.1), 10)),
    ]
    // Clamp gizmo scale directly if user dragged near zero
    partGroup.scale.set(nextScale[0], nextScale[1], nextScale[2])

    setPartTransform({
      part_position: nextPos,
      part_rotation_deg: nextRot,
      part_scale: nextScale,
    })
  }, [partGroup, halfBed, setPartTransform])

  const showingToolpathOverlay = hasSlice && showPrepareToolpath

  return (
    <>
      {/* Printer Z-up mm coordinate root for clean build plate, part preview, and sliced toolpath */}
      <group
        rotation={[-Math.PI / 2, 0, 0]}
        position={[-halfScene, 0, halfScene]}
        scale={mmToScene}
      >
        <HeatedBedPlate bedSize={bedSize} cleanOnly />

        {/* Interactive transformable part mesh */}
        <group ref={setPartGroup}>
          <mesh geometry={activeGeo} castShadow receiveShadow>
            <meshStandardMaterial
              color={uploadedStlGeo ? '#38bdf8' : '#64748b'}
              roughness={0.42}
              metalness={0.18}
              transparent
              opacity={showingToolpathOverlay ? 0.32 : 0.86}
              depthWrite={!showingToolpathOverlay}
            />
          </mesh>
        </group>

        {/* Full sliced toolpath & support structure preview on the build plate */}
        {showingToolpathOverlay && <ToolpathRenderer previewAll />}
      </group>

      {/* World-space TransformControls gizmo attached directly to partGroup */}
      {partGroup && (
        <TransformControls
          object={partGroup}
          mode={transformMode}
          size={0.78}
          onMouseDown={() => {
            isDraggingRef.current = true
          }}
          onMouseUp={() => {
            isDraggingRef.current = false
            handleObjectChange()
          }}
          onObjectChange={() => {
            if (isDraggingRef.current) {
              handleObjectChange()
            }
          }}
        />
      )}
    </>
  )
}

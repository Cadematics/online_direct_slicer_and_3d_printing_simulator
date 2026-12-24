import { useFrame } from '@react-three/fiber'
import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import * as THREE from 'three'
import { useSimStore } from '../store/useSimStore'
import type { Segment } from '../types/slicer'
import { sampleColormap } from '../utils/colormaps'

const EMPTY_SEGMENTS: Segment[] = []
const COLLISION_COLOR = new THREE.Color('#ef4444')
const SUPPORT_COLOR = new THREE.Color('#b48a5a')
const SAFE_TRAVEL_COLOR = new THREE.Color('#94a3b8')

interface PrecomputedToolpath {
  extrusionCount: number
  beadIndices: Int32Array
  /** Maps any global segment index -> number of non-travel beads printed up to and including it. */
  beadCountUpToSegment: Int32Array
  /** Maps any global segment index -> number of travel moves up to and including it. */
  travelCountUpToSegment: Int32Array
  centerlineGeo: THREE.BufferGeometry
  travelGeo: THREE.BufferGeometry
  travelCount: number
}

export interface ToolpathRendererProps {
  previewAll?: boolean
}

export function ToolpathRenderer({
  previewAll = false,
}: ToolpathRendererProps = {}) {
  const segments = useSimStore((s) => s.data?.segments) ?? EMPTY_SEGMENTS
  const renderMode = useSimStore((s) => s.renderMode)
  const showTravels = useSimStore((s) => s.showTravels)

  const instancedMeshRef = useRef<THREE.InstancedMesh>(null)

  // Shared unit cylinder primitive (height=1 along +Y, diameter=1 in X/Z)
  const beadGeometry = useMemo(() => {
    return new THREE.CylinderGeometry(0.5, 0.5, 1.0, 10, 1, false)
  }, [])

  useEffect(() => {
    return () => {
      beadGeometry.dispose()
    }
  }, [beadGeometry])

  // Precompute lookup tables and line geometries once per slice response
  const precomputed = useMemo<PrecomputedToolpath>(() => {
    const n = segments.length
    const beadCountUpToSegment = new Int32Array(n)
    const travelCountUpToSegment = new Int32Array(n)
    const beadIndicesList: number[] = []

    const centerlinePositions: number[] = []
    const centerlineColors: number[] = []
    const travelPositions: number[] = []
    const travelColors: number[] = []
    const travelLineDistances: number[] = []

    const color = new THREE.Color()
    let beadCount = 0
    let travelCount = 0

    for (let i = 0; i < n; i++) {
      const seg = segments[i]
      if (seg.is_travel) {
        travelCount += 1
        travelPositions.push(
          seg.p0[0],
          seg.p0[1],
          seg.p0[2],
          seg.p1[0],
          seg.p1[1],
          seg.p1[2],
        )
        const tCol = seg.has_collision ? COLLISION_COLOR : SAFE_TRAVEL_COLOR
        travelColors.push(
          tCol.r,
          tCol.g,
          tCol.b,
          tCol.r,
          tCol.g,
          tCol.b,
        )
        const dist = Math.hypot(
          seg.p1[0] - seg.p0[0],
          seg.p1[1] - seg.p0[1],
          seg.p1[2] - seg.p0[2],
        )
        travelLineDistances.push(0, dist)
      } else {
        beadIndicesList.push(i)
        beadCount += 1

        centerlinePositions.push(
          seg.p0[0],
          seg.p0[1],
          seg.p0[2],
          seg.p1[0],
          seg.p1[1],
          seg.p1[2],
        )
        if (seg.has_collision) {
          color.copy(COLLISION_COLOR)
        } else if (seg.is_support) {
          color.copy(SUPPORT_COLOR)
        } else {
          sampleColormap(seg.field_val, color, 'viridis')
        }
        centerlineColors.push(
          color.r,
          color.g,
          color.b,
          color.r,
          color.g,
          color.b,
        )
      }

      beadCountUpToSegment[i] = beadCount
      travelCountUpToSegment[i] = travelCount
    }

    const centerlineGeo = new THREE.BufferGeometry()
    centerlineGeo.setAttribute(
      'position',
      new THREE.Float32BufferAttribute(centerlinePositions, 3),
    )
    centerlineGeo.setAttribute(
      'color',
      new THREE.Float32BufferAttribute(centerlineColors, 3),
    )

    const travelGeo = new THREE.BufferGeometry()
    travelGeo.setAttribute(
      'position',
      new THREE.Float32BufferAttribute(travelPositions, 3),
    )
    travelGeo.setAttribute(
      'color',
      new THREE.Float32BufferAttribute(travelColors, 3),
    )
    travelGeo.setAttribute(
      'lineDistance',
      new THREE.Float32BufferAttribute(travelLineDistances, 1),
    )

    return {
      extrusionCount: beadCount,
      beadIndices: Int32Array.from(beadIndicesList),
      beadCountUpToSegment,
      travelCountUpToSegment,
      centerlineGeo,
      travelGeo,
      travelCount,
    }
  }, [segments])

  useEffect(() => {
    return () => {
      precomputed.centerlineGeo.dispose()
      precomputed.travelGeo.dispose()
    }
  }, [precomputed])

  // Populate InstancedMesh transform matrices and Viridis instance colors once per slice
  useLayoutEffect(() => {
    const mesh = instancedMeshRef.current
    if (!mesh || precomputed.extrusionCount === 0) return

    const p0 = new THREE.Vector3()
    const p1 = new THREE.Vector3()
    const mid = new THREE.Vector3()
    const tangent = new THREE.Vector3()
    const normalRaw = new THREE.Vector3()
    const binormal = new THREE.Vector3()
    const normalOrtho = new THREE.Vector3()
    const scaleVec = new THREE.Vector3()
    const matrix = new THREE.Matrix4()
    const color = new THREE.Color()

    for (let instanceIdx = 0; instanceIdx < precomputed.extrusionCount; instanceIdx++) {
      const seg = segments[precomputed.beadIndices[instanceIdx]]

      p0.set(seg.p0[0], seg.p0[1], seg.p0[2])
      p1.set(seg.p1[0], seg.p1[1], seg.p1[2])

      tangent.subVectors(p1, p0)
      const segLength = tangent.length()
      if (segLength <= 1e-6) {
        matrix.makeScale(0, 0, 0)
        mesh.setMatrixAt(instanceIdx, matrix)
        continue
      }
      tangent.divideScalar(segLength)

      normalRaw.set(seg.normal[0], seg.normal[1], seg.normal[2])
      if (normalRaw.lengthSq() <= 1e-8) {
        normalRaw.set(0, 0, 1)
      } else {
        normalRaw.normalize()
      }

      // Build right-handed orthonormal frame:
      //   X = binormal (bead width), Y = tangent (bead length), Z = surface normal (bead height)
      binormal.crossVectors(tangent, normalRaw)
      if (binormal.lengthSq() <= 1e-8) {
        const fallback = Math.abs(tangent.x) < 0.9
          ? new THREE.Vector3(1, 0, 0)
          : new THREE.Vector3(0, 1, 0)
        binormal.crossVectors(tangent, fallback)
      }
      binormal.normalize()
      normalOrtho.crossVectors(binormal, tangent).normalize()

      mid.addVectors(p0, p1).multiplyScalar(0.5)

      // Slight length overlap welds angled segments smoothly around tight curves
      const width = Math.max(seg.width, 0.05)
      const height = Math.max(seg.height, 0.02)
      const beadLength = segLength + width * 0.22

      matrix.makeBasis(binormal, tangent, normalOrtho)
      scaleVec.set(width, beadLength, height)
      matrix.scale(scaleVec)
      matrix.setPosition(mid)

      mesh.setMatrixAt(instanceIdx, matrix)

      if (seg.has_collision) {
        color.copy(COLLISION_COLOR)
      } else if (seg.is_support) {
        color.copy(SUPPORT_COLOR)
      } else {
        sampleColormap(seg.field_val, color, 'viridis')
      }
      mesh.setColorAt(instanceIdx, color)
    }

    mesh.instanceMatrix.needsUpdate = true
    if (mesh.instanceColor) {
      mesh.instanceColor.needsUpdate = true
    }

    // Initialize visible count immediately to match previewAll or current playback position
    if (previewAll) {
      mesh.count = precomputed.extrusionCount
      precomputed.centerlineGeo.setDrawRange(0, precomputed.extrusionCount * 2)
      precomputed.travelGeo.setDrawRange(0, precomputed.travelCount * 2)
    } else {
      const { activeSegmentIndex, currentTime } = useSimStore.getState()
      const initialCount =
        currentTime <= 0
          ? 0
          : (precomputed.beadCountUpToSegment[
              Math.min(activeSegmentIndex, segments.length - 1)
            ] ?? 0)
      mesh.count = initialCount
    }
  }, [segments, precomputed, previewAll])

  // Sync visible bead count & line draw ranges inside useFrame with zero geometry rebuilds
  useFrame(() => {
    const n = segments.length
    if (n === 0) return

    if (previewAll) {
      if (instancedMeshRef.current) {
        instancedMeshRef.current.count = precomputed.extrusionCount
      }
      precomputed.centerlineGeo.setDrawRange(0, precomputed.extrusionCount * 2)
      if (showTravels && precomputed.travelCount > 0) {
        precomputed.travelGeo.setDrawRange(0, precomputed.travelCount * 2)
      }
      return
    }

    const { activeSegmentIndex, currentTime } = useSimStore.getState()
    const clampedIdx = Math.min(Math.max(activeSegmentIndex, 0), n - 1)

    const visibleBeads =
      currentTime <= 0 ? 0 : precomputed.beadCountUpToSegment[clampedIdx]

    if (instancedMeshRef.current) {
      instancedMeshRef.current.count = Math.min(
        visibleBeads,
        precomputed.extrusionCount,
      )
    }

    precomputed.centerlineGeo.setDrawRange(0, visibleBeads * 2)

    if (showTravels && precomputed.travelCount > 0) {
      const visibleTravels =
        currentTime <= 0 ? 0 : precomputed.travelCountUpToSegment[clampedIdx]
      precomputed.travelGeo.setDrawRange(0, visibleTravels * 2)
    }
  })

  if (segments.length === 0) return null

  return (
    <group>
      {precomputed.extrusionCount > 0 && (
        <instancedMesh
          key={`beads-${precomputed.extrusionCount}`}
          ref={instancedMeshRef}
          args={[beadGeometry, undefined, precomputed.extrusionCount]}
          visible={renderMode === 'beads'}
          frustumCulled={false}
          castShadow
          receiveShadow
        >
          <meshStandardMaterial
            color="#ffffff"
            roughness={0.38}
            metalness={0.14}
          />
        </instancedMesh>
      )}

      <lineSegments
        geometry={precomputed.centerlineGeo}
        visible={renderMode === 'centerlines'}
        frustumCulled={false}
      >
        <lineBasicMaterial vertexColors />
      </lineSegments>

      {precomputed.travelCount > 0 && (
        <lineSegments
          geometry={precomputed.travelGeo}
          visible={showTravels}
          frustumCulled={false}
        >
          <lineDashedMaterial
            vertexColors
            dashSize={2.0}
            gapSize={2.0}
            transparent
            opacity={0.55}
          />
        </lineSegments>
      )}
    </group>
  )
}

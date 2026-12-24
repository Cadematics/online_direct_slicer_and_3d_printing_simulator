import * as THREE from 'three'

// Perceptually uniform Matplotlib Viridis control points (sRGB in [0, 1])
const VIRIDIS_STOPS: readonly [number, number, number][] = [
  [0.267004, 0.004874, 0.329415],
  [0.282623, 0.140926, 0.457517],
  [0.253935, 0.265254, 0.529983],
  [0.206756, 0.371758, 0.553117],
  [0.163625, 0.471133, 0.558148],
  [0.127568, 0.566949, 0.550556],
  [0.134692, 0.658636, 0.517649],
  [0.266941, 0.748751, 0.440573],
  [0.477504, 0.821444, 0.318195],
  [0.741388, 0.873449, 0.149561],
  [0.993248, 0.906157, 0.143936],
]

// Google AI Turbo control points (high-contrast rainbow alternative)
const TURBO_STOPS: readonly [number, number, number][] = [
  [0.18995, 0.07176, 0.23217],
  [0.27628, 0.42118, 0.89123],
  [0.15844, 0.73551, 0.92305],
  [0.19659, 0.94901, 0.59466],
  [0.64362, 0.98999, 0.23356],
  [0.93301, 0.81236, 0.22667],
  [0.9836, 0.49291, 0.12849],
  [0.81608, 0.18462, 0.01809],
  [0.4796, 0.01583, 0.01055],
]

export type ColormapName = 'viridis' | 'turbo'

function sampleStops(
  stops: readonly [number, number, number][],
  t: number,
  target: THREE.Color,
): THREE.Color {
  const clamped = Math.min(Math.max(t, 0), 1)
  const scaled = clamped * (stops.length - 1)
  const idx = Math.min(Math.floor(scaled), stops.length - 2)
  const frac = scaled - idx

  const c0 = stops[idx]
  const c1 = stops[idx + 1]

  const r = c0[0] + (c1[0] - c0[0]) * frac
  const g = c0[1] + (c1[1] - c0[1]) * frac
  const b = c0[2] + (c1[2] - c0[2]) * frac

  return target.setRGB(r, g, b, THREE.SRGBColorSpace)
}

/**
 * Sample a perceptually uniform colormap in [0, 1] into a Three.js Color.
 */
export function sampleColormap(
  value: number,
  target: THREE.Color,
  map: ColormapName = 'viridis',
): THREE.Color {
  return sampleStops(map === 'turbo' ? TURBO_STOPS : VIRIDIS_STOPS, value, target)
}

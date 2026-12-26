// Prepare a projected_2d portrait before issuance. The caller signs the
// skeleton with create_iris_skin, mints each entry with mint_asset and
// applies the corresponding MountSpec. These inputs are not signed state.
// Keep the resulting skin unchanged for all viewports and lens changes.
import { outfit } from "./look/portrait.mjs";

const halfCanvas = 150; // Portrait coordinates run from 0 to 300.
const units = 200; // The projection uses a centered 400-unit square, y up.
const ratio = units / halfCanvas;
const fullEyeHalfWidth = 14.13;
const eyeHalfHeight = 33;

const snap = (n) => Number(n.toFixed(6));
const angle = (cosine) => snap(Math.acos(cosine) * 180 / Math.PI);

// Under orthographic projection Rz * Ry * Rx scales one axis by cos(theta).
// Only one tilt is nonzero, so there is no shear. This encodes flat art,
// not an anatomical pose for a 3D model.
function planar(sx, sy) {
  const scale = Math.max(sx, sy);
  return {
    x: 0, y: 0, z: 0,
    rx_deg: angle(sy / scale), ry_deg: angle(sx / scale), rz_deg: 0,
    scale: snap(scale),
  };
}

// Pass the outfit's instance_seed (e.g. derive(seed_hex, "portrait")).
// Part replacements in the same pose reuse the structural mount transform.
// A different head pose needs a new layout before signing.
export function createPortraitPlan(outfitSeed, mascot = false) {
  if (typeof mascot !== "boolean") throw new TypeError("mascot must be boolean");
  const pose = outfit(outfitSeed, mascot);
  // The mascot viewBox starts at (-150, -174).
  const [x, y, sx, sy] = pose.head ?? [150, 174, 1, 1];
  const center = {
    name: "optic_core", parent: "root", ...planar(1, 1),
    x: snap((x - halfCanvas) / halfCanvas),
    y: snap((halfCanvas - y) / halfCanvas),
    rz_deg: snap(-pose.tilt),
  };

  // Match portraitSvg's full-size outer width. The runtime widens eyes
  // below 48px without changing the signed frames. Depth is already 55.
  const width = 0.18 * pose.width + 0.82 * pose.height * sy / sx / 2.75;
  const eye = planar(
    ratio * sx * width / (2 * fullEyeHalfWidth),
    ratio * sy * pose.height / (2 * eyeHalfHeight),
  );
  const offset = snap(pose.gap * sx / (2 * halfCanvas));
  const optical_frames = ["optic_0", "optic_1"];
  const frames = [
    { name: "root", parent: null, ...planar(1, 1) },
    center,
    ...optical_frames.map((name, i) => ({
      name, parent: center.name, ...eye, x: i === 0 ? -offset : offset,
    })),
  ];

  // Apply the head transform once, outside each layer's local jitter.
  // Lens assets instead use their eye_targets and an identity transform.
  // Gallery IDs identify parts within one outfit. A shared inventory must
  // map them to unique mint IDs in both arrays before accepting new instances.
  const head = planar(ratio * sx, ratio * sy);
  return {
    skeleton_3d: { frames, optical_frames },
    assets: pose.assets.map(({ id, instance_seed, layers }) => ({
      asset_id: id, instance_seed, descriptor: { layers },
    })),
    mounts: pose.assets.map(({ id }) => ({
      asset_id: id, frame_name: center.name, transform: { ...head },
      blend_mode: "normal", opacity: 1,
    })),
  };
}

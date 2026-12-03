package com.cubeon.client.cosmetics;

import java.util.concurrent.ThreadLocalRandom;

/** Tick-based cosmetic poses shared by all Minecraft render APIs.
 * Cached rest geometry and UVs are never changed. One scratch quad per draw
 * avoids allocating thousands of vertices or rebuilding feather meshes each frame.
 */
public final class CosmeticAnimation {
    private static final float TAU = (float) (Math.PI * 2);
    private static final float AURA_LAP_SECONDS = 5f;
    private static final float HEAD_GATHER_INTERVAL_SECONDS = 60f;
    private CosmeticAnimation() { }

    /** Seconds come from interpolated entity age, so pause freezes animation. */
    public static Frame sample(float seconds, float movement, boolean gliding) {
        float t = Float.isFinite(seconds) ? seconds : 0;
        float move = Float.isFinite(movement) ? Math.max(0, Math.min(1, movement)) : 0;
        return new Frame(t, move, gliding ? 1 : 0, 0, t * 2.6f % TAU, -1, null);
    }

    /** Render-local response smoothing; no timer, global map or background work. */
    public static final class Tracker {
        private float previous = Float.NaN, movement, flight, sprint, phase;
        private float nextAuraLap;
        private CosmeticCatalog.Item orbitalAura;

        public Frame sample(float seconds, float targetMovement, boolean gliding) {
            return sample(seconds, targetMovement, gliding, false);
        }

        /** Frequency follows sprinting without ever multiplying age by a changing speed. */
        public Frame sample(float seconds, float targetMovement, boolean gliding, boolean sprinting) {
            return sample(seconds, targetMovement, gliding, sprinting, -1);
        }

        public Frame sample(float seconds, float targetMovement, boolean gliding,
                            boolean sprinting, float dragonElapsed) {
            return sample(seconds, targetMovement, gliding, sprinting, dragonElapsed, null);
        }

        public Frame sample(float seconds, float targetMovement, boolean gliding,
                            boolean sprinting, float dragonElapsed, CosmeticCatalog.Item auraItem) {
            float t = Float.isFinite(seconds) ? seconds : 0;
            float target = Float.isFinite(targetMovement)
                    ? Math.max(0, Math.min(1, targetMovement)) : 0;
            if (!Float.isFinite(previous) || t < previous || t - previous > 1) {
                movement = target;
                flight = gliding ? 1 : 0;
                sprint = sprinting ? 1 : 0;
                phase = t * 2.6f % TAU;
            } else {
                float elapsed = t - previous;
                float blend = 1 - (float) Math.exp(-elapsed * 8);
                movement += (target - movement) * blend;
                flight += ((gliding ? 1 : 0) - flight) * blend;
                float goal = sprinting ? 1 : 0;
                float response = 1 - (float) Math.exp(-elapsed * 4);
                // Exact integral of the easing curve: consistent at every frame rate.
                phase += 2.6f * elapsed + 4.4f * (goal * elapsed
                        + (sprint - goal) * response / 4);
                phase %= TAU;
                sprint += (goal - sprint) * response;
            }
            AuraLap auraLap = sampleAuraLap(t, auraItem);
            previous = t;
            return new Frame(t, movement, flight, sprint, phase, dragonElapsed, auraLap);
        }

        private AuraLap sampleAuraLap(float time, CosmeticCatalog.Item item) {
            if (item == null || !item.orbitalBurst) {
                orbitalAura = null;
                return null;
            }
            if (item != orbitalAura || time < previous
                    || (!item.headGather && time >= nextAuraLap + AURA_LAP_SECONDS)) {
                orbitalAura = item;
                nextAuraLap = time + (item.headGather ? HEAD_GATHER_INTERVAL_SECONDS
                        : 45 + 30 * ThreadLocalRandom.current().nextFloat());
            }
            float elapsed = time - nextAuraLap;
            if (item.headGather) elapsed %= HEAD_GATHER_INTERVAL_SECONDS;
            float progress = elapsed / AURA_LAP_SECONDS;
            return progress > 0 && progress < 1 ? new AuraLap(progress, item.headGather) : null;
        }

        /** Null denotes the cached rest pose; no Frame or transforms are allocated. */
        public Frame disabled() {
            previous = Float.NaN;
            orbitalAura = null;
            return null;
        }
    }

    public static final class Frame {
        private final Transform body, head, leftWing, rightWing, pack, aura, orbit, flutterLeft, flutterRight;
        private final float time, movement, flight, sprinting, wingPhase, dragon, hover;
        private final float[] feathers;
        private final CosmeticCatalog.Item featherItem;
        private final Transform floatingHead;
        private final float floatingHover;
        private final OrbitPose[] orbitPoses;
        private final SpiralPose[] spiralPoses;
        private final AuraLap auraLap;

        private Frame(float t, float move, float gliding, float sprint, float phase,
                      float dragonElapsed, AuraLap auraLap) {
            time = t; movement = move; flight = gliding; sprinting = sprint;
            this.auraLap = auraLap;
            hover = .12f * sin(t * 1.8f);
            aura = new Transform(0, t * .8f % TAU, 0, 1);
            orbit = new Transform(0, t * .28f % TAU, 0, 1);
            float flutter = .28f * sin(t * 5.2f) + .04f * sin(t * 10.4f - .5f);
            flutterLeft = new Transform(0, flutter, 0, 1);
            flutterRight = new Transform(0, -flutter, 0, 1);
            wingPhase = phase; dragon = dragonElapsed; feathers = null; featherItem = null;
            floatingHead = null; floatingHover = hover; orbitPoses = null; spiralPoses = null;
            float breath = 0.018f * sin(t * 2.2f);
            body = new Transform(0, 0, 0.012f * sin(t * 1.1f)
                    + move * 0.025f * sin(t * 9), 1 + breath);
            // A slow glance, a smaller secondary nod and a quiet head tilt.
            head = new Transform(0.09f * sin(t * 1.7f),
                    0.23f * sin(t * 0.8f) + 0.06f * sin(t * 2.1f),
                    0.06f * sin(t * 1.3f), 1);
            // The shoulder stroke is the parent of independently bending feathers.
            // Quiet, slightly asymmetric down/up strokes with a delayed tip lift.
            // Idle ~0.4 beats/sec, sprint ~1.1; flight spreads the wings with
            // slower lifting strokes. The eased flight weight keeps takeoff smooth.
            float stroke = sin(phase) + 0.12f * sin(phase * 2);
            float beat = stroke * (0.07f + sprint * 0.045f);
            float sweep = (0.36f + beat) * (1 - gliding)
                    + (0.12f + 0.045f * sin(t * 4.2f)) * gliding;
            float lift = (-0.05f + (0.028f + sprint * 0.012f)
                    * sin(phase - 0.45f)) * (1 - gliding)
                    + (-0.10f + (0.14f + move * 0.035f)
                        * sin(t * 4.2f - 0.45f)) * gliding;
            float pitch = 0.035f * sin(t * 4.2f - 0.8f) * gliding;
            if (Float.isFinite(dragonElapsed) && dragonElapsed >= 0 && dragonElapsed < WingAction.DURATION) {
                // Spread and lift first, then three sweeping dragon-like beats.
                // Smooth entry/exit blends back into the uninterrupted idle phase.
                float weight = smooth(dragonElapsed / 0.35f)
                        * smooth((WingAction.DURATION - dragonElapsed) / 0.65f);
                float beatPhase = Math.max(0, dragonElapsed - 0.35f) * 7.1f;
                float dragonSweep = 0.10f + 0.09f * sin(beatPhase - 0.4f);
                float dragonLift = -0.12f - 0.43f * (float) Math.cos(beatPhase)
                        - 0.08f * sin(beatPhase * 2);
                sweep += (dragonSweep - sweep) * weight;
                lift += (dragonLift - lift) * weight;
                pitch += (0.10f + 0.13f * sin(beatPhase - 0.5f) - pitch) * weight;
            }
            leftWing = new Transform(pitch, -sweep, lift, 1);
            rightWing = new Transform(pitch, sweep, -lift, 1);
            // A backpack follows the wearer, rather than breathing like a pet.
            pack = new Transform(move * 0.025f * sin(t * 9),
                    move * 0.035f * sin(t * 8), 0, 1);
        }

        private Frame(Frame source, CosmeticCatalog.Item item) {
            body = source.body; head = source.head; leftWing = source.leftWing;
            rightWing = source.rightWing; pack = source.pack; aura = source.aura;
            orbit = source.orbit; flutterLeft = source.flutterLeft; flutterRight = source.flutterRight;
            auraLap = source.auraLap;
            time = source.time; movement = source.movement; flight = source.flight;
            hover = source.hover;
            sprinting = source.sprinting; wingPhase = source.wingPhase; dragon = source.dragon;
            featherItem = item;
            floatingHead = item.floatingHead
                    ? new Transform(.025f * sin(time * .9f), .16f * sin(time * .6f), .025f * sin(time * 1.2f), 1) : null;
            floatingHover = item.floatingHead ? .5f * sin(time * 1.8f) + .08f * sin(time * .6f) : hover;
            int rigs = item.orbitRigs.size();
            orbitPoses = rigs == 0 || item.orbitalBurst ? null : new OrbitPose[rigs];
            spiralPoses = rigs == 0 || !item.orbitalBurst ? null : new SpiralPose[rigs];
            if (orbitPoses != null)
                for (int i = 0; i < orbitPoses.length; i++) orbitPoses[i] = new OrbitPose(time, i);
            if (spiralPoses != null) {
                for (int i = 0; i < spiralPoses.length; i++) {
                    var pivot = item.orbitRigs.get(i);
                    spiralPoses[i] = item.headGather ? SpiralPose.glyph(time, i, pivot, auraLap)
                            : new SpiralPose(time, i, pivot);
                }
            }
            feathers = new float[item.feathers.size() * 3];
            float action = item.wingFlare && Float.isFinite(dragon) && dragon >= 0 && dragon < WingAction.DURATION
                    ? smooth(dragon / .35f) * smooth((WingAction.DURATION - dragon) / .65f) : 0;
            float beat = Math.max(0, dragon - .35f) * 7.1f;
            for (int j = 0; j < item.feathers.size(); j++) {
                // Delayed recoil, a smaller vane twist and a gentle fan opening.
                // Root weights vanish; distal weights grow quadratically along each feather.
                float lag = .18f + j * .19f;
                float phase = wingPhase - lag;
                float bend = (.025f + sprinting * .02f) * sin(phase)
                        + .007f * sin(phase * 2 - .6f);
                bend = bend * (1 - flight) + .035f * sin(time * 4.2f - lag) * flight;
                float fan = (.007f + sprinting * .004f) * sin(phase - .8f);
                float twist = (.045f + sprinting * .025f) * sin(phase - .4f);
                fan = fan * (1 - flight) + .012f * sin(time * 4.2f - lag - .8f) * flight;
                twist = twist * (1 - flight) + .075f * sin(time * 4.2f - lag - .4f) * flight;
                bend += (.16f * sin(beat - lag) + .025f * sin(beat * 2 - lag) - bend) * action;
                fan += (.034f * sin(beat - lag - .8f) - fan) * action;
                twist += (.20f * sin(beat - lag - .4f) - twist) * action;
                feathers[j*3] = bend; feathers[j*3+1] = fan; feathers[j*3+2] = twist;
            }
        }

        /** Prepare once per selected item, before submission. Snapshots stay immutable. */
        public Frame forItem(CosmeticCatalog.Item item) {
            // A just-swapped Small selection must ignore an already-captured Giant flare,
            // even before the next input tick cancels it.
            if (!item.wingFlare && Float.isFinite(dragon) && dragon >= 0 && dragon < WingAction.DURATION)
                return new Frame(time, movement, flight, sprinting, wingPhase, -1, auraLap).forItem(item);
            return item == featherItem || item.feathers.isEmpty() && !item.floatingHead && item.orbitRigs.isEmpty()
                    && !(item.orbitalBurst && auraLap != null)
                    ? this : new Frame(this, item);
        }
    }

    /** Rush through the middle of the lap and coast back into the idle pose. */
    private static final class AuraLap {
        final LapOrb left, right;
        final float progress, surge;

        AuraLap(float progress, boolean headGather) {
            this.progress = progress;
            float eased = smooth(progress);
            if (headGather) {
                // Two extra revolutions end on the uninterrupted idle phase.
                surge = TAU * 2 * eased;
                left = right = null;
                return;
            }
            surge = 0;
            float angle = TAU * (.32f * eased + .68f * smooth(eased));
            float pulse = sin(progress * TAU / 2);
            pulse *= pulse;
            left = new LapOrb(angle, pulse, -1);
            right = new LapOrb(angle, pulse, 1);
        }
    }

    private static final class LapOrb {
        final Transform sweep, tumble;
        final float radius, lift, scale;

        LapOrb(float angle, float pulse, int side) {
            float chase = sin(angle + .65f) * side;
            sweep = new Transform(0, angle + .20f * pulse * chase, 0, 1);
            tumble = new Transform(pulse * (.24f + .32f * chase),
                    .38f * pulse * sin(angle * 2) * side, pulse * (.18f + .30f * chase) * side, 1);
            radius = 1 + pulse * (.25f + .11f * chase);
            lift = pulse * (-2.3f + 2.9f * chase);
            scale = 1 + pulse * (.13f - .08f * chase);
        }
    }

    /** Adjacent spirals counter-rotate and drift between heights without a reset. */
    private static final class SpiralPose {
        final Transform turn, facing;
        final float lift, radialOffset, scale;

        SpiralPose(float seconds, int rig, CosmeticCatalog.OrbitRig pivot) {
            facing = null;
            scale = 1;
            int band = rig % 4;
            float direction = (band & 1) == 0 ? 1 : -1;
            float azimuth = seconds * (.52f + band * .035f);
            float vertical = sin(seconds * (.56f + band * .035f) + band * .24f);
            float headReach = Math.max(0, 12 - pivot.y);
            // Model Y increases downward. The lower spirals start by drifting down.
            lift = -.86f * headReach + (band < 2 ? -vertical : vertical) * (2.7f + .55f * headReach);
            float drift = sin(seconds * (.49f + band * .02f) + band * .62f);
            float radius = (float) Math.hypot(pivot.x, pivot.z);
            radialOffset = 3.2f * drift * drift / Math.max(1, radius);
            turn = new Transform(0, direction * (azimuth % TAU + .12f * sin(azimuth)), 0, 1);
        }

        private SpiralPose(float yaw, float facingYaw, float lift, float radialOffset, float scale) {
            turn = new Transform(0, yaw, 0, 1);
            facing = new Transform(0, facingYaw, 0, 1);
            this.lift = lift;
            this.radialOffset = radialOffset;
            this.scale = scale;
        }

        static SpiralPose glyph(float time, int index, CosmeticCatalog.OrbitRig pivot, AuraLap lap) {
            float phase = index * 2.399963f;
            float progress = lap == null ? 0 : lap.progress;
            float lag = .04f * (1 + sin(phase));
            float gather = smooth((progress - lag) / .32f) * smooth((1 - progress) / (.47f - lag));
            float surge = lap == null ? 0 : lap.surge;
            float speed = .55f + .19f * sin(phase * .73f);
            float direction = (index & 1) == 0 ? 1 : -1;
            float yaw = direction * (time * speed % TAU + surge);
            float facing = (float) Math.atan2(pivot.x, pivot.z) + .12f * sin(time + phase);
            float radius = (float) Math.hypot(pivot.x, pivot.z);
            // Irrational strides scatter the halo through a volume. Sinusoids of
            // the golden phase aliased (1.31 * 2.399963 ~= PI) and folded the
            // gathered glyphs into two flat rings.
            float cloudRadius = 2.8f + 4.6f * (index * .7548777f % 1);
            float cloudHeight = -22.5f + 10f * (index * .5698403f % 1);
            float bob = 1.2f * sin(time * 1.35f + phase);
            float drift = .65f * sin(time * .92f - phase);
            float lift = bob * (1 - gather) + (cloudHeight - pivot.y) * gather;
            float radialShift = drift * (1 - gather) + (cloudRadius - radius) * gather;
            return new SpiralPose(yaw, facing, lift, radialShift / Math.max(.1f, radius), 1 - .18f * gather);
        }
    }

    /** One coherent pose per butterfly, shared by its body, antennae and wing passes. */
    private static final class OrbitPose {
        final Transform orbit, bank, left, right;
        final float bob, radius;
        OrbitPose(float time, int index) {
            float phase = index * 2.39996f;
            float beat = time * (14.5f + (index % 3) * .8f) + phase;
            float flutter = .62f * sin(beat) + .10f * sin(beat * 2 - .45f);
            left = new Transform(0, -flutter, 0, 1);
            right = new Transform(0, flutter, 0, 1);
            orbit = new Transform(0, time * (.32f + .018f * sin(phase)) % TAU, 0, 1);
            bank = new Transform(.08f * sin(time * 1.6f + phase),
                    .10f * sin(time * .8f + phase), .10f * sin(time * 1.1f + phase), 1);
            bob = .45f * sin(time * 1.4f + phase) + .12f * sin(time * 2.7f + phase * .7f);
            radius = .28f * sin(time * .9f + phase);
        }
    }

    private static float sin(float value) { return (float) Math.sin(value); }

    private static float smooth(float value) {
        float t = Math.max(0, Math.min(1, value));
        return t * t * (3 - 2 * t);
    }

    /** Rotation R_y R_x R_z, followed by a local Y scale. */
    private static final class Transform {
        final float a, b, c, d, e, f, g, h, i, scale;

        Transform(float pitch, float yaw, float roll, float scale) {
            float sx = sin(pitch), cx = (float) Math.cos(pitch);
            float sy = sin(yaw), cy = (float) Math.cos(yaw);
            float sz = sin(roll), cz = (float) Math.cos(roll);
            a = cy * cz + sy * sx * sz; b = -cy * sz + sy * sx * cz; c = sy * cx;
            d = cx * sz; e = cx * cz; f = -sx;
            g = -sy * cz + cy * sx * sz; h = sy * sz + cy * sx * cz; i = cy * cx;
            this.scale = scale;
        }
    }

    /** Reusable posed coordinates in model units; source UVs remain on Quad. */
    public static final class PosedQuad {
        public static final int HALO_SAMPLES = 8;
        public static final int HALO_TINT = 240;

        public final float[] x = new float[4], y = new float[4], z = new float[4];
        public float normalX, normalY, normalZ;
        public float haloX, haloY, haloZ;
        public int haloAlpha;
        private float px, py, pz;
        private Frame offsetsFrame;
        private float[] offsets = new float[0];
        private int[] stamps = new int[0];
        private int stamp;

        /** Each ring visits both posed face edges in consecutive opposite pairs. */
        public void setHaloOffset(int sample) {
            if ((sample & 1) != 0) {
                haloX = -haloX;
                haloY = -haloY;
                haloZ = -haloZ;
                return;
            }
            boolean inner = sample < 4;
            haloAlpha = inner ? 96 : 40;
            int edge = (sample & 2) == 0 ? 1 : 3;
            float dx = x[edge] - x[0], dy = y[edge] - y[0], dz = z[edge] - z[0];
            float length = (float) Math.sqrt(dx * dx + dy * dy + dz * dz);
            float radius = inner ? 0.35f : 0.80f;
            float scale = length > 0.0001f ? radius / length : 0;
            haloX = dx * scale;
            haloY = dy * scale;
            haloZ = dz * scale;
        }

        public void set(CosmeticGeometry.Quad quad, Frame frame) {
            if (frame == null) {
                System.arraycopy(quad.x, 0, x, 0, 4);
                System.arraycopy(quad.y, 0, y, 0, 4);
                System.arraycopy(quad.z, 0, z, 0, 4);
                normalX = quad.normalX; normalY = quad.normalY; normalZ = quad.normalZ;
                return;
            }
            OrbitPose butterfly = frame.orbitPoses != null && quad.orbit >= 0
                    ? frame.orbitPoses[quad.orbit] : null;
            SpiralPose spiral = frame.spiralPoses != null && quad.orbit >= 0
                    ? frame.spiralPoses[quad.orbit] : null;
            Transform inner = switch (quad.motion) {
                case "head", "hover_head" -> frame.head;
                case "wing" -> quad.mirrored ? frame.rightWing : frame.leftWing;
                case "pack" -> frame.pack;
                case "aura" -> frame.aura;
                case "float" -> frame.floatingHead;
                case "orbit_wing_left" -> butterfly == null ? frame.flutterLeft : butterfly.left;
                case "orbit_wing_right" -> butterfly == null ? frame.flutterRight : butterfly.right;
                default -> null;
            };
            boolean pet = "head".equals(quad.motion) || "body".equals(quad.motion)
                    || "hover_body".equals(quad.motion) || "hover_head".equals(quad.motion);
            boolean orbiting = quad.motion.startsWith("orbit");
            LapOrb lap = null;
            if ("aura".equals(quad.motion) && frame.auraLap != null
                    && frame.featherItem != null && frame.featherItem.orbitalBurst) {
                lap = quad.pivotX < 0 ? frame.auraLap.left : frame.auraLap.right;
            }
            boolean feather = quad.feathers != null && frame.feathers != null;
            if (feather && offsetsFrame != frame) {
                offsetsFrame = frame;
                if (stamps.length < quad.featherVertexCount) {
                    stamps = new int[quad.featherVertexCount];
                    offsets = new float[quad.featherVertexCount * 3];
                }
                if (++stamp == 0) { java.util.Arrays.fill(stamps, 0); stamp = 1; }
            }
            for (int vertex = 0; vertex < 4; vertex++) {
                px = quad.x[vertex]; py = quad.y[vertex]; pz = quad.z[vertex];
                if (feather) {
                    var weight = quad.feathers[vertex];
                    float side = quad.mirrored ? -1 : 1;
                    int index = weight.index * 3;
                    if (stamps[weight.index] != stamp) {
                        float dx = 0, dy = 0, dz = 0;
                        for (int j = 0; j < weight.bones.length; j++) {
                            int b = weight.bones[j] * 3, c = j * 4;
                            dz += weight.coefficients[c] * frame.feathers[b]
                                    + weight.coefficients[c+3] * frame.feathers[b+2];
                            dx += weight.coefficients[c+1] * frame.feathers[b+1];
                            dy += weight.coefficients[c+2] * frame.feathers[b+1];
                        }
                        offsets[index] = dx; offsets[index+1] = dy; offsets[index+2] = dz;
                        stamps[weight.index] = stamp;
                    }
                    px += side * offsets[index]; py += offsets[index+1]; pz += offsets[index+2];
                }
                if (inner != null) point(inner, quad.pivotX, quad.pivotY, quad.pivotZ);
                // The head is a child of the breathing body, keeping the neck attached.
                if (pet) point(frame.body,
                        quad.motion.endsWith("body") ? quad.pivotX : quad.parentPivotX,
                        quad.motion.endsWith("body") ? quad.pivotY : quad.parentPivotY,
                        quad.motion.endsWith("body") ? quad.pivotZ : quad.parentPivotZ);
                if (butterfly != null) {
                    point(butterfly.bank, quad.pivotX, quad.pivotY, quad.pivotZ);
                    float radius = (float)Math.hypot(quad.pivotX, quad.pivotZ);
                    if (radius > .001f) {
                        px += butterfly.radius * quad.pivotX / radius;
                        pz += butterfly.radius * quad.pivotZ / radius;
                    }
                }
                if (spiral != null) {
                    if (spiral.facing != null) {
                        scaleAround(quad.pivotX, quad.pivotY, quad.pivotZ, spiral.scale);
                        point(spiral.facing, quad.pivotX, quad.pivotY, quad.pivotZ);
                    }
                    px += quad.pivotX * spiral.radialOffset;
                    pz += quad.pivotZ * spiral.radialOffset;
                    point(spiral.turn, 0, 0, 0);
                    py += spiral.lift;
                } else if (orbiting) {
                    point(butterfly == null ? frame.orbit : butterfly.orbit, 0, -11, 0);
                }
                if (lap != null) {
                    scaleAround(quad.pivotX, quad.pivotY, quad.pivotZ, lap.scale);
                    point(lap.tumble, quad.pivotX, quad.pivotY, quad.pivotZ);
                    px += quad.pivotX * (lap.radius - 1);
                    pz += quad.pivotZ * (lap.radius - 1);
                    point(lap.sweep, 0, 0, 0);
                    py += lap.lift;
                }
                x[vertex] = px; y[vertex] = py; z[vertex] = pz;
                if ("float".equals(quad.motion) || "aura".equals(quad.motion)
                        || quad.motion.startsWith("hover_") || orbiting && spiral == null)
                    y[vertex] += butterfly != null ? butterfly.bob
                            : "float".equals(quad.motion) ? frame.floatingHover : frame.hover;
            }
            if (feather) {
                // Lighting follows the flexed surface. The catalogue's outward winding
                // is opposite the TL->TR cross TL->BL convention used here.
                float ax = x[1]-x[0], ay = y[1]-y[0], az = z[1]-z[0];
                float bx = x[3]-x[0], by = y[3]-y[0], bz = z[3]-z[0];
                px = bz*ay - by*az; py = bx*az - bz*ax; pz = by*ax - bx*ay;
                float length = (float) Math.sqrt(px*px + py*py + pz*pz);
                if (length > .000001f) {
                    normalX = px / length; normalY = py / length; normalZ = pz / length;
                    return;
                }
            }
            px = quad.normalX; py = quad.normalY; pz = quad.normalZ;
            if (inner != null) normal(inner);
            if (pet) normal(frame.body);
            if (butterfly != null) normal(butterfly.bank);
            if (spiral != null) {
                if (spiral.facing != null) normal(spiral.facing);
                normal(spiral.turn);
            } else if (orbiting) normal(butterfly == null ? frame.orbit : butterfly.orbit);
            if (lap != null) {
                normal(lap.tumble);
                normal(lap.sweep);
            }
            float length = (float) Math.sqrt(px * px + py * py + pz * pz);
            normalX = px / length; normalY = py / length; normalZ = pz / length;
        }

        private void scaleAround(float x, float y, float z, float scale) {
            px = x + (px - x) * scale;
            py = y + (py - y) * scale;
            pz = z + (pz - z) * scale;
        }

        private void point(Transform m, float pivotX, float pivotY, float pivotZ) {
            float vx = px - pivotX, vy = (py - pivotY) * m.scale, vz = pz - pivotZ;
            px = pivotX + m.a * vx + m.b * vy + m.c * vz;
            py = pivotY + m.d * vx + m.e * vy + m.f * vz;
            pz = pivotZ + m.g * vx + m.h * vy + m.i * vz;
        }

        private void normal(Transform m) {
            float vx = px, vy = py / m.scale, vz = pz;
            px = m.a * vx + m.b * vy + m.c * vz;
            py = m.d * vx + m.e * vy + m.f * vz;
            pz = m.g * vx + m.h * vy + m.i * vz;
        }
    }
}

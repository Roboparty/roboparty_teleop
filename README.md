# Unified Teleop

Transport-neutral XR teleoperation framework targeting two first-version paths:

1. XRobot 24-point body tracking -> RP1 full-body reference (`retargeter: gmr` or `soma`).
2. XRobot wrist/controller targets -> Roboparty bilateral arm IK.

The architecture keeps input mode (`polling` or native `callback`) independent
from output transport (ZeroMQ or ROS 2).

## Current pipeline

```text
YAML input fields -> AcquisitionPlan (before SDK getter calls)
  -> XRobot polling/native callback
  -> SourceFrame (vendor-native xyzw)
  -> component delta (Body / each Hand / Controller pose and joy)
  -> XRobotFrameNormalizer (metres, wxyz, named 24-point body)
  -> FrameSelector (defensive post-normalize boundary)
  -> dependency-routed processors and raw Pico topic observers
  -> RP1BodyProcessor (GMR or HHTools/SOMA backend, Body delta only)
       -> raw RobotReference (in-memory)
       -> asynchronous mjviser observer (normalized/scaled/FK + stream health)
  -> ReferenceSupervisor (independent fixed-rate thread)
       -> final RP1 ZMQ / ROS 2 sink
            or, for rp1_deploy_new inference, DeployReferencePolicy
            (idle stand / start-stop / 100-frame blend) -> ROS 2 sink

The standalone Roboparty arm profile keeps its direct
`RobopartyArmIKProcessor -> ROS 2 JointState` path.
```

The RP1 profiles use latest-frame semantics and separate reference production
from final transport ownership. The body retargeter only solves new Body frames and feeds an
in-memory raw-reference stream. An independent Supervisor measures that stream
with the host monotonic clock. The Supervisor worker still owns the final
ROS 2/ZMQ sinks. On the generic profiles a stale stream stops publication even
if the input/GMR loop is delayed. The deploy inference profile keeps publishing
an idle or blended stand instead.
When fresh Body data returns, GMR and the viewer may update again, but final
output remains blocked until the operator releases and presses PICO right A.
This application gate does not rebuild an SDK feedback subscription.
The A edge authorizes recovery but never makes cached tracking data fresh;
processors wait for a real change in one of their declared dependencies.
The runtime does not silently substitute zero poses when tracking data is absent.
An exception while processing one frame is reported as a structured
`worker_runtime_error`; that processor's reference is omitted for the frame and
processing resumes with the next dependency change. Other processors in the
same frame continue. Initialization, freshness, encoding, and sink failures
remain fatal. With `visualization.required: false`, producer-side scaled/robot
visualization packaging is also best-effort and cannot discard an otherwise
valid robot reference. The FK reference required by the sim2real wire contract
is still part of processor success: a bad FK result drops that frame. A brief
failure preserves retarget continuity; failures lasting past the freshness
threshold reset processor continuity once before recovery.

Component delivery is independent after each source sample. A Body delta updates
the Body topic and Body/GMR processors; a Hand delta updates only that hand's
topics and processors depending on Hands; Controller pose and joy deltas update
their own topics, while only pose deltas can trigger controller-wrist arm IK.
Auxiliary deltas never refresh the Body reference age or keep a frozen Body
stream alive in the Supervisor.

This is independent dispatch inside one SDK snapshot, not three independent
SDK connections. XRobot exposes a dedicated Body timestamp but currently gives
Hands, Controllers, and Head the same device-wide timestamp. Those auxiliary
streams therefore use payload fingerprints: unchanged payloads do not emit a
heartbeat, and an exactly stationary sample cannot be distinguished from a
frozen SDK cache without a future per-component timestamp.
Because the current `/pico/*` QoS is BEST_EFFORT/VOLATILE, a subscriber that
joins after the initial publication waits for that component's next change.
Controller disappearance and an unknown Hand state are represented by local
absence rather than a synthetic zero pose or `active=false`; consumers should
expire unavailable state by receive time until the topic contract gains an
explicit validity field. A confirmed inactive Hand still publishes
`active=false` and an empty pose array.
For bilateral arm IK, a change on either wrist recomputes against the latest
valid pose of the other wrist. Per-side stale detection cannot distinguish a
legitimately stationary wrist from a frozen cache until the SDK exposes
per-side timestamps or an explicit tracking-valid heartbeat.

While live, a rising edge on the left controller primary button (`X`) enters
`MANUAL_STOP`: GMR and the viewer continue, but no new final ROS 2/ZMQ publish
is started. Release and press right `A` to resume using the newest fresh
reference. The viewer colors final Supervisor state separately from raw GMR
health, so a healthy producer with manually blocked output is unambiguous.
The `configs/rp1_deploy/` inference profile does not use this Supervisor gate
for the tracking topic: left/right primary start and stop the deploy idle/live
blend instead, and the stand pose keeps publishing.

## Environment

Use Python 3.10. `uv` is the recommended Python dependency manager. ROS 2,
XRoboToolkit PC Service, CUDA drivers, and `libPXREARobotSDK.so` remain system
dependencies.

```bash
uv venv --python 3.10 --system-site-packages
source .venv/bin/activate
uv sync --extra test --extra zmq --extra viewer --extra gmr
python -m unified_teleop --config unified_teleop/default.yaml --check-sdk
```

The `gmr` extra pins official [YanjieZe/GMR](https://github.com/YanjieZe/GMR)
(`bb1bbe40774794fceb2a7c579a3464a28e68c844`) as the IK solver. Official GMR
registers Pico/`xrobot` only for Unitree G1; it does not know RP1. Do not use
the EGalahad fork or official `xrobot_to_g1.json` for this robot.

The RP1 GMR adapter loads official `motion_retarget` / `params` without
executing the package `__init__` (that file pulls torch, imageio, and the
official MuJoCo viewer). At startup it injects this repository's MJCF and
IK JSON into GMR's `ROBOT_XML_DICT` / `IK_CONFIG_DICT["xrobot"]`. Launch
scripts default to `.venv/bin/python`; override with
`UNIFIED_TELEOP_PYTHON` if needed. Official GMR's git tree is large; if
`uv sync --extra gmr` drops mid-fetch, retry or
`git clone --filter=blob:none` the same SHA and
`uv pip install --no-deps` that checkout after installing the slim solver
stack. The arm IK adapter lazily imports Roboparty's `RPOArmIK`; that
environment must separately provide CasADi, Pinocchio, Meshcat, and the
Atom/RPO assets.

Robot descriptions and GMR IK tables live under `assets/`. RP1 is vendored
from `rp1_description` at `assets/robots/rp1_description/`. Launch scripts and
YAML `${RP1_ROBOT_XML}` / `${RP1_GMR_IK_CONFIG}` default to:

```text
assets/robots/rp1_description/mjcf/robot_24dof.teleop.xml
assets/gmr/xrobot_to_rp1_24dof.json
```

`robot_24dof.teleop.xml` is the GMR/FK/viewer variant of the upstream 24-DoF
MJCF: official meshes stay in place, sim2real toe bodies are added, and wrist
names follow the policy `wrist_roll` contract. To add another robot, drop its
description package under `assets/robots/<name>/` and point a robot YAML plus
`RP1_ROBOT_XML` at that model.

After replacing every placeholder and validating the calibration in simulation:

```bash
python -m unified_teleop --config configs/rp1_and_arms.example.yaml --check-sdk --run
```

Transport-specific launch files:

```bash
./scripts/run_ros2.sh
./scripts/run_zmq.sh
./scripts/run_zmq_soma.sh
./scripts/run_zmq_28dof.sh
./scripts/run_zmq_soma_28dof.sh
./scripts/rp1_deploy/run_local.sh
./scripts/rp1_deploy/run_local_soma.sh
./scripts/record_pico_npz.sh --name calib_stand --duration 5
```

Both launch files are currently RP1 body-only test profiles. They publish after
the first valid body frame and do not initialize or output bilateral-arm IK.
They also start the RP1 browser viewer at `http://localhost:8080`. The viewer
model and the canonical joint/body ordering come from
`configs/robots/rp1_24dof.yaml`; set `RP1_VISUALIZATION_CONFIG` to select a
different validated robot configuration. Its Retarget stream panel shows state and
reference age in green (`LIVE`), amber (`DELAYED`), red (`STALE`/`ERROR`), or
gray (`STARTING`). The thresholds come from the same `supervision` YAML used by
the final-output Supervisor. Switch GMR and HHTools Newton IK with
`processing.options.rp1_gmr.retargeter` (`gmr` by default, or `soma` plus a
`soma:` block). The 31-D ROS 2 / ZMQ contract stays the same.

`retargeter: soma` uses the HHTools RP1 SMPL calibration at
`configs/soma/rp1_28dof_retarget_calibration_smpl.yaml` (`reference: smpl`).
Override with `RP1_SOMA_CALIBRATION` if you save a new file from the HHTools
Web UI (Reference pose `smpl`). Details are in
[data/pico/README.md](data/pico/README.md).
See [the detailed Chinese architecture guide](docs/architecture_zh.md) for
environment variables, wire contracts, safety behavior, and known limitations.

## Configuration

See `configs/rp1_and_arms.example.yaml`. Input components can independently
enable `head`, `controllers`, `hands`, `body`, and `motion_trackers`.
The arm path also requires an explicit `wrist_source` (`controller`, `hand`, or
`body`); it never guesses between simultaneously cached tracking modes.

SDK payload fields are selected independently under each `input` component:

```yaml
input:
  components: [body, controllers, hands]
  head:
    pose: false
  controllers:
    pose: true
    trigger: true
    grip: true
    axis: true
    axis_click: true
    primary: true
    secondary: true
  hands:
    pose: true
    active: true
  body:
    pose: true
    velocity: false
    acceleration: false
  motion_trackers:
    pose: false
    velocity: false
    acceleration: false
```

The plan is compiled before a source is constructed. In polling and
polling-callback modes a `false` field means its SDK getter is never called. A
missing key in the raw `SourceFrame` remains missing in the canonical state; it
is not replaced with a synthetic zero or `false`. In native-callback mode the
same Python-side filtering and canonical semantics apply, but the current
Pybind callback API still constructs a complete C++ snapshot before invoking
Python, so it cannot yet save native parsing/copy work.

All shipped RP1 profiles keep Body velocity and acceleration disabled because
the current GMR, viewer, and output paths consume only Body pose. Setting a
derivative to `true` enables its getter. If requested derivative data is
missing, malformed, or non-finite, the source reports it immediately (then at
most once every five seconds), stores `None`, and lets valid Body poses keep
flowing. Config validation rejects combinations that cannot satisfy a consumer,
such as GMR without Body pose, controller-wrist IK without Controller pose, or
the recovery gate without its Controller buttons.
`pico_topics.enabled: true` currently means a complete topic bundle for every
selected Pico component, so Controller pose plus all Joy fields and Hand
active plus pose are required. Field switches are otherwise independent; a
future per-topic stream mask would be needed to request only part of that
bundle.

Availability/count, source timestamps, Body/IMU timestamps, tracker serials,
and tracker timestamps remain internal synchronization metadata rather than
business-field switches. They are read only for an enabled component and are
needed for coherent snapshots, freshness, or stable tracker identity. For
backward compatibility, omitting an entire selected component block enables
that component's historical getter set. An explicit block uses conservative
defaults for omitted fields; all shipped profiles spell out every field.

RP1 has two output adapters. `ros2_float_array` publishes `root + quat + joints`
(31 values for 24-DoF, 35 for 28-DoF). The generic ROS 2 profile uses
`KEEP_LAST(1) + BEST_EFFORT`. The inference profile in
`configs/rp1_deploy/teleop_ros2_28dof.yaml` keeps publishing an idle stand at
50 Hz, then blends 100 frames into live GMR after `/start_teleop` or a right
primary rising edge. `./scripts/rp1_deploy/run_local_soma.sh` is the same
inference contract with `retargeter: soma`. It uses `KEEP_LAST(21) + RELIABLE` on
`/tracking/current_reference`, matching `rp1_deploy_new` motion-tracking
inference. Do not also run `start_rp1_motion_tracking_teleop_local.sh` on the
same operator PC. `sim2real_zmq` binds port 28701 and emits the existing
`RealtimeMotionBuffer` JSON contract. That path requires
`build_fk_reference: true`; MuJoCo validates the canonical joint order and
generates robot `body_pos_w/body_quat_w` before anything is sent.

Native callback mode requires a Pybind build exposing:

```text
register_frame_callback
clear_frame_callback
has_frame_callback
```

The official polling-only Pybind remains supported through
`XRobotPollingSource`; `PollingCallbackAdapter` provides callback-style delivery
without claiming to be a native SDK callback.

## Coordinate safety

GMR normalization matches the existing XRobotStreamer Unity-to-right-handed
conversion. Arm IK intentionally refuses those poses until an explicit
`CalibratedArmTargetMapper` maps them into `robot_waist`. The example identity
matrix is a placeholder, not a robot calibration. Measure and validate the
rotation/offset in simulation before enabling robot command output.

The RP1 path performs live pelvis XY/yaw continuation and the sim2real-style
minimum-height bootstrap before GMR. Its optional viewer renders three
same-frame layers: the canonical normalized 24-point body, the sparse
aligned/scaled targets emitted directly by the retarget backend, and the RP1
31-D qpos/27-body FK reference. The scaled layer keeps canonical body order but
does not synthesize non-retarget joints or feed display-only poses back into IK.

Do not connect outputs to a physical robot until the operator gate, robot-side
emergency stop, calibration, and workspace safety have been validated.

## Tests

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q
```

Plugin autoload is disabled because this machine's globally installed pytest
plugins are incompatible with its pytest version; project tests do not require
those plugins.

# Runtime and Configuration Contracts

Detailed runtime semantics for `roboparty_teleop`. For quickstart, installation, and launch commands, see [README.md](../README.md) (or [README_zh.md](../README_zh.md)); for the full Chinese architecture guide, see [architecture_zh.md](architecture_zh.md). Paths below are relative to the repository root.

---

## 1. Current Pipeline

```text
Option B YAML (input / runtime / channels / deploy / visualization / pico_topics / recording)
  -> AcquisitionPlan (filters components & fields before polling SDK getters)
  -> Source:
       - PICO: XRobotPollingSource / XRobotNativeCallbackSource / PollingCallbackAdapter
       - PN-Link: PNLinkPollingSource (100 Hz UDP via bundled SDK or PN_RP1_SDK_DIR, or offline JSONL replay)
  -> SourceFrame (vendor-native coordinates & quaternions)
  -> Component delta tracker (Body / each Hand / Controller pose & joy / Head / Trackers)
  -> Normalizer: XRobotFrameNormalizer / PNLinkFrameNormalizer
       (meters, wxyz, right-handed frame, per-component timestamps)
  -> FrameSelector (defensive post-normalize boundary)
  -> Dependency-routed observers and channel processors (both keep running while output is blocked):
       - [observer] raw /pico/* ROS 2 topic bridge
       - [observer] optional RecordingController (isolated ROS 2 context, B/Y rising-edge triggers)
       - channels.body -> RP1BodyProcessor (gmr | pn_mink | frax | soma | none)
            -> Execution lane (inproc | spawn | external_python over binary IPC)
            -> raw RobotReference (in-memory, 31-D 24-DoF or 35-D 28-DoF + MuJoCo FK; none: human joints only)
            -> asynchronous Viser / MuJoCo observer (normalized / scaled / robot_reference + health & recording panels)
       - channels.left_hand / right_hand -> RPHandProcessor (controller | dexpilot | none)
            -> Execution lane (inproc | spawn | external_python)
            -> 6 integer motor counts in [0, 10000]
  -> ReferenceSupervisor (start/stop decision; one for the body, one per hand)
  -> SupervisedOutputWorker (independent output thread)
       - generic profiles (publish_mode: fixed_rate | event_driven):
            ROS 2 Float32MultiArray / ROS 2 human pose / sim2real ZMQ / ROS 2 DexHand / UFO Latent
       - deploy profile (fixed-rate body + reliable_history_21): DeployReferencePolicy
            (idle stand / 100-frame blend) -> ROS 2 /tracking/current_reference [+ sparse5]
```

Every config uses one main input loop (`UnifiedTeleopRunner._run_input_loop`) with latest-frame semantics, and reference production is separate from final transport ownership. The body retargeter solves only new Body frames and feeds an in-memory raw-reference stream. `ReferenceSupervisor` measures that stream with the host monotonic clock and decides whether live data may be sent; the output thread owns the final ROS 2 / ZMQ sinks. The Supervisor exists automatically whenever a config has outputs.

- `deploy.enabled` only decides how the robot moves, not when output starts or stops.
- On **generic profiles** (`deploy.enabled: false`), blocked output is simply not sent, with no blend. A stale stream stops publication even if the input/retarget loop stalls. `runtime.publish_mode` can be `fixed_rate` (default) or `event_driven` (wakes immediately on each newly solved frame for lowest multi-channel latency).
- On **deploy inference profiles** (`deploy.enabled: true`), the body is always published at `runtime.output_rate_hz` (`50 Hz` in shipped profiles). `DeployReferencePolicy` sends an idle stand while blocked, blends to live tracking over 100 frames, and blends back the same way. `publish_mode: event_driven` then only means that following hands are sent as soon as a command is computed; the open pose and the blends stay at `output_rate_hz`.
- Each **hand** has its own `ReferenceSupervisor`. A, X, and the services reach the body and both hands, but data loss is decided per channel: a hand whose data is unusable, or older than `runtime.hand_stale_after_ms` (default 300 ms for PN-Link, 1000 ms for PICO), stops alone and keeps its pose until A. An A that the body refuses does not start the hands. With `deploy.enabled: true`, `HandOutputPolicy` opens the hands at startup without A, blends to following in 0.3 s, and opens them within 0.3 s after X; `deploy.hand_stop: hold` sends nothing in those two cases instead, and the first A then starts at the operator's pose without a blend, because the pose of the hand is not known.
- When fresh Body data returns after a stale event, retargeting and the viewer resume immediately, but live output remains blocked until the operator presses **A** again. The **A** edge never marks cached tracking data fresh; processors wait for a real change in one of their declared dependencies. Preview-only configs (no outputs) resume by themselves, without **A**.
- With `align_pelvis_xy_yaw: true`, walking around while output is blocked does not make the pelvis position jump on **A**. Joints can still jump unless `deploy` blends them.
- The runtime never silently substitutes zero poses when tracking data is absent.
- A single-frame processing exception is emitted as a structured `worker_runtime_error` (`processor`, `stage`, `sequence_id`, `source_timestamp_ns`, exception details); that processor's output is omitted for that frame and resumes on the next dependency change while other processors continue. Initialization, first-frame timeout, encoding, and sink errors remain fatal.
- With `visualization.required: false`, producer-side visualization packaging is best-effort and cannot discard an otherwise valid robot reference. The MuJoCo FK reference required by the `sim2real_zmq` wire contract remains mandatory for processor success: a bad FK drops that frame. Brief failures preserve retarget continuity; failures lasting past `runtime.freshness_timeout_ms` reset continuity once before recovery.

---

## 2. Component Delta & Freshness Semantics

Component delivery is independent after each source sample:

- A **Body** delta updates `/pico/body/poses` and Body processors (`gmr`, `pn_mink`, `frax`, `soma`).
- A **Hand** delta updates only that hand's `/pico/hand/{left,right}/*` topics and processors depending on Hands (`dexpilot`).
- **Controller pose** and **Controller joy/button** deltas update their own topics independently; both feed `controller` hand retargeting for the same side, because a steadily held trigger does not change while the pose does. A supervised `controller` hand therefore requires `controllers.pose`. The Supervisor and optional recording read pad buttons on the capture thread, so a slow solve cannot delay or lose a press.
- **Auxiliary deltas never refresh Body reference age** or keep a frozen Body stream alive in `ReferenceSupervisor`.

For PICO, this is independent dispatch inside one SDK snapshot rather than separate SDK connections. Because XRobot exposes a dedicated Body timestamp (plus 24 IMU timestamps) but shares a single device-wide timestamp across Hands, Controllers, and Head, auxiliary streams use payload fingerprints: unchanged payloads do not emit heartbeats, and an exactly stationary sample cannot be distinguished from a frozen SDK cache without future per-component timestamps.

Because `/pico/*` topics use `BEST_EFFORT / VOLATILE`, late-joining subscribers wait for the next component delta. Controller disappearance and unknown Hand state are represented by local absence rather than synthetic zero poses or `active=false`; consumers should expire stale auxiliary state by receive time. A confirmed inactive Hand publishes `active=false` and an empty pose array.

---

## 3. Start, Stop & Profile-Specific Button Behavior

These rules apply to every output:

- **Start**: output starts locked. The Supervisor reports `WAIT_START` once fresh data arrives, and right controller primary (**A**) starts output. Configs whose only output is `ros2_ufo_latent` start unlocked.
- **Stop**: left controller primary (**X**) enters `MANUAL_STOP`. Body data older than `runtime.stale_after_ms` (200 ms) also stops the body (`STALE`, then `WAIT_REARM` once data returns); hands keep following and use `runtime.hand_stale_after_ms` for their own data. After either, release and press **A** again.
- **Ignored presses**: **A** pressed without fresh data is ignored with a printed reason and never remembered. **X** wins over **A** when both are pressed, and **A** does not count while **X** is held. **A** leaves a channel that already follows alone, so while the body follows it only resumes a stopped hand.
- **Direct requests**: terminal **A** / **X**, the web Start / Stop buttons, and `/start_teleop` / `/stop_teleop` follow the same rules and work even when the pads send no data. PN-Link also needs capture running and no command in progress.
- **Right B**: on profiles without `deploy` and without recording, **A** does not count while **B** is held. On deploy profiles **B** has no effect.
- **Status**: state changes and ignored presses are printed in the terminal; the viewer colors Supervisor state independently from raw retarget stream health.
- **Not gated**: raw `/pico/*` topics are for preview and recording only and ignore the Supervisor.

Profile differences:

- **Generic ROS 2 / ZMQ profiles**: after **X**, retargeting and viewer continue, but no new final publish starts (even if `stale_action: hold_last`).
- **Deploy inference profiles (`configs/rp1_deploy/`, `configs/teleop_modular_pico_body_hands.yaml`, and the shipped PN-Link profiles)**: starting and stopping drive the 100-frame blend between idle stand and live tracking while continuously publishing at 50 Hz. Data loss uses the same `runtime.stale_after_ms` and blends back to stand. PN-Link has no pads, so only the terminal keys and services apply. Hands follow the per-hand rules above.
- **UFO profile (`configs/teleop_ufo.yaml`)**: requires `input.mode: callback` (ignoring `XR_SOURCE_MODE`; split-getter polling is rejected) and sets `runtime.controller_stop: false` (legacy alias `supervision.controller_stop: false` remains accepted). Local reference publication starts unlocked. PICO **X** is forwarded to the external consumer via `/ufo/pico_control`; terminal/web **X** still pauses local reference publication and **A** re-arms it. Native callbacks publish buttons directly without waiting for encoder locks, and shutdown serializes with ingress so the explicit Stop notification is always the final control message. Full wire specs and consumer requirements are in the [UFO Teleop Guide](ufo_teleop.md).
- **Remote recording (`recording.enabled: true`)**: right **B** (`right.secondary`) rising edge starts recording and left **Y** (`left.secondary`) rising edge stops and saves (**Y** wins if both fire on the same frame). While `recording.enabled: true`, right **B** only starts recording and does not affect **A**.

---

## 4. Configuration Contract (Option B)

All shipped configs follow the canonical **Option B** schema (`input`, `runtime`, `channels`, `deploy`, `visualization`, `pico_topics`, plus optional `recording`), documented in full in [`configs/reference.full.yaml`](../configs/reference.full.yaml) and validated by [`configs/schema/teleop_config.schema.json`](../configs/schema/teleop_config.schema.json). Legacy top-level `processing`, `outputs`, `safety`, `supervision`, `input.components`, `input.pn`, and `source: xrobot` remain backward-compatible, but `channels:` cannot be mixed with legacy `processing:` / `outputs:` in the same file.

Inspect any field or resolved configuration via CLI:

```bash
.venv/bin/python -m roboparty_teleop --describe input.capture
.venv/bin/python -m roboparty_teleop --show-effective --config configs/reference.full.yaml
```

### Input Capture Plan (`input.capture`)

SDK payload fields are selected independently under `input.capture` (shipped profiles spell out all 5 components and 16 boolean switches; compact field lists like `body: [pose]`, `true`/`false`/`null`, or full omission with automatic consumer-based inference are also supported):

```yaml
input:
  source: pico            # pico (alias: xrobot) | pnlink
  mode: polling           # polling | callback | polling_callback
  rate_hz: 50
  capture:
    body:            { pose: true,  velocity: false, acceleration: false }
    controllers:     { pose: true,  trigger: true,   grip: true,   axis: true,  axis_click: true,  primary: true,  secondary: true  }
    hands:           { pose: true,  active: true  }
    head:            { pose: false }
    motion_trackers: { pose: false, velocity: false, acceleration: false }
```

The `AcquisitionPlan` is compiled before any source is constructed:

- In `polling` and `polling_callback` modes, a `false` field guarantees zero calls to its SDK getter.
- Missing raw keys stay `None` in the canonical frame rather than synthetic zeroes or `false`.
- In native `callback` mode (requiring `register_frame_callback`, `clear_frame_callback`, `has_frame_callback`), Python-side filtering applies the same canonical contract, though the current C++ Pybind callback still builds a full snapshot before invoking Python.
- Shipped RP1 profiles keep Body `velocity` and `acceleration` disabled. If explicitly enabled and missing/malformed/non-finite, the source logs immediately (then at most once per 5 s), stores `None`, and keeps valid Body poses flowing.
- Load-time validation rejects unsatisfied consumer dependencies (e.g., GMR without `body.pose`, PICO outputs without `controllers.primary` (plus `controllers.secondary` when `deploy` is off), `pico_topics.enabled: true` without full selected component bundles, or PICO `recording.enabled: true` without `controllers.secondary`).
- Synchronization metadata (availability/count, global/Body/IMU/Tracker timestamps, tracker serials) is read automatically only for enabled components.

### Channels, Execution Lanes & Outputs

- **`channels.body`**: `retargeter` selects `gmr`, `pn_mink`, `frax`, `soma`, or `none`. `none` produces only the aligned human joints; wiring it to a robot joint output is a load error. `execution` selects `inproc`, `spawn`, or `external_python` (string shorthand or `{ mode, python, timeout_ms, startup_timeout_ms }`). `spawn` and `external_python` isolate workers over binary IPC (`roboparty_teleop/runtime/lanes.py`, `binary_ipc.py`), and `external_python` strips host `PYTHONPATH` to isolate ROS Humble Python 3.10 from Python 3.12 solver environments (FRAX / SOMA).
- **`channels.left_hand` / `channels.right_hand`**: `RPHandProcessor` supports `controller` (in-process trigger/grip mapping), `dexpilot` (PICO 26-joint or PN 20-joint -> 6 wrist-local points -> lazy Pinocchio/NLopt DexPilot with optional `thumb_flexion_side_coupling`), and `none` passthrough. Output `ros2_dexhand` (`Ros2DexHandSink`) publishes `std_msgs/Int32MultiArray` with 6 integer counts in `[0, 10000]` to `/dexhand_left/cmd` and `/dexhand_right/cmd` (default QoS `reliable_latest`: `RELIABLE / KEEP_LAST(1) / VOLATILE`).
- **Body ROS 2 & ZMQ outputs**:
  - `ros2_float_array` (`Ros2FloatArraySink`) publishes `std_msgs/Float32MultiArray` (`root xyz + quat wxyz + joints`: 31 values for 24-DoF, 35 for 28-DoF). Generic profiles default to `best_effort_latest` (`KEEP_LAST(1) + BEST_EFFORT`); `deploy.enabled: true` requires `reliable_history_21` (`KEEP_LAST(21) + RELIABLE`) on `/tracking/current_reference` at 50 Hz.
  - `sim2real_zmq` binds `tcp://*:28701` and emits `RealtimeMotionBuffer` JSON; requires `build_fk_reference: true`.
  - `ros2_human_pose` (`Ros2HumanPoseSink`) publishes `sensor_msgs/MultiDOFJointState`: `joint_names` (24 PICO or 21 PN-Link joints), `transforms` in meters and `xyzw` in the frame of `header.frame_id` (not relative to the parent joint), and `header.stamp` = receive time. Poses are not scaled to the robot. It works with `retargeter: none`, or next to a robot output on a retargeted body, but not with `deploy.enabled: true`. It waits for **A** like every output and has no stand pose, so the receiver needs its own timeout and blending. No robot-side receiver exists yet. Minimal config:

    ```yaml
    input: {source: pico, mode: polling}
    channels:
      body:
        retargeter: none
        output: {type: ros2_human_pose, topic: /human/body_reference, qos: reliable_latest}
    ```

  - Generic `zmq` JSON may carry the same data in its `human_pose` field.
  - **Sparse5 (`./scripts/rp1_deploy/run_sparse5.sh`)**: on each 50 Hz tick, publishes the 35-value `/tracking/current_reference` and derives the 42-value `/tracking/sparse5_reference` (`std_msgs/Float32MultiArray`, `RELIABLE KEEP_LAST(21)`), packing 6 bodies (`base_link`, `waist_yaw_link`, `left_wrist_pitch_link`, `right_wrist_pitch_link`, `left_ankle_roll_link`, `right_ankle_roll_link`) as world `x, y, z, qw, qx, qy, qz`, with optional preview at `http://127.0.0.1:8081` (`--no-view` disables preview, `--check` runs preflight only). It sends only the body; with hand channels configured, it prints that hand outputs are off.
- **PN-Link (`input.source: pnlink`)**: `provider: sdk` loads `mocap_api.py` lazily from `input.pnlink.sdk_dir`, then `PN_RP1_SDK_DIR`, then the bundled `roboparty_teleop/vendor/pnlink` (Linux x86_64 / arm64; vendor terms in its `ORIGIN.md`), while `provider: jsonl` replays recorded streams offline without loading the SDK. Endpoints are validated as distinct unicast IPv4 addresses before UDP bind.

### Optional Remote Recording Contract (`recording:`)

- `RecordingController` runs exclusively on a dedicated background daemon thread with its own `rclpy.context.Context` and lazy `rclpy` / `capture_recorder` imports (`StartRecording`, `StopRecording`, `RecordingStatus`).
- Every start request carries a correlated UUID `request_id`. Status heartbeat loss (`status_timeout_s`, default `3.0` s) transitions UI/state visibility to disconnected (`unknown`) without assuming remote recording stopped.
- Exiting the teleop process closes the local background thread and context cleanly and **never sends an unsolicited stop request** to the remote recorder.

---

## 5. Coordinate Safety

- GMR and FRAX normalization match the XRobot Unity-to-right-handed conversion `(x, -z, y)` with `wxyz` quaternions; PN-Link maps native `(+X left, +Y up, +Z fwd)` into canonical `(+X fwd, +Y left, +Z up)` via `NATIVE_TO_CANONICAL`.
- Generic RP1 profiles run live pelvis XY/yaw continuation and minimum-height bootstrap before GMR/FRAX. PN-Mink relies on calibrated PN space (`align_pelvis_xy_yaw: false`, `height_strategy: none`). The UFO profile reuses GMR with `robot_height_target` postprocessing, disables shared corrections, and retains its IK state and height baseline across tracking loss (recalibrating only on restart).
- The optional 3D viewer renders three same-frame layers (`normalized_body`, `scaled_body`, and `robot_reference` qpos + FK) in true world coordinates (`z=0` floor) without injecting display-only grounding offsets back into IK.
- For UFO outputs, the FK builder evaluates float32 qpos and retains float64 body poses for differentiation; the encoder selects its metadata-defined 25 bodies from the 27-body reference and validates names, shapes, finiteness, quaternion norms, and matching qpos.

Do not connect outputs to a physical robot until operator gating, robot-side emergency stop, coordinate calibration, and workspace safety have been validated in simulation.

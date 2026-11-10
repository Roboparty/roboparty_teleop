# Upper-body recording smoothing

`scripts/smooth_recording.py` creates a separate schema-v6 session for replay.
It changes only `/tracking/current_reference.data[19:35]`: waist roll/yaw and
the seven joints of each arm, in RP1 URDF order. Root pose, legs, hand commands,
recorded feedback, WBC action, IMU and video remain unchanged. All message receive
timestamps, publish timestamps, sequences and channel metadata are preserved.

The default filter is an offline symmetric Gaussian with sigma 60 ms, truncated
at four sigma (240 ms on each side), approximately 2.2 Hz at -3 dB. Time weights
account for receive-time jitter. Positive weights keep each output inside the
local input range. Gaps above 100 ms split the filter into independent segments.
At segment boundaries the window is truncated and normalized, so the first and
last angles can change. The filter uses future samples and is not a live-control
filter. It reduces fast movement as well as noise; compare the resulting motion
before choosing it for further experiments.

Run from `rp_teleop/`, using the existing offline replay environment:

```bash
.venv-replay/bin/python scripts/smooth_recording.py \
  recordings/raw/20261109_185306_282780bd \
  recordings/processed/20261109_185306_282780bd_upper_gaussian60ms
```

Optional `--sigma-ms`, `--gap-ms` and `--plot` parameters control smoothing and
PNG generation. Plotting requires matplotlib; it can be supplied without changing
the project lockfile using `UV_PROJECT_ENVIRONMENT=.venv-replay uv run --no-sync
--with matplotlib python scripts/smooth_recording.py ... --plot`.

The output must be a new directory outside the source. The utility supports one
MCAP per session, rejects nonfinite reference values and duplicate/reversed
reference timestamps, then re-reads every output message to verify unchanged
payloads and clocks. Source SHA256 must still match after processing. The copied
bag metadata counts are regenerated from the actual messages, including the
per-file count. Original metadata and recordings are not modified.

Outputs include `session.json`, `bag/`, `smoothing_report.json`, `comparison.npz`
and, with `--plot`, `comparison.png` and `comparison_detail.png`. NPZ contains the full original/smoothed
35-element references and original int64 receive timestamps. Report step metrics
are angle changes per recorded sample, not physical acceleration estimates.

## Comparing robot replay

The latest recording shortcut scans `raw/` and will not select this processed
session. On this Humble workstation, play the MCAP file directly: the Jazzy
`metadata.yaml` cannot be parsed by the installed Humble reader. Direct MCAP
inspection with `ros2 bag info -s mcap` has been verified; robot playback has not.
Use the robot network interface configured in `fastdds_robot_link.xml`
(currently the PC address `192.168.137.10`), with domain 0 on both ends.

```bash
ros_humble
export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export FASTRTPS_DEFAULT_PROFILES_FILE=/home/wsy/data/cwl/code/roboparty_teleop/rp_teleop/configs/ros/fastdds_robot_link.xml

# Original, run separately.
/opt/ros/humble/bin/ros2 bag play -s mcap --rate 1.0 --start-paused \
  /home/wsy/data/cwl/code/roboparty_teleop/rp_teleop/recordings/raw/20261109_185306_282780bd/bag/bag_0.mcap \
  --topics /tracking/current_reference /dexhand_left/cmd /dexhand_right/cmd

# Smoothed, run separately after the first replay has stopped.
/opt/ros/humble/bin/ros2 bag play -s mcap --rate 1.0 --start-paused \
  /home/wsy/data/cwl/code/roboparty_teleop/rp_teleop/recordings/processed/20261109_185306_282780bd_upper_gaussian60ms/bag/bag_0.mcap \
  --topics /tracking/current_reference /dexhand_left/cmd /dexhand_right/cmd
```

Press Space in the player terminal to begin playback. These commands publish
control references on the configured ROS domain. Stop the
live teleoperation publisher and use the same robot start state, replay rate and
controller settings for both runs. On another machine, copy the session folder
and substitute its local path. Record each execution separately to compare
tracking and motion: the processed bag's `/joint_states` and `/action` still
describe the original execution, not the response to the smoothed references.

For offline 3D inspection in `experiments/rp_replay_viewer`, open the processed
session with `--robot-source reference`; its default `actual` view shows the
unchanged original feedback.

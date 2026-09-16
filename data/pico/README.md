# PICO clips for HHTools

This directory holds recordings from `./scripts/record_pico_npz.sh`.

```text
data/pico/
  raw/     24-point teleop-native NPZ (metres, Z-up, wxyz, BODY_JOINT_NAMES)
  npz/     HHTools Motion NPZ (canonical names, xyzw) — drop this into the Web UI
```

Git ignores the `.npz` files. Re-record locally; do not commit operator clips.

## Record + convert (one command)

XRoboToolkit PC Service, PICO, and Swift body tracking must already be running.

```bash
# Calibration stand clip (5s to get into pose, then 5s of capture)
./scripts/record_pico_npz.sh --name calib_stand --duration 5

# Motion clip (Ctrl-C to stop if you omit --duration)
./scripts/record_pico_npz.sh --name walk_001 --duration 15
```

That writes:

- `data/pico/npz/<name>.npz` — open in HHTools
- `data/pico/raw/<name>.npz` — original 24-point sidecar

Re-convert a raw file without the headset:

```bash
./scripts/record_pico_npz.sh --from-raw data/pico/raw/calib_stand.npz
```

## Calibrate RP1

```bash
cd /path/to/human-humanoid-tools
uv run hhtools web
```

1. Drop `data/pico/npz/calib_stand.npz`.
2. Motion → Robot, select RP1.
3. Set **Reference pose** to `smpl`.
4. Align the robot to the SMPL T-pose and save.
5. The saved YAML is usually
   `human-humanoid-tools/configs/robots/rp1/retarget_calibration_smpl.yaml`.
   Copy it over
   `configs/soma/rp1_28dof_retarget_calibration_smpl.yaml`.

```bash
export HHTOOLS_PYTHON=/home/zyq/dataset/human-humanoid-tools/.venv/bin/python
export RP1_SOMA_CALIBRATION=/home/zyq/rp/roboparty_teleop/configs/soma/rp1_28dof_retarget_calibration_smpl.yaml
./scripts/run_zmq_soma_28dof.sh
```

`run_zmq_soma.sh` / `run_zmq_soma_28dof.sh` / `run_ros2_soma_28dof.sh` default
to this YAML if `RP1_SOMA_CALIBRATION` is unset. The YAML `reference:` field
must stay `smpl`. Live teleop builds the scaler from a bind T-pose, so the
first PICO frame does not have to be a T-pose.

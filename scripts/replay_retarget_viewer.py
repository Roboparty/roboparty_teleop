#!/usr/bin/env python3
"""Browser replay of one PICO clip retargeted by several teleop configs.

Every config's body processor runs on the clip first (the same path as
``scripts/compare_body_retargeters.py``). The viewer then plays the human
skeleton and one robot per config side by side, with play / pause, a frame
slider and speed, plus per-frame checks: sole height against the stance
floor (a red dot marks a sole below it), worst link orientation error to the
GMR-style targets, and robot self-contacts.

    .venv/bin/python scripts/replay_retarget_viewer.py \\
        --clip data/pico/raw/walk_001.npz \\
        --config configs/teleop_zmq_28dof.yaml \\
        --config configs/teleop_zmq_frax_28dof.yaml
    # then open http://localhost:8090

Results are cached next to ``--cache`` (default output/retarget_replay/), so
reopening the same clip and configs starts at once.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS_DIR.parent
for path in (PROJECT_ROOT, SCRIPTS_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from compare_body_retargeters import load_clip, run_config  # noqa: E402
from roboparty_teleop.visualization.pico_hand_style import PICO_BODY_COLOR, body_bone_segments  # noqa: E402

_ARRAY_KEYS = ("qpos", "human", "targets", "sole_series", "rot_err_series", "contact_series", "step_ms_series")
_META_KEYS = ("config", "retargeter", "robot_xml", "target_links", "rot_err_deg", "sole_drop_mm", "joint_acc_rms", "step_ms_mean")
_ROBOT_COLORS = ((70, 130, 230), (235, 120, 40), (60, 170, 90), (170, 80, 200))
_TARGET_COLOR = (40, 190, 220)
_BELOW_FLOOR_M = 0.005


def _cache_path(cache_dir: Path, clip: Path, configs: list[Path]) -> Path:
    digest = hashlib.sha1()
    for path in [clip, *configs]:
        digest.update(str(path.resolve()).encode())
        digest.update(str(path.stat().st_mtime_ns).encode())
    return cache_dir / f"{clip.stem}_{digest.hexdigest()[:10]}.npz"


def compute_or_load(clip: Path, configs: list[Path], cache_dir: Path | None, refresh: bool) -> tuple[list[dict], float]:
    cache = _cache_path(cache_dir, clip, configs) if cache_dir else None
    if cache is not None and cache.is_file() and not refresh:
        with np.load(cache, allow_pickle=False) as data:
            meta = json.loads(str(data["meta"]))
            results = [
                {**entry, **{key: np.asarray(data[f"{i}_{key}"]) for key in _ARRAY_KEYS}}
                for i, entry in enumerate(meta["results"])
            ]
        print(f"loaded cached retargets: {cache}")
        return results, float(meta["rate"])
    os.environ.setdefault("XR_SOURCE_MODE", "polling")
    os.environ.setdefault("RP1_ZMQ_ENDPOINT", "tcp://127.0.0.1:28799")
    positions, quaternions, rate = load_clip(clip)
    print(f"{clip}: {len(positions)} frames at {rate:.1f} Hz; retargeting {len(configs)} config(s)...")
    results = [run_config(path, positions, quaternions, rate) for path in configs]
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        meta = {"rate": rate, "results": [{key: r[key] for key in _META_KEYS} for r in results]}
        arrays = {f"{i}_{key}": r[key] for i, r in enumerate(results) for key in _ARRAY_KEYS}
        np.savez_compressed(cache, meta=np.array(json.dumps(meta)), **arrays)
        print(f"cached retargets: {cache}")
    return results, rate


def precompute_fk(robot_xml: str, results: list[dict]) -> tuple[Any, np.ndarray, np.ndarray, np.ndarray]:
    """Body poses (T, n, nbody, ...) and each robot's lowest sole point (T, n, 3)."""

    import mujoco

    model = mujoco.MjModel.from_xml_path(str(robot_xml))
    data = mujoco.MjData(model)
    soles = [
        g for g in range(model.ngeom)
        if model.geom_contype[g]
        and mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, int(model.geom_bodyid[g])).endswith("ankle_roll_link")
    ]
    frames, count = len(results[0]["qpos"]), len(results)
    xpos = np.zeros((frames, count, model.nbody, 3))
    xmat = np.zeros((frames, count, model.nbody, 3, 3))
    lowest = np.zeros((frames, count, 3))
    for i, result in enumerate(results):
        for k, qpos in enumerate(result["qpos"]):
            data.qpos[:] = qpos
            mujoco.mj_kinematics(model, data)
            xpos[k, i] = data.xpos
            xmat[k, i] = data.xmat.reshape(-1, 3, 3)
            points = []
            for g in soles:
                axis = data.geom_xmat[g].reshape(3, 3)[:, 2] * model.geom_size[g][1]
                for end in (data.geom_xpos[g] + axis, data.geom_xpos[g] - axis):
                    points.append(end - (0.0, 0.0, model.geom_size[g][0]))
            lowest[k, i] = min(points, key=lambda p: p[2])
    return model, xpos, xmat, lowest


def _labels(results: list[dict]) -> list[str]:
    kinds = [str(r["retargeter"]).upper() for r in results]
    return [
        kind if kinds.count(kind) == 1 else f"{kind} ({Path(r['config']).stem})"
        for kind, r in zip(kinds, results)
    ]


class ReplayViewer:
    def __init__(self, results: list[dict], rate: float, *, port: int, spacing: float, title: str) -> None:
        import viser
        from mjviser import ViserMujocoScene

        if len({len(r["qpos"]) for r in results}) != 1:
            raise ValueError("all configs must cover the same frames")
        self.results, self.rate = results, float(rate)
        self.model, self.xpos, self.xmat, self.lowest = precompute_fk(results[0]["robot_xml"], results)
        self.frames, self.count = self.xpos.shape[0], self.xpos.shape[1]
        self.qpos = np.stack([r["qpos"] for r in results], axis=1)  # (T, n, nq)
        # Stance floor: the lowest sole of the first frame, as frax's "auto" floor
        self.floor_z = float(min(self.lowest[0, :, 2]))
        base = self.xpos[0, 0, 1]
        forward = self.xmat[0, 0, 1][:, 0] * (1.0, 1.0, 0.0)
        forward /= max(np.linalg.norm(forward), 1e-6)
        lateral = np.array((-forward[1], forward[0], 0.0))
        panels = self.count + 1  # human first
        self.offsets = np.array([lateral * (j - (panels - 1) / 2.0) * spacing for j in range(panels)])

        self.server = viser.ViserServer(port=port, label="retarget-replay")
        self.server.scene.set_up_direction("+z")
        self.scene = ViserMujocoScene(self.server, self.model, num_envs=self.count)
        self.scene._tracked_body_id = None  # keep the world frame fixed
        self.scene.camera_tracking_enabled = False
        center = np.array((base[0], base[1], self.floor_z + 0.7))
        self.server.initial_camera.position = tuple(center + forward * (1.0 + 0.8 * spacing * panels) + (0.0, 0.0, 0.5))
        self.server.initial_camera.look_at = tuple(center)
        self.server.scene.add_grid(
            "/floor", width=8.0, height=8.0, plane="xy", position=(base[0], base[1], self.floor_z),
            cell_size=0.25, section_size=1.0, plane_color=(225, 228, 232), plane_opacity=0.35,
        )
        names = ["PICO human", *_labels(results)]
        colors = [PICO_BODY_COLOR, *_ROBOT_COLORS]
        self._labels = []
        for j, (name, offset) in enumerate(zip(names, self.offsets)):
            self.server.scene.add_box(
                f"/tiles/{j}", color=colors[j % len(colors)], dimensions=(0.7, 0.7, 0.004),
                position=tuple(np.array((base[0], base[1], self.floor_z - 0.003)) + offset),
            )
            self._labels.append(self.server.scene.add_label(f"/labels/{j}", text=name, anchor="bottom-center"))
        self._human_points = self._human_lines = None
        self._target_points: list[Any] = [None] * self.count
        self._below_floor: list[Any] = [None] * self.count
        self._names = _labels(results)
        self._build_gui(title)
        self._frame = -1
        self._last_metrics = 0.0
        self.show(0)

    def _build_gui(self, title: str) -> None:
        gui = self.server.gui
        gui.add_markdown(f"**{title}**  \n{self.frames} frames at {self.rate:.1f} Hz, floor = first-frame stance")
        self._play = gui.add_checkbox("Play", True)
        self._loop = gui.add_checkbox("Loop", True)
        self._speed = gui.add_dropdown("Speed", ("0.25x", "0.5x", "1x", "2x"), initial_value="1x")
        self._slider = gui.add_slider("Frame", min=0, max=self.frames - 1, step=1, initial_value=0)
        back, forward = gui.add_button("-1 frame"), gui.add_button("+1 frame")
        self._show_human = gui.add_checkbox("Human skeleton", True)
        self._show_targets = gui.add_checkbox("GMR-style targets (cyan)", True)
        self._metrics = gui.add_markdown("")
        rows = ["| clip summary | " + " | ".join(_labels(self.results)) + " |",
                "|---|" + "---|" * self.count]
        for key, name, fmt in (
            ("rot_err_deg", "rot err mean (deg)", "{:.2f}"),
            ("sole_drop_mm", "sole below stance (mm)", "{:.1f}"),
            ("joint_acc_rms", "joint acc RMS", "{:.1f}"),
            ("step_ms_mean", "step mean (ms)", "{:.2f}"),
        ):
            rows.append(f"| {name} | " + " | ".join(fmt.format(float(r[key])) for r in self.results) + " |")
        gui.add_markdown("\n".join(rows))

        @self._slider.on_update
        def _(_event: Any) -> None:
            if int(self._slider.value) != self._frame:
                self.show(int(self._slider.value))

        @back.on_click
        def _(_event: Any) -> None:
            self._play.value = False
            self._seek(self._frame - 1)

        @forward.on_click
        def _(_event: Any) -> None:
            self._play.value = False
            self._seek(self._frame + 1)

        for toggle in (self._show_human, self._show_targets):
            toggle.on_update(lambda _event: self.show(self._frame, force=True))

    def _seek(self, frame: int) -> None:
        frame = int(np.clip(frame, 0, self.frames - 1))
        self.show(frame)
        self._slider.value = frame

    def _points(self, handle: Any, path: str, points: np.ndarray, color: tuple, size: float, visible: bool) -> Any:
        points = np.asarray(points, dtype=np.float32).reshape(-1, 3)
        if handle is None:
            return self.server.scene.add_point_cloud(
                path, points=points, colors=color, point_size=size, point_shape="circle", visible=visible
            )
        handle.points = points
        handle.visible = visible
        return handle

    def show(self, frame: int, *, force: bool = False) -> None:
        frame = int(np.clip(frame, 0, self.frames - 1))
        if frame == self._frame and not force:
            return
        self._frame = frame
        robot_offsets = self.offsets[1:]
        with self.server.atomic():
            self.scene.update_from_arrays(
                body_xpos=self.xpos[frame] + robot_offsets[:, None, :],
                body_xmat=self.xmat[frame],
                qpos=self.qpos[frame],
                qvel=np.zeros((self.count, self.model.nv)),
            )
            human = self.results[0]["human"][frame] + self.offsets[0]
            show_human = bool(self._show_human.value)
            self._human_points = self._points(self._human_points, "/human/joints", human, PICO_BODY_COLOR, 0.03, show_human)
            segments = body_bone_segments(human)
            if self._human_lines is None:
                self._human_lines = self.server.scene.add_line_segments(
                    "/human/bones", points=segments, colors=PICO_BODY_COLOR, thickness=0.012
                )
            else:
                self._human_lines.points = segments
            self._human_lines.visible = show_human
            self._labels[0].position = tuple(human[0] + (0.0, 0.0, 0.95))
            rows = []
            for i, result in enumerate(self.results):
                offset = robot_offsets[i]
                self._target_points[i] = self._points(
                    self._target_points[i], f"/targets/{i}", result["targets"][frame] + offset,
                    _TARGET_COLOR, 0.035, bool(self._show_targets.value),
                )
                low = self.lowest[frame, i]
                below = low[2] < self.floor_z - _BELOW_FLOOR_M
                self._below_floor[i] = self._points(
                    self._below_floor[i], f"/below_floor/{i}", low + offset, (230, 30, 30), 0.07, bool(below)
                )
                self._labels[i + 1].position = tuple(self.xpos[frame, i, 1] + offset + (0.0, 0.0, 0.95))
                sole_mm = 1000.0 * (low[2] - self.floor_z)
                rows.append(
                    (
                        self._names[i],
                        f"{sole_mm:+.0f} mm" + (" **BELOW**" if below else ""),
                        f"{float(result['rot_err_series'][frame]):.1f}°",
                        f"{int(result['contact_series'][frame])}",
                        f"{float(result['step_ms_series'][frame]):.2f}",
                    )
                )
        now = time.monotonic()
        if force or not self._play.value or now - self._last_metrics > 0.12:
            self._last_metrics = now
            header = "| frame %d / %d (%.2f s) | sole vs floor | worst rot err | self contacts | step ms |" % (
                frame, self.frames - 1, frame / self.rate)
            body = "\n".join("| " + " | ".join(row) + " |" for row in rows)
            self._metrics.content = header + "\n|---|---|---|---|---|\n" + body

    def run(self) -> None:
        speeds = {"0.25x": 0.25, "0.5x": 0.5, "1x": 1.0, "2x": 2.0}
        next_tick = time.monotonic()
        while True:
            next_tick += 1.0 / (self.rate * speeds.get(str(self._speed.value), 1.0))
            if self._play.value:
                frame = self._frame + 1
                if frame >= self.frames:
                    if self._loop.value:
                        frame = 0
                    else:
                        self._play.value = False
                        frame = self.frames - 1
                self._seek(frame)
            delay = next_tick - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_tick = time.monotonic()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--clip", required=True, type=Path, help="raw PICO NPZ or HHTools Motion NPZ")
    parser.add_argument("--config", required=True, action="append", type=Path, help="teleop YAML (repeat)")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--spacing", type=float, default=1.1, help="lateral distance between panels (m)")
    parser.add_argument("--cache", type=Path, default=PROJECT_ROOT / "output" / "retarget_replay",
                        help="directory for cached retarget results ('' to disable)")
    parser.add_argument("--refresh", action="store_true", help="recompute even if a cache exists")
    args = parser.parse_args(argv)
    cache = args.cache if str(args.cache) else None
    results, rate = compute_or_load(args.clip, args.config, cache, args.refresh)
    viewer = ReplayViewer(results, rate, port=args.port, spacing=args.spacing, title=args.clip.name)
    print(f"replay viewer: http://localhost:{args.port}  (Ctrl-C to quit)", flush=True)
    try:
        viewer.run()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

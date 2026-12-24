"""Build and run a configured RoboParty Teleop pipeline."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from functools import partial
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .arm_targets import CalibratedArmTargetMapper
from .config import (
    RP1_BODY_PROCESSORS,
    RP_HAND_PROCESSORS,
    TeleopConfig,
    body_processor_names,
    resolve_retargeter,
)
from .integrations import create_roboparty_arm_ik, create_rp1_gmr
from .normalizer import PNLinkFrameNormalizer, XRobotFrameNormalizer
from .paths import DEFAULT_PN_CALIBRATION
from .processors import (
    GMRBodyRetargeter,
    MuJoCoFKReferenceBuilder,
    PNMinkBodyRetargeter,
    PassthroughBodyRetargeter,
    RP1BodyProcessor,
    RPHandProcessor,
    RobopartyArmIKProcessor,
)
from .processors.rp1_fk import (
    RP1Sparse5ReferenceBuilder,
    assert_rp1_visualization_layout,
    resolve_rp1_layout,
)
from .processors.frax import FraxBodyRetargeter
from .processors.soma import SomaBodyRetargeter
from .runtime import (
    KeyboardButtons,
    LatestFrameBuffer,
    ReferenceSupervisor,
    SupervisedOutputWorker,
    TeleopPipeline,
)
from .runtime.component_delta import (
    SourceComponentTracker,
    auxiliary_tracking_changed,
    body_clock_from_freshness_key,
    body_freshness_key,
)
from .runtime.interrupt import restore_default_signals, run_with_timeout
from .selector import FrameSelector
from .sinks import (
    DEFAULT_DEXHAND_TOPICS,
    Ros2DexHandSink,
    Ros2FloatArraySink,
    Ros2JointStateSink,
    Sim2RealMotionZmqSink,
    ZmqSink,
)
from .sources import (
    PNLinkNetworkConfig,
    PNLinkPollingSource,
    PollingCallbackAdapter,
    SourceFrame,
    XRobotNativeCallbackSource,
    XRobotPollingSource,
)


ARM_JOINT_NAMES = tuple([f"left_motor{i}" for i in range(5)] + [f"right_motor{i}" for i in range(5)])
_BODY_PROCESSOR_OPTION_KEYS = {
    "align_pelvis_xy_yaw",
    "min_link_height_m",
    "height_strategy",
    "height_bootstrap_frames",
    "capture_visualization",
    "visualization_required",
    "joint_count",
}
_GMR_FACTORY_OPTION_KEYS = {
    "target_robot",
    "actual_human_height",
    "robot_xml",
    "ik_config",
    "verbose",
}


def _pop_known(options: dict[str, Any], keys: set[str]) -> dict[str, Any]:
    return {key: options.pop(key) for key in tuple(options) if key in keys}


def _build_body_backend(
    config: TeleopConfig,
    *,
    name: str,
    options: dict[str, Any],
) -> Any:
    kind = resolve_retargeter(name, options)
    options.pop("retargeter", None)
    soma_options = dict(options.pop("soma", {}) or {})
    frax_options = dict(options.pop("frax", {}) or {})
    pn_mink_options = dict(options.pop("pn_mink", {}) or {})
    joint_names = options.pop("joint_names", None)
    if kind == "none":
        joint_count = len(joint_names) if joint_names else 28
        return PassthroughBodyRetargeter(joint_count=joint_count)
    if kind == "pn_mink":
        calibration = pn_mink_options.pop("calibration", None) or DEFAULT_PN_CALIBRATION
        robot_xml = pn_mink_options.pop("robot_xml", None) or options.pop("robot_xml", None)
        execution = str(pn_mink_options.pop("execution", "inproc"))
        python = pn_mink_options.pop("python", None)
        dt = float(pn_mink_options.pop("dt", 1.0 / max(float(config.rate_hz), 10.0)))
        dt = min(max(dt, 0.001), 0.1)
        solver_backend = pn_mink_options.pop("solver_backend", None)
        verify_sha256 = bool(pn_mink_options.pop("verify_sha256", True))
        timeout_ms = float(pn_mink_options.pop("timeout_ms", max(config.freshness_timeout_ms, 500.0)))
        startup_timeout_ms = float(pn_mink_options.pop("startup_timeout_ms", config.startup_timeout_ms))
        return PNMinkBodyRetargeter(
            calibration=calibration,
            robot_xml=robot_xml,
            dt=dt,
            execution=execution,  # type: ignore[arg-type]
            python=python,
            solver_backend=solver_backend,
            verify_sha256=verify_sha256,
            timeout_ms=timeout_ms,
            startup_timeout_ms=startup_timeout_ms,
        )
    if kind == "gmr":
        factory_kwargs = _pop_known(options, _GMR_FACTORY_OPTION_KEYS)
        factory_kwargs.update(options)
        options.clear()
        return GMRBodyRetargeter(factory=create_rp1_gmr, **factory_kwargs)
    if kind == "frax":
        # Same IK JSON as GMR, so targets match; frax.ik_config overrides it.
        ik_config = frax_options.pop("ik_config", None) or options.pop("ik_config", None)
        human_height = float(frax_options.pop("human_height", options.pop("actual_human_height", 1.75)))
        for key in ("ik_config", "target_robot", "verbose", "robot_xml"):
            options.pop(key, None)
        return FraxBodyRetargeter(
            python=str(frax_options.pop("python")),
            urdf=str(frax_options.pop("urdf")),
            spheres=str(frax_options.pop("spheres")),
            ik_config=str(ik_config),
            human_height=human_height,
            framerate=float(frax_options.pop("framerate", config.rate_hz)),
            timeout_ms=float(frax_options.pop("timeout_ms", config.freshness_timeout_ms)),
            startup_timeout_ms=float(frax_options.pop("startup_timeout_ms", config.startup_timeout_ms)),
            joint_names=joint_names,
            **frax_options,
        )
    options.pop("target_robot", None)
    options.pop("ik_config", None)
    options.pop("verbose", None)
    human_height = float(soma_options.pop("human_height", options.pop("actual_human_height", 1.75)))
    options.pop("robot_xml", None)
    return SomaBodyRetargeter(
        python=str(soma_options.pop("python")),
        robot=str(soma_options.pop("robot", "rp1")),
        calibration=str(soma_options.pop("calibration")),
        calibration_reference=str(soma_options.pop("calibration_reference", "pico")),
        human_height=human_height,
        apply_feet_stabilizer=bool(soma_options.pop("apply_feet_stabilizer", False)),
        clip_floor_snap=bool(soma_options.pop("clip_floor_snap", False)),
        foot_clamp_anti_float=bool(soma_options.pop("foot_clamp_anti_float", False)),
        foot_clamp_anti_penetration=bool(soma_options.pop("foot_clamp_anti_penetration", False)),
        persist_ik_solver=bool(soma_options.pop("persist_ik_solver", True)),
        timeout_ms=float(soma_options.pop("timeout_ms", config.freshness_timeout_ms)),
        startup_timeout_ms=float(soma_options.pop("startup_timeout_ms", config.startup_timeout_ms)),
        framerate=float(soma_options.pop("framerate", config.rate_hz)),
        joint_names=joint_names,
        **soma_options,
    )


def build_processors(
    config: TeleopConfig,
    *,
    robot_visualization_config: Any | None = None,
    capture_visualization: bool = False,
) -> list[Any]:
    processors = []
    for name in config.processors:
        options = dict(config.processor_options.get(name, {}))
        if name in RP1_BODY_PROCESSORS:
            build_fk_reference = bool(options.pop("build_fk_reference", False))
            options["capture_visualization"] = bool(capture_visualization)
            options["visualization_required"] = bool(
                config.visualization.get("required", False)
            )
            if robot_visualization_config is not None:
                expected_joint_names = robot_visualization_config.joint_names
                expected_body_names = robot_visualization_config.body_names
            else:
                expected_joint_names, expected_body_names = resolve_rp1_layout(
                    target_robot=options.get("target_robot"),
                    joint_count=options.get("joint_count"),
                )
            options["joint_count"] = len(expected_joint_names)
            options["joint_names"] = expected_joint_names
            reference_builder = None
            if build_fk_reference:
                robot_xml = options.get("robot_xml")
                if not robot_xml:
                    raise ValueError(
                        f"{name}.build_fk_reference requires the robot_xml option"
                    )
                if (
                    robot_visualization_config is not None
                    and robot_visualization_config.mjcf_path != Path(robot_xml).expanduser().resolve()
                ):
                    raise ValueError(f"visualization MJCF must match {name}.robot_xml")
                reference_builder = MuJoCoFKReferenceBuilder(
                    robot_xml,
                    expected_joint_names=expected_joint_names,
                    expected_body_names=expected_body_names,
                )
                if any(output["type"] == "ros2_ufo_latent" and output["processor"] == name
                       for output in config.outputs):
                    # Match the encoder's float32 qpos while retaining float64 FK for derivatives.
                    def ufo_reference(qpos, frame, fk=reference_builder):
                        return fk(qpos.astype("float32"), frame, dtype="float64")
                    reference_builder = ufo_reference
            if options.get("robot_height_target") is not None:
                options.setdefault("align_pelvis_xy_yaw", False)
                options.setdefault("height_strategy", "none")
            shared = _pop_known(options, _BODY_PROCESSOR_OPTION_KEYS)
            backend = _build_body_backend(config, name=name, options=options)
            processors.append(
                RP1BodyProcessor(
                    backend,
                    name=name,
                    reference_builder=reference_builder,
                    **shared,
                )
            )
        elif name in RP_HAND_PROCESSORS:
            side = "left" if name == "rp_hand_left" else "right"
            processors.append(RPHandProcessor(side=side, name=name, **options))
        elif name == "roboparty_arm_ik":
            calibration_keys = ("robot_R_source", "waist_offset_m", "recenter_head_translation", "left_local_rotation", "right_local_rotation", "wrist_source")
            calibration = {key: options.pop(key) for key in calibration_keys if key in options}
            if "robot_R_source" not in calibration or "waist_offset_m" not in calibration:
                raise ValueError("roboparty_arm_ik requires explicit robot_R_source and waist_offset_m calibration")
            mapper = CalibratedArmTargetMapper(**calibration)
            processors.append(RobopartyArmIKProcessor(factory=create_roboparty_arm_ik, target_mapper=mapper, **options))
    return processors


def build_sinks(config: TeleopConfig) -> tuple[dict[str, list[Any]], list[Any]]:
    routes: dict[str, list[Any]] = {name: [] for name in config.processors}
    all_sinks = []
    for output in config.outputs:
        values = dict(output)
        kind = values.pop("type")
        processor = values.pop("processor", None)
        if processor is None:
            raise ValueError("each output must declare its processor route")
        if processor not in config.processors:
            raise ValueError(
                f"output routes to unconfigured processor {processor!r}; "
                f"configured processors={list(config.processors)!r}"
            )
        if kind == "zmq":
            sink = ZmqSink(**values)
        elif kind in {"sim2real_zmq", "sim2real_motion_zmq"}:
            sink = Sim2RealMotionZmqSink(**values)
        elif kind == "ros2_ufo_latent":
            if not config.supervision.get("enabled"):
                raise ValueError("ros2_ufo_latent requires supervision for independent controls")
            if config.source_mode != "callback":
                raise ValueError("ros2_ufo_latent requires input.mode: callback for coherent PICO snapshots")
            from .sinks.ros2 import Ros2UFOLatentSink
            sink = Ros2UFOLatentSink(**values)
        elif kind == "ros2_float_array":
            if values.get("sparse5_topic") is not None:
                robot_xml = (config.processor_options.get(processor) or {}).get("robot_xml")
                if not robot_xml:
                    raise ValueError("ROS 2 sparse5 output requires the RP1 robot_xml option")
                values["sparse5_builder"] = RP1Sparse5ReferenceBuilder(robot_xml)
                if values.pop("sparse5_view", False):
                    from .visualization.sparse5 import Sparse5Viewer

                    values["sparse5_viewer"] = Sparse5Viewer()
            sink = Ros2FloatArraySink(**values)
        elif kind == "ros2_dexhand":
            if "side" not in values and processor in RP_HAND_PROCESSORS:
                values["side"] = "left" if processor == "rp_hand_left" else "right"
            if "topic" not in values and values.get("side") in DEFAULT_DEXHAND_TOPICS:
                values["topic"] = DEFAULT_DEXHAND_TOPICS[values["side"]]
            sink = Ros2DexHandSink(**values)
        elif kind in {"ros2", "ros2_joint_state"}:
            values.setdefault("joint_names", ARM_JOINT_NAMES)
            sink = Ros2JointStateSink(**values)
        else:
            raise ValueError(f"unsupported output type: {kind}")
        routes.setdefault(processor, []).append(sink)
        all_sinks.append(sink)
    return routes, all_sinks


def _teleop_visualization_layers(config: TeleopConfig) -> Any | None:
    raw = config.visualization.get("layers")
    if not raw:
        return None
    from .visualization import TELEOP_LAYER_DEFAULTS, visualization_layers_from_mapping

    return visualization_layers_from_mapping(raw, defaults=TELEOP_LAYER_DEFAULTS)


def _build_info(config: TeleopConfig) -> dict[str, Any]:
    """Identify the running teleop for session metadata (commit + config hash)."""

    from .config import config_to_effective_dict

    info: dict[str, Any] = {}
    try:
        from importlib.metadata import version

        info["version"] = version("roboparty-teleop")
    except Exception:
        info["version"] = None
    package_dir = Path(__file__).resolve().parent
    try:
        commit = subprocess.run(
            ["git", "-C", str(package_dir), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=2.0, check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(package_dir), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True, text=True, timeout=2.0, check=True,
        ).stdout.strip()
        info["commit"] = commit or None
        info["dirty"] = bool(dirty)
    except Exception:
        info["commit"] = None
        info["dirty"] = None
    try:
        effective = json.dumps(config_to_effective_dict(config), sort_keys=True, default=str)
        info["config_sha256"] = hashlib.sha256(effective.encode("utf-8")).hexdigest()
    except Exception:
        info["config_sha256"] = None
    return info


class UnifiedTeleopRunner:
    def __init__(self, config: TeleopConfig, *, sdk: Any | None = None) -> None:
        self.config, self.sdk = config, sdk
        self._input_selector = FrameSelector(
            set(config.components), config.acquisition_plan
        )
        self._observers: list[Any] = []
        self._supervision_enabled = bool(config.supervision.get("enabled", False))
        self._supervisor_worker: SupervisedOutputWorker | None = None
        self._keyboard = KeyboardButtons(
            on_change=self._on_keyboard_buttons,
            reference_only=any(output["type"] == "ros2_ufo_latent" for output in config.outputs),
        )
        self._last_button_frame: Any | None = None
        self._pico_stop_held = False
        self._body_restart_clock = 0
        robot_visualization_config = None
        capture_visualization = False
        frame_snapshot_factory = None
        if config.visualization.get("enabled", False):
            from .visualization import (
                AsyncMjviserObserver,
                GMRHealthConfig,
                PicoVisualizationConfig,
                PicoViserBackend,
                VisualizationSnapshot,
                load_robot_visualization_config,
                visualization_layers_from_mapping,
            )

            layers = _teleop_visualization_layers(config)
            load_robot_yaml = bool(config.visualization.get("robot_config")) and (
                layers is None or layers.robot_reference
            )
            if load_robot_yaml:
                robot_visualization_config = load_robot_visualization_config(
                    config.visualization["robot_config"]
                )
                if layers is None:
                    layers = robot_visualization_config.layers
                else:
                    robot_visualization_config = replace(
                        robot_visualization_config, layers=layers
                    )
                if config.visualization.get("port") is not None:
                    robot_visualization_config = replace(
                        robot_visualization_config,
                        port=int(config.visualization["port"]),
                    )
                if self._supervision_enabled:
                    robot_visualization_config = replace(
                        robot_visualization_config,
                        gmr_health=GMRHealthConfig(
                            delayed_after_ms=config.supervision["delayed_after_ms"],
                            stale_after_ms=config.supervision["stale_after_ms"],
                            rate_window_s=config.supervision["rate_window_s"],
                        ),
                    )
            if layers is None:
                layers = visualization_layers_from_mapping(
                    {
                        "pico_body": True,
                        "pico_hands": True,
                        "pico_controllers": False,
                        "scaled_body": False,
                        "robot_reference": False,
                    }
                )
            capture_visualization = layers.needs_retarget_capture()
            render_hz = float(config.visualization.get("render_hz", 30.0))
            required = bool(config.visualization.get("required", False))
            if layers.robot_reference:
                if robot_visualization_config is None:
                    raise ValueError("robot_reference requires visualization.robot_config")
                assert_rp1_visualization_layout(
                    robot_visualization_config.joint_names,
                    robot_visualization_config.body_names,
                )
                self._observers.append(
                    AsyncMjviserObserver(
                        robot_visualization_config,
                        render_hz=render_hz,
                        required=required,
                        keyboard=self._keyboard,
                    )
                )
            elif layers.any_pico() or layers.scaled_body:
                pico_config = PicoVisualizationConfig(
                    name="pico",
                    layers=layers,
                    port=config.visualization.get("port", 8080),
                )
                self._observers.append(
                    AsyncMjviserObserver(
                        pico_config,
                        backend_factory=partial(PicoViserBackend, keyboard=self._keyboard),
                        render_hz=render_hz,
                        required=required,
                        keyboard=self._keyboard,
                    )
                )
            if layers.any_pico() and not capture_visualization:
                frame_snapshot_factory = VisualizationSnapshot.from_pico_frame
        if config.pico_topics.get("enabled", False):
            from .tools.pico_topics import PicoTopicObserver

            self._observers.append(
                PicoTopicObserver(
                    required=bool(config.pico_topics.get("required", False)),
                    topics=config.pico_topics.get("topics"),
                    components=config.components,
                )
            )
        self._processors = build_processors(
            config,
            robot_visualization_config=robot_visualization_config,
            capture_visualization=capture_visualization,
        )
        routes, self._sinks = build_sinks(config)
        self._source_sinks = [sink for sink in self._sinks if hasattr(sink, "on_source_sample")]
        self._controller_stop = config.supervision.get("controller_stop", True)
        normalizer = (
            PNLinkFrameNormalizer()
            if config.source == "pnlink"
            else XRobotFrameNormalizer()
        )
        self.pipeline = TeleopPipeline(
            normalizer, self._input_selector, self._processors,
            {} if self._supervision_enabled else routes,
            freshness_timeout_ms=config.freshness_timeout_ms,
            command_gate="always" if self._supervision_enabled else config.command_gate,
            observers=self._observers,
            frame_snapshot_factory=frame_snapshot_factory,
            visualization_required=bool(
                config.visualization.get("required", False)
            ),
        )
        if self._supervision_enabled:
            supervisor = ReferenceSupervisor(
                delayed_after_ms=config.supervision["delayed_after_ms"],
                stale_after_ms=config.supervision["stale_after_ms"],
                stale_action=config.supervision["stale_action"],
                rate_window_s=config.supervision["rate_window_s"],
            )
            deploy_policy = None
            deploy_services = None
            if config.deploy.get("enabled"):
                from .deploy import DeployReferencePolicy, DeployTeleopServices

                names = body_processor_names(config.processors)
                deploy = config.deploy
                deploy_policy = DeployReferencePolicy(
                    processor=names[0],
                    idle_root_position=deploy["idle_root_position"],
                    idle_root_orientation=deploy["idle_root_orientation"],
                    idle_joint_position=deploy["idle_joint_position"],
                    publish_joint_offsets=deploy.get("publish_joint_offsets"),
                    publish_root_pitch_offset=deploy.get("publish_root_pitch_offset", 0.0),
                    publish_root_height_offset=deploy.get("publish_root_height_offset", 0.0),
                    transition_steps=deploy["transition_steps"],
                    source_timeout_ms=deploy["source_timeout_ms"],
                )
                if deploy["services"]:
                    deploy_services = DeployTeleopServices(
                        deploy_policy,
                        start_service=deploy["start_service"],
                        stop_service=deploy["stop_service"],
                    )
            body_names = body_processor_names(config.processors)
            control_enabled = bool((config.control or {}).get("enabled", False))
            if control_enabled and deploy_policy is None and config.control["publish_on_start"]:
                supervisor.force_manual_stop()
            self._supervisor_worker = SupervisedOutputWorker(
                supervisor,
                routes,
                self.pipeline.encoder,
                output_rate_hz=config.supervision["output_rate_hz"],
                publish_mode=config.supervision.get("publish_mode", "fixed_rate"),
                observers=self._observers,
                deploy_policy=deploy_policy,
                deploy_services=deploy_services,
                primary_processor=body_names[0] if body_names else None,
                # Without the control API nobody could grant E, so keep the
                # historical always-publish behaviour.
                publish_enabled=(
                    True if not control_enabled
                    else bool(config.control["publish_on_start"])
                ),
            )
        self._pn_source: Any = None
        self._control: Any = None
        self._control_server: Any = None
        if self._supervisor_worker is not None and (config.control or {}).get("enabled"):
            from .control import ControlServer, TeleopController

            self._control = TeleopController(
                self._supervisor_worker,
                source=config.source,
                pn_command=(self._send_pn_command if config.source == "pnlink" else None),
                pn_generation=(self._pn_generation if config.source == "pnlink" else None),
                build=_build_info(config),
                lease_timeout_s=float(config.control.get("lease_timeout_ms", 0.0)) / 1000.0,
            )
            self._control_server = ControlServer(
                self._control,
                command_endpoint=config.control["command_endpoint"],
                status_endpoint=config.control["status_endpoint"],
                status_rate_hz=config.control["status_rate_hz"],
            )
        self._buffer: LatestFrameBuffer[Any] = LatestFrameBuffer()
        self._source: Any = None
        self._close_errors: list[BaseException] = []

    def _open(self) -> None:
        opened = []
        try:
            for observer in self._observers:
                observer.start()
            for processor in self._processors:
                starter = getattr(processor, "start", None)
                if starter is not None:
                    starter()
            if not self._supervision_enabled:
                for sink in self._sinks:
                    sink.open()
                    opened.append(sink)
            if self._supervisor_worker is not None:
                self._supervisor_worker.start()
            if self._control_server is not None:
                self._control_server.start()
        except BaseException:
            if self._control_server is not None:
                try:
                    self._control_server.stop()
                except BaseException:
                    pass
            try:
                self._keyboard.close()
            except BaseException:
                pass
            if self._supervisor_worker is not None:
                try:
                    self._supervisor_worker.stop()
                except BaseException:
                    pass
            for sink in reversed(opened):
                try:
                    sink.close()
                except BaseException:
                    pass
            for observer in reversed(self._observers):
                try:
                    observer.close()
                except BaseException:
                    pass
            for processor in reversed(self._processors):
                closer = getattr(processor, "close", None)
                if closer is None:
                    continue
                try:
                    closer()
                except BaseException:
                    pass
            raise

    def _close(self, *, source_close_timeout_s: float = 2.0) -> None:
        restore_default_signals()
        errors: list[BaseException] = []
        if getattr(self, "_control_server", None) is not None:
            try:
                self._control_server.stop()
            except BaseException as exc:
                errors.append(exc)
        if self._supervisor_worker is not None:
            try:
                self._supervisor_worker.stop()
            except BaseException as exc:
                errors.append(exc)
        try:
            self._keyboard.close()
        except BaseException as exc:
            errors.append(exc)
        if self._source is not None:
            close = getattr(self._source, "stop", getattr(self._source, "close", None))
            if close is not None:
                try:
                    if not run_with_timeout(
                        close,
                        timeout_s=source_close_timeout_s,
                        name="XRobot source close",
                    ):
                        errors.append(TimeoutError("XRobot source close timed out"))
                except BaseException as exc:
                    errors.append(exc)
        for observer in reversed(self._observers):
            try:
                observer.close()
            except BaseException as exc:
                errors.append(exc)
        if not self._supervision_enabled:
            for sink in reversed(self._sinks):
                try:
                    sink.close()
                except BaseException as exc:
                    errors.append(exc)
        for processor in reversed(getattr(self, "_processors", ())):
            closer = getattr(processor, "close", None)
            if closer is None:
                continue
            try:
                closer()
            except BaseException as exc:
                errors.append(exc)
        self._close_errors = errors
        for error in errors:
            print(f"Shutdown cleanup failed: {type(error).__name__}: {error}", file=sys.stderr)

    def run(self) -> None:
        self._open()
        try:
            self._keyboard.start()
            if self.config.source_mode == "polling":
                self._run_polling()
            else:
                self._run_callback(native=self.config.source_mode == "callback")
        except KeyboardInterrupt:
            print("Interrupted; shutting down…", file=sys.stderr)
            raise
        finally:
            self._close()

    @staticmethod
    def _raw_button(frame: Any, side: str, name: str) -> bool | None:
        controller = getattr(frame, "controllers", {}).get(side)
        if controller is None:
            return None
        if isinstance(controller, Mapping):
            for key in (f"{name}_button", name):
                if key in controller:
                    value = controller[key]
                    return None if value is None else bool(value)
            return None
        value = getattr(controller, name, None)
        return None if value is None else bool(value)

    def _overlay_keyboard_buttons(self, frame: Any | None) -> Any:
        levels = {
            "right": self._keyboard.right_primary,
            "left": self._keyboard.left_primary,
        }
        if self.config.acquisition_plan.enabled("controllers", "primary"):
            # A missing pad must stay unknown: reporting it as released would
            # let a held A re-arm output.
            levels = {side: True for side, pressed in levels.items() if pressed}
        if frame is None:
            return SourceFrame(
                timestamp_ns=0,
                controllers={
                    side: {"primary_button": pressed}
                    for side, pressed in levels.items()
                },
            )
        if not levels:
            return frame
        controllers = dict(getattr(frame, "controllers", {}) or {})
        for side, pressed in levels.items():
            controllers[side] = {
                **(controllers.get(side) or {}), "primary_button": pressed
            }
        return replace(frame, controllers=controllers)

    def _observe_button_levels(self, frame: Any | None, *, from_source: bool = False) -> None:
        merged = self._overlay_keyboard_buttons(frame)
        if self._supervisor_worker is not None:
            gate = self._supervisor_worker
            if from_source and any(output["type"] == "ros2_ufo_latent" for output in self.config.outputs):
                # UFO controls already reached the consumer; re-arm must not block SDK ingress on encoding.
                gate = gate.supervisor
            # Remember physical X separately. Missing pad samples must neither
            # clear a held X nor keep a released keyboard X latched forever.
            stop = self._keyboard.left_primary
            if self._controller_stop:
                physical_stop = self._raw_button(frame, "left", "primary")
                if from_source and physical_stop is not None:
                    self._pico_stop_held = physical_stop
                stop = stop or (physical_stop if from_source else self._pico_stop_held)
            gate.observe_buttons(
                right_primary=self._raw_button(merged, "right", "primary"),
                right_secondary=self._raw_button(merged, "right", "secondary"),
                left_primary=stop,
            )
        if self.pipeline.recovery_pending:
            self.pipeline.handle_recovery_frame(merged, body_ready=False)

    def _observe_supervisor_buttons(self, frame: Any) -> None:
        self._observe_source_sample(frame)
        self._last_button_frame = frame
        if self._supervisor_worker is None:
            return
        self._observe_button_levels(frame, from_source=True)

    def _observe_source_sample(self, frame: Any) -> None:
        if frame is not None:
            control = getattr(self, "_control", None)
            if control is not None:
                control.observe_source_frame(frame)
            for observer in [*self._observers, *self._source_sinks]:
                callback = getattr(observer, "on_source_sample", None)
                if callback is not None:
                    callback(frame)

    def _buffer_callback_frame(self, frame: Any) -> None:
        self._observe_source_sample(frame)
        self._buffer.put(frame)

    def _on_keyboard_buttons(self) -> None:
        self._observe_button_levels(self._last_button_frame)

    def _buffer_supervised_callback_frame(self, frame: Any) -> None:
        """Latch controller state before latest-frame buffering can conflate it."""

        if int(getattr(frame, "received_monotonic_ns", 0) or 0) <= 0:
            frame = replace(frame, received_monotonic_ns=time.monotonic_ns())
        self._observe_supervisor_buttons(frame)
        self._buffer.put(frame)

    def _produce_supervised_references(
        self, frame: Any, *, changed_components: frozenset[str]
    ) -> None:
        assert self._supervisor_worker is not None
        input_observed_monotonic_ns = int(
            getattr(frame, "received_monotonic_ns", 0) or time.monotonic_ns()
        )
        try:
            references = self.pipeline.handle_source_frame(
                frame, changed_components=changed_components
            )
        except BaseException as exc:
            for observer in self._observers:
                setter = getattr(observer, "set_health_error", None)
                if setter is not None:
                    setter(str(exc))
            raise
        for reference in references:
            if any(output["type"] == "ros2_ufo_latent"
                   and output["processor"] == reference.processor
                   for output in self.config.outputs):
                reference = replace(reference, metadata={
                    **reference.metadata,
                    "input_observed_monotonic_ns": input_observed_monotonic_ns,
                })
            self._supervisor_worker.observe(
                reference,
                input_observed_monotonic_ns=input_observed_monotonic_ns,
            )
        self._supervisor_worker.raise_if_failed()

    def _freshness_key(self, frame: Any) -> Any:
        if "body" in self.config.components:
            return body_freshness_key(frame)
        return int(frame.timestamp_ns)

    def _primary_freshness_changed(
        self,
        frame: Any,
        changed_components: frozenset[str],
        previous_key: Any,
        *,
        allow_clock_reset: bool = False,
    ) -> tuple[bool, Any]:
        key = self._freshness_key(frame)
        if "body" in self.config.components:
            current_clock = body_clock_from_freshness_key(key)
            previous_clock = body_clock_from_freshness_key(previous_key)
            clock_rolled_back = (
                current_clock > 0
                and previous_clock > 0
                and current_clock < previous_clock
            )
            if clock_rolled_back and allow_clock_reset:
                previous_candidate = self._body_restart_clock
                self._body_restart_clock = current_clock
                # After a confirmed gap, require advancing samples, not one old cached frame.
                if 0 < previous_candidate < current_clock:
                    clock_rolled_back = False
                    self._body_restart_clock = 0
            else:
                self._body_restart_clock = 0
            return (
                key is not None
                and "body" in changed_components
                and key != previous_key
                and not clock_rolled_back
            ), key
        return auxiliary_tracking_changed(frame, changed_components), key

    def _classify_component_changes(
        self,
        frame: Any,
        changed_components: frozenset[str],
        previous_primary_key: Any,
        *,
        allow_clock_reset: bool = False,
    ) -> tuple[frozenset[str], bool, Any]:
        primary_changed, primary_key = self._primary_freshness_changed(
            frame, changed_components, previous_primary_key,
            allow_clock_reset=allow_clock_reset,
        )
        routed = changed_components
        if (
            "body" in self.config.components
            and "body" in routed
            and primary_key is not None
            and not primary_changed
        ):
            # B -> unavailable -> the same cached B is a presence transition,
            # not a new control sample. Do not republish or retarget that cache.
            routed = frozenset(token for token in routed if token != "body")
        return routed, primary_changed, primary_key

    def _build_polling_source(self) -> Any:
        if self.config.source == "pnlink":
            pn = dict(self.config.pn or {})
            raw_network = pn.get("network") if isinstance(pn.get("network"), Mapping) else {}
            network_fields = {
                key: pn[key]
                for key in ("local_ip", "local_port", "server_ip", "server_port")
                if key in pn
            }
            network_fields.update(raw_network)
            network = PNLinkNetworkConfig(**network_fields) if network_fields else PNLinkNetworkConfig()
            self._pn_source = PNLinkPollingSource(
                network,
                sdk_dir=pn.get("sdk_dir"),
                rate_hz=self.config.rate_hz,
                acquisition_plan=self._input_selector.acquisition_plan,
                provider=str(pn.get("provider", "sdk")),
                replay_path=pn.get("replay_path"),
                loop_replay=bool(pn.get("loop_replay", False)),
                position_scale=float(pn.get("position_scale", 0.01)),
                native_axes=bool(pn.get("native_axes", True)),
            )
            return self._pn_source
        return XRobotPollingSource(
            self.sdk,
            require_body="body" in self.config.components,
            emit_without_body=True,
            acquisition_plan=self._input_selector.acquisition_plan,
        )

    def _send_pn_command(self, key: str) -> bool:
        source = self._pn_source
        if source is None:
            return False
        return bool(source.send_command(key))

    def _pn_generation(self) -> int:
        source = self._pn_source
        return 0 if source is None else int(source.generation)

    def _run_polling(self) -> None:
        if self._supervision_enabled:
            # Supervised polling uses a dedicated input thread so a slow GMR
            # solve cannot prevent PICO A/B edges from reaching Supervisor.
            self._run_supervised_callback(native=False)
            return
        source = self._build_polling_source()
        self._source = source
        source.start()
        period = 1.0 / self.config.rate_hz
        last_frame_timestamp = None
        last_freshness_key = None
        last_new_frame = time.monotonic()
        ever_received = False
        recovery_pending = False
        component_tracker = SourceComponentTracker(
            self.config.components,
            acquisition_plan=self._input_selector.acquisition_plan,
        )
        while True:
            started = time.monotonic()
            frame = source.poll()
            self._observe_source_sample(frame)
            now = time.monotonic()
            if (
                ever_received
                and not recovery_pending
                and (now - last_new_frame) * 1000
                > self.config.freshness_timeout_ms
            ):
                # Check the gap before the frame that ended it refreshes time.
                print("XR polling source lost; waiting for PICO right A")
                self.pipeline.handle_tracking_lost()
                recovery_pending = True
            frame_changed = False
            freshness_changed = False
            if frame is not None:
                changed_components = component_tracker.observe(frame)
                frame_changed = frame.timestamp_ns != last_frame_timestamp
                if frame_changed:
                    last_frame_timestamp = frame.timestamp_ns
                (
                    changed_components,
                    freshness_changed,
                    freshness_key,
                ) = self._classify_component_changes(
                    frame, changed_components, last_freshness_key,
                    allow_clock_reset=(ever_received and (now - last_new_frame) * 1000
                                       > self.config.freshness_timeout_ms),
                )
                if freshness_changed:
                    last_freshness_key = freshness_key
                    last_new_frame = now
                    ever_received = True

                if recovery_pending and (
                    frame_changed or freshness_changed or changed_components
                ):
                    body_ready = (
                        (
                            "body" not in self.config.components
                            or body_freshness_key(frame) is not None
                        )
                        and ever_received
                        and (now - last_new_frame) * 1000
                        <= self.config.freshness_timeout_ms
                    )
                    if self.pipeline.handle_recovery_frame(
                        self._overlay_keyboard_buttons(frame), body_ready=body_ready
                    ):
                        self.pipeline.handle_source_frame(
                            frame,
                            changed_components=changed_components,
                        )
                        recovery_pending = False
                        print("XR processing resumed by PICO right A")
                    elif changed_components:
                        self.pipeline.handle_source_frame(
                            frame, changed_components=changed_components
                        )
                elif changed_components:
                    self.pipeline.handle_source_frame(
                        frame, changed_components=changed_components
                    )

            timeout_ms = (
                self.config.startup_timeout_ms
                if not ever_received
                else self.config.freshness_timeout_ms
            )
            if (now - last_new_frame) * 1000 > timeout_ms:
                if not ever_received:
                    raise RuntimeError("XR polling source did not produce its first frame before timeout")
                if not recovery_pending:
                    print("XR polling source lost; waiting for PICO right A")
                    self.pipeline.handle_tracking_lost()
                    recovery_pending = True
                elif frame is not None:
                    self.pipeline.handle_recovery_frame(
                        self._overlay_keyboard_buttons(frame), body_ready=False
                    )
            elapsed = time.monotonic() - started
            time.sleep(max(0.0, period - elapsed))

    def _run_callback(self, *, native: bool) -> None:
        if self._supervision_enabled:
            self._run_supervised_callback(native=native)
            return
        if native:
            self._source = XRobotNativeCallbackSource(
                self._buffer_callback_frame,
                self.sdk,
                require_body="body" in self.config.components,
                emit_without_body=True,
                acquisition_plan=self._input_selector.acquisition_plan,
            )
        else:
            polling = self._build_polling_source()
            self._source = PollingCallbackAdapter(
                polling, self._buffer.put, period_s=1.0/self.config.rate_hz,
                sample_callback=self._observe_source_sample,
            )
        self._source.start()
        generation = 0
        ever_received = False
        recovery_pending = False
        last_freshness_key = None
        last_new_frame = time.monotonic()
        component_tracker = SourceComponentTracker(
            self.config.components,
            acquisition_plan=self._input_selector.acquisition_plan,
        )
        while True:
            timeout_ms = self.config.freshness_timeout_ms if ever_received else self.config.startup_timeout_ms
            frame, next_generation = self._buffer.wait_next(generation, timeout_ms / 1000.0)
            check_error = getattr(self._source, "raise_if_failed", None)
            if check_error is not None:
                check_error()
            now = time.monotonic()
            if (
                ever_received
                and not recovery_pending
                and (now - last_new_frame) * 1000
                > self.config.freshness_timeout_ms
            ):
                # A queued frame can arrive after the deadline while processing
                # was busy. Record the loss before it refreshes the clock.
                print("XR callback source lost; waiting for PICO right A")
                self.pipeline.handle_tracking_lost()
                recovery_pending = True
            if next_generation > generation and frame is not None:
                generation = next_generation
                changed_components = component_tracker.observe(frame)
                (
                    changed_components,
                    freshness_changed,
                    freshness_key,
                ) = self._classify_component_changes(
                    frame, changed_components, last_freshness_key,
                    allow_clock_reset=(ever_received and (now - last_new_frame) * 1000
                                       > self.config.freshness_timeout_ms),
                )
                if freshness_changed:
                    last_freshness_key = freshness_key
                    last_new_frame = now
                    ever_received = True

                if recovery_pending:
                    body_ready = (
                        (
                            "body" not in self.config.components
                            or body_freshness_key(frame) is not None
                        )
                        and ever_received
                        and (now - last_new_frame) * 1000
                        <= self.config.freshness_timeout_ms
                    )
                    if self.pipeline.handle_recovery_frame(
                        self._overlay_keyboard_buttons(frame), body_ready=body_ready
                    ):
                        self.pipeline.handle_source_frame(
                            frame,
                            changed_components=changed_components,
                        )
                        recovery_pending = False
                        print("XR processing resumed by PICO right A")
                    elif changed_components:
                        self.pipeline.handle_source_frame(
                            frame, changed_components=changed_components
                        )
                elif changed_components:
                    self.pipeline.handle_source_frame(
                        frame, changed_components=changed_components
                    )

            if not ever_received and (
                now - last_new_frame
            ) * 1000 > self.config.startup_timeout_ms:
                raise RuntimeError("XR source did not produce its first frame before timeout")
            if (
                ever_received
                and (now - last_new_frame) * 1000
                > self.config.freshness_timeout_ms
                and not recovery_pending
            ):
                print("XR callback source lost; waiting for PICO right A")
                self.pipeline.handle_tracking_lost()
                recovery_pending = True
            elif (
                recovery_pending
                and (now - last_new_frame) * 1000
                > self.config.freshness_timeout_ms
                and frame is not None
            ):
                self.pipeline.handle_recovery_frame(
                    self._overlay_keyboard_buttons(frame), body_ready=False
                )

    def _run_supervised_callback(self, *, native: bool) -> None:
        if native:
            self._source = XRobotNativeCallbackSource(
                self._buffer_supervised_callback_frame,
                self.sdk,
                require_body="body" in self.config.components,
                emit_without_body=True,
                acquisition_plan=self._input_selector.acquisition_plan,
            )
        else:
            polling = self._build_polling_source()
            self._source = PollingCallbackAdapter(
                polling,
                self._buffer.put,
                period_s=1.0 / self.config.rate_hz,
                sample_callback=self._observe_supervisor_buttons,
            )
        self._source.start()
        generation = 0
        ever_received = False
        input_stale = False
        last_freshness_key = None
        last_new_frame = time.monotonic()
        component_tracker = SourceComponentTracker(
            self.config.components,
            acquisition_plan=self._input_selector.acquisition_plan,
        )
        while True:
            timeout_ms = (
                self.config.freshness_timeout_ms
                if ever_received
                else self.config.startup_timeout_ms
            )
            frame, next_generation = self._buffer.wait_next(
                generation, timeout_ms / 1000.0
            )
            check_error = getattr(self._source, "raise_if_failed", None)
            if check_error is not None:
                check_error()
            now = time.monotonic()
            if (
                ever_received
                and not input_stale
                and (now - last_new_frame) * 1000
                > self.config.freshness_timeout_ms
            ):
                # Reset retarget continuity before processing the frame that
                # ended a long input gap. The Supervisor independently keeps
                # final output fail-closed until its recovery conditions pass.
                print(
                    "PICO Body stale; retarget producer paused, "
                    "Supervisor remains active"
                )
                self.pipeline.handle_input_stale()
                assert self._supervisor_worker is not None
                self._supervisor_worker.mark_stale()
                input_stale = True
            if next_generation > generation and frame is not None:
                generation = next_generation
                changed_components = component_tracker.observe(frame)
                (
                    changed_components,
                    freshness_changed,
                    freshness_key,
                ) = self._classify_component_changes(
                    frame, changed_components, last_freshness_key,
                    allow_clock_reset=(ever_received and (now - last_new_frame) * 1000
                                       > self.config.freshness_timeout_ms),
                )
                if freshness_changed:
                    last_freshness_key = freshness_key
                    last_new_frame = now
                    ever_received = True
                    input_stale = False
                if changed_components:
                    self._produce_supervised_references(
                        frame, changed_components=changed_components
                    )

            if not ever_received and (
                now - last_new_frame
            ) * 1000 > self.config.startup_timeout_ms:
                raise RuntimeError(
                    "XR source did not produce its first Body frame before timeout"
                )
            if (
                ever_received
                and (now - last_new_frame) * 1000
                > self.config.freshness_timeout_ms
                and not input_stale
            ):
                print("PICO Body stale; retarget producer paused, Supervisor remains active")
                self.pipeline.handle_input_stale()
                assert self._supervisor_worker is not None
                self._supervisor_worker.mark_stale()
                input_stale = True
            assert self._supervisor_worker is not None
            self._supervisor_worker.raise_if_failed()
            if self._control_server is not None:
                self._control_server.raise_if_failed()

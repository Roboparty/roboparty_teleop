"""Three URDF scenes under one moving robot root."""

import viser
import threading
from viser.extras import ViserUrdf
from viser.transforms import SO3

from ..config import PreviewConfig
from ..contracts.targets import TargetSnapshot
from .model import RobotModel
from .layers import DiagnosticLayers


class ViserBackend:
    def __init__(self, config: PreviewConfig):
        self._lock = threading.RLock()
        self._latest = None
        self.model = RobotModel(config)
        self.server = viser.ViserServer(host=config.host, port=config.port, label="RP1 Teleop")
        try:
            self.server.gui.configure_theme(show_logo=False, show_share_button=False,
                                            brand_color=(32, 140, 116))
            self.server.scene.set_up_direction("+z")
            self.server.scene.add_grid("/ground", plane="xy", width=6, height=6,
                                       cell_size=0.25, section_size=1.0)
            self.root = self.server.scene.add_frame("/robot", show_axes=False)
            self.server.scene.add_label("/robot/label", "Final target", position=(0, 0, 1.05))
            self.body_view = ViserUrdf(self.server, self.model.body, root_node_name="/robot/body",
                                      mesh_color_override=(0.48, 0.53, 0.57))
            self.hand_roots = {
                side: self.server.scene.add_frame(f"/robot/{side}_hand", show_axes=False,
                                                  axes_length=0.09, axes_radius=0.002)
                for side in self.model.hands
            }
            self.hand_views = {
                side: ViserUrdf(self.server, model, root_node_name=f"/robot/{side}_hand",
                                mesh_color_override=(0.28, 0.53, 0.63) if side == "left" else (0.66, 0.43, 0.35))
                for side, model in self.model.hands.items()
            }
            self.server.gui.add_markdown("### RP1 + rphand")
            self.status = self.server.gui.add_text("State", initial_value="Ready", disabled=True)
            self.runtime_status = self.server.gui.add_markdown("")
            self.sequence = self.server.gui.add_number("Target", initial_value=0, disabled=True)
            self.layers = DiagnosticLayers(self.server, config, self._refresh)
            with self.server.gui.add_folder("View", expand_by_default=False):
                body = self.server.gui.add_checkbox("Body", initial_value=True)
                left = self.server.gui.add_checkbox("Left hand", initial_value=True)
                right = self.server.gui.add_checkbox("Right hand", initial_value=True)
                axes = self.server.gui.add_checkbox("Wrist axes", initial_value=False)
                focus = self.server.gui.add_dropdown("Camera", options=("Full body", "Hands", "Left hand", "Right hand"))

            @body.on_update
            def _body_visibility(_):
                self.body_view.show_visual = body.value

            @left.on_update
            def _left_visibility(_):
                self.hand_views["left"].show_visual = left.value

            @right.on_update
            def _right_visibility(_):
                self.hand_views["right"].show_visual = right.value

            @axes.on_update
            def _axes(_):
                for frame in self.hand_roots.values():
                    frame.show_axes = axes.value

            @focus.on_update
            def _focus(event):
                if event.client is not None:
                    self.set_camera(event.client, focus.value)

            @self.server.on_client_connect
            def _connected(client):
                self.set_camera(client, "Full body")
        except BaseException:
            self.server.stop()
            raise

    def set_camera(self, client, focus: str) -> None:
        import numpy as np
        if focus == "Full body":
            target, offset = np.array((0.0, 0.0, 0.72)), np.array((1.5, -1.7, 0.7))
            comparison = self.layers.human.value
            if comparison:
                target[1] = self.layers.spacing.value / 2
                offset = np.array((3.2, -3.8, 1.8))
            if client.camera.aspect < 0.8:
                # Leave the lower half available for Viser's mobile controls.
                target, offset = np.array((0.0, 0.0, 0.0)), np.array((3.0, -3.4, 1.4))
                if comparison:
                    target, offset = np.array((0.0, 0.0, -0.65)), np.array((6.5, -7.4, 3.0))
            if comparison:
                offset *= max(1.0, self.layers.spacing.value/1.3)
            if self.layers.mode.value == "world":
                target[:2] = self.root.position[:2]
        else:
            sides = ("left", "right") if focus == "Hands" else (focus.split()[0].lower(),)
            local = np.mean([self.hand_roots[s].position for s in sides], axis=0)
            target = np.array(self.root.position) + SO3(self.root.wxyz).as_matrix() @ local
            offset = np.array((0.65, -0.65, 0.35)) if len(sides) == 2 else np.array((0.28, -0.28, 0.20))
        with client.atomic():
            client.camera.fov = 0.7853981633974483
            client.camera.up_direction = (0, 0, 1)
            client.camera.position = target + offset
            client.camera.look_at = target

    def render(self, snapshot: TargetSnapshot) -> None:
        with self._lock:
            self._latest = snapshot
            self._render(snapshot)

    def _refresh(self, _):
        with self._lock:
            if self._latest is not None:
                self._render(self._latest)

    def _render(self, snapshot: TargetSnapshot) -> None:
        body, hands = self.model.configurations(snapshot)
        with self.server.atomic():
            self.root.position = self.layers.robot_position(snapshot.body)
            self.root.wxyz = snapshot.body.root_wxyz
            self.body_view.update_cfg(body)
            for side, values in hands.items():
                matrix = self.model.hand_transform(side)
                self.hand_roots[side].position = matrix[:3, 3]
                self.hand_roots[side].wxyz = SO3.from_matrix(matrix[:3, :3]).wxyz
                self.hand_views[side].update_cfg(values)
            self.sequence.value = snapshot.sequence
            self.status.value = snapshot.status[0] if snapshot.status else "Preview"
            content = "\n\n".join(snapshot.status[1:])
            if self.runtime_status.content != content:
                self.runtime_status.content = content
            self.layers.render(snapshot)

    def close(self) -> None:
        self.server.stop()

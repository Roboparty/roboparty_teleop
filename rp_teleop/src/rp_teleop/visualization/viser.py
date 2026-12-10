"""Read-only final-target scene and comparison controls."""

import math
from html import escape
import threading
import time

import numpy as np
import viser
from viser.extras import ViserUrdf
from viser.transforms import SO3

from ..config import PreviewConfig
from ..contracts.targets import TargetSnapshot
from .layers import DiagnosticLayers
from .model import RobotModel


class ViserBackend:
    CAMERAS = {"全身": "Full body", "正面": "Front", "侧面": "Side", "俯视": "Top",
               "双手": "Hands", "左手": "Left hand", "右手": "Right hand"}

    def __init__(self, config: PreviewConfig):
        self._lock = threading.RLock()
        self._latest = None
        self._layout = None
        self._seen_human = False
        self._status_at = 0.0
        self.model = RobotModel(config)
        self.server = viser.ViserServer(host=config.host, port=config.port, label="RP1 Teleop")
        try:
            self.server.gui.configure_theme(show_logo=False, show_share_button=False,
                                            brand_color=(32, 140, 116), control_width="medium")
            self.server.gui.main_panel.dock_right()
            self.server.gui.main_panel.minimize()
            self.server.scene.set_up_direction("+z")
            self.server.scene.world_axes.visible = False
            self.server.scene.add_grid("/ground", plane="xy", width=12, height=12,
                                       cell_size=0.25, section_size=1.0)
            self.origin = self.server.scene.add_frame("/origin", axes_length=0.35, axes_radius=0.004)
            self.origin_label = self.server.scene.add_label("/origin/label", "展示原点",
                                                            position=(0, 0, -0.06))
            self.root = self.server.scene.add_frame("/robot", show_axes=False,
                                                    axes_length=0.22, axes_radius=0.003)
            self.target_label = self.server.scene.add_label("/robot/label", "机器人目标",
                                                             position=(0, 0, 1.05))
            self.root_projection = self.server.scene.add_line_segments(
                "/root_projection", points=np.zeros((1, 2, 3)), colors=(32, 170, 130),
                thickness=2, thickness_units="screen")
            self.body_view = ViserUrdf(self.server, self.model.body, root_node_name="/robot/body",
                                      mesh_color_override=(0.58, 0.62, 0.65, config.robot_opacity))
            self.hand_roots = {
                side: self.server.scene.add_frame(f"/robot/{side}_hand", show_axes=False,
                                                  axes_length=0.09, axes_radius=0.002)
                for side in self.model.hands
            }
            self.hand_views = {
                side: ViserUrdf(self.server, model, root_node_name=f"/robot/{side}_hand",
                    mesh_color_override=(*((0.25, 0.68, 0.65) if side == "left" else (0.85, 0.57, 0.32)),
                                         config.robot_opacity))
                for side, model in self.model.hands.items()
            }
            self.runtime_status = self.server.gui.add_markdown("", order=0)
            with self.server.gui.add_folder("实时链路", order=3, expand_by_default=True):
                self.link_status = self.server.gui.add_markdown("")
            self.layers = DiagnosticLayers(self.server, config, self._refresh)
            with self.server.gui.add_folder("模型与视角", order=2, expand_by_default=True):
                self.opacity = self.server.gui.add_slider("不透明度", min=0.1, max=1, step=0.05,
                                                          initial_value=config.robot_opacity)
                self.focus = self.server.gui.add_dropdown("视角", options=tuple(self.CAMERAS))
                fit = self.server.gui.add_button("重新取景", icon=viser.Icon.MAXIMIZE,
                                                hint="完整显示当前可见模型")
            with self.layers.folder:
                self.body_visible = self.server.gui.add_checkbox("机器人身体", initial_value=True)
                self.left_visible = self.server.gui.add_checkbox("机器人左手", initial_value=True)
                self.right_visible = self.server.gui.add_checkbox("机器人右手", initial_value=True)
            with self.server.gui.add_folder("高度诊断", order=5, expand_by_default=False):
                self.heights = self.server.gui.add_markdown("")
            with self.server.gui.add_folder("坐标", order=6, expand_by_default=False):
                self.world_pose = self.server.gui.add_markdown("")
                self.origin_visible = self.server.gui.add_checkbox("原点坐标轴", initial_value=True)
                self.root_axes = self.server.gui.add_checkbox("机器人根部坐标轴", initial_value=False)
                self.wrist_axes = self.server.gui.add_checkbox("手腕坐标轴", initial_value=False)
                self.projection = self.server.gui.add_checkbox("机器人地面投影", initial_value=False)

            for handle in (self.opacity, self.body_visible, self.left_visible, self.right_visible,
                           self.origin_visible, self.root_axes, self.wrist_axes, self.projection):
                handle.on_update(self._refresh)

            @self.focus.on_update
            @fit.on_click
            def _focus(event):
                if event.client is not None:
                    self.set_camera(event.client, self.focus.value)

            @self.server.on_client_connect
            def _connected(client):
                self.set_camera(client, self.focus.value)
        except BaseException:
            self.server.stop()
            raise

    @staticmethod
    def _bounds_corners(bounds):
        low, high = bounds
        return np.array([(x, y, z) for x in (low[0], high[0])
                         for y in (low[1], high[1]) for z in (low[2], high[2])])

    def _camera_points(self, focus):
        focus = self.CAMERAS.get(focus, focus)
        rotation = SO3(self.root.wxyz).as_matrix()
        root = np.asarray(self.root.position)
        points = []
        if focus not in ("Hands", "Left hand", "Right hand"):
            if self.body_visible.value:
                points.append(self._bounds_corners(self.model.body.scene.bounds) @ rotation.T + root)
            points.extend(self.layers.visible_points())
        else:
            side = {"Left hand": "left", "Right hand": "right"}.get(focus)
            points.extend(self.layers.visible_hand_points(side))
        for side, visible in (("left", self.left_visible.value), ("right", self.right_visible.value)):
            if visible and focus != ("Right hand" if side == "left" else "Left hand"):
                local = self._bounds_corners(self.model.hands[side].scene.bounds)
                mount = self.model.hand_transform(side)
                points.append((local @ mount[:3, :3].T + mount[:3, 3]) @ rotation.T + root)
        return np.concatenate(points) if points else np.array([root + (0, 0, z) for z in (-0.4, 0.4)])

    def set_camera(self, client, focus: str) -> None:
        focus = self.CAMERAS.get(focus, focus)
        with self._lock:
            points = self._camera_points(focus)
            target = (points.min(axis=0) + points.max(axis=0)) / 2
            direction = np.array({"Front": (1, 0, 0), "Side": (0, -1, 0),
                                  "Top": (0, 0, 1)}.get(focus, (1.4, -2, 0.9)), dtype=float)
            direction /= np.linalg.norm(direction)
            up = np.array((1, 0, 0) if focus == "Top" else (0, 0, 1))
            right = np.cross(up, direction)
            right /= np.linalg.norm(right)
            screen_up = np.cross(direction, right)
            relative = points - target
            tangent = math.tan(math.pi / 8)
            aspect = max(0.2, client.camera.aspect)
            # Viser's mobile bottom sheet can occupy the lower 60% of the canvas.
            available_height = 0.38 if aspect < 0.8 else 1.0
            depth = relative @ direction
            vertical = relative @ screen_up / tangent
            bottom = 1 - 2 * available_height
            distance = max(0.25, np.max(np.abs(relative @ right) / (tangent * aspect) + depth),
                           np.max((vertical + depth) / available_height),
                           np.max((-vertical - bottom * depth) / available_height)) * 1.3
            target = target - screen_up * distance * tangent * (1 - available_height)
            with client.atomic():
                client.camera.fov = math.pi / 4
                client.camera.up_direction = up
                client.camera.position = target + direction * distance
                client.camera.look_at = target

    def render(self, snapshot: TargetSnapshot) -> None:
        with self._lock:
            self._latest = snapshot
            self._render(snapshot)

    def _refresh(self, _):
        with self._lock:
            if self._latest is not None:
                self._render(self._latest)

    @staticmethod
    def _markdown(handle, content):
        if handle.content != content:
            handle.content = content

    def _status(self, snapshot):
        first = snapshot.status[0] if snapshot.status else "Preview"
        mode, _, permission = first.partition("; ")
        channels = {}
        for line in snapshot.status[1:]:
            channel, _, detail = line.partition(": ")
            if channel in ("body", "left", "right") and channel not in channels:
                channels[channel] = detail.split(";", 1)[0]
        rows = [(label, {"live": "有数据", "waiting/stale": "等待 / 数据过期"}.get(
            channels.get(name), "不可用")) for name, label in (("body", "身体"), ("left", "左手"), ("right", "右手"))]
        self._markdown(self.runtime_status, self._status_banners(snapshot, mode, permission) +
                       '<div style="font-size:12px;margin-top:8px;line-height:1.8">' +
                       " · ".join(f"{name}：{value}" for name, value in rows) + '</div>')
        link_rows = []
        now_ns = time.monotonic_ns()
        stale = now_ns - snapshot.created_monotonic_ns > 1_000_000_000
        def value(number):
            return "--" if number is None else f"{number:.1f}"
        for link in snapshot.links:
            label = {"body": "身体", "left": "左手", "right": "右手"}[link.channel]
            age = None if link.received_ns is None else max(0, now_ns-link.received_ns) / 1e6
            link_rows.append(f"| {label} | {value(None if stale else link.input_hz)} | {value(age)} | {value(None if stale else link.output_hz)} |")
        content = "| 通道 | 输入 Hz | 距今 ms | 发布 Hz |\n| :-- | --: | --: | --: |\n" + "\n".join(link_rows)
        if snapshot.links:
            content += "\n\n| 通道 | 本机延迟 | 输出状态 |\n| :-- | --: | :-- |\n"
            for link in snapshot.links:
                label = {"body": "身体", "left": "左手", "right": "右手"}[link.channel]
                latency = "--" if stale or link.latency_ms is None else f"{link.latency_ms:.1f} ms"
                content += f"| {label} | {latency} | {'快照过期' if stale else link.state} |\n"
        self._markdown(self.link_status, content if snapshot.links else "模型预览 · 无实时链路")
        x, y, z = snapshot.body.root_position
        rotation = SO3(np.asarray(snapshot.body.root_wxyz)).as_matrix()
        yaw = math.degrees(math.atan2(rotation[1, 0], rotation[0, 0]))
        self._markdown(self.world_pose, "| 目标世界坐标 | 数值 |\n| :-- | --: |\n"
                       f"| X | {x:.3f} m |\n| Y | {y:.3f} m |\n| Z | {z:.3f} m |\n| Yaw | {yaw:.1f} deg |")
        human = snapshot.preview.human
        pelvis = lowest = "无数据"
        if human is not None and human.positions:
            anchor = self.layers._anchor_name(human, "Pelvis")
            pelvis = f"{human.positions[human.names.index(anchor)][2]:.3f} m"
            lowest = f"{min(point[2] for point in human.positions):.3f} m"
        self._markdown(self.heights, "| 运行时高度 | Z |\n| :-- | --: |\n"
                       f"| 人体骨盆 | {pelvis} |\n| 人体最低骨骼点 | {lowest} |\n"
                       f"| 机器人目标根部 | {z:.3f} m |")

    @staticmethod
    def _status_banners(snapshot, mode, permission):
        colors = {"gray": ("#475569", "#f1f5f9"), "green": ("#166534", "#dcfce7"),
                  "blue": ("#1e40af", "#dbeafe"), "orange": ("#9a3412", "#ffedd5"),
                  "red": ("#991b1b", "#fee2e2")}

        def banner(label, title, detail, tone):
            ink, background = colors[tone]
            return (f'<div style="border-left:5px solid {ink};background:{background};'
                    f'color:{ink};padding:10px 12px;margin-bottom:8px;overflow-wrap:anywhere">'
                    f'<div style="font-size:12px">{escape(label)}</div>'
                    f'<div style="font-size:22px;font-weight:700;line-height:1.4">{escape(title)}</div>'
                    f'<div style="font-size:12px;line-height:1.6">{escape(detail)}</div></div>')

        stale = time.monotonic_ns() - snapshot.created_monotonic_ns > 1_000_000_000
        labels = {"body": "身体", "left": "左手", "right": "右手"}
        disabled = any("ROS target publishing disabled" in line for line in snapshot.status)
        disabled |= any(link.state == "ROS 未启用" for link in snapshot.links)
        detail = "发布许可：" + {"E on": "开", "E off": "关"}.get(permission, "不可用")
        if mode == "Preview":
            title, tone = "模型预览", "gray"
        elif stale:
            title, tone = "发布状态未知", "orange"
            detail = "状态更新已过期"
        elif disabled:
            title, tone = "ROS 未启用", "gray"
        elif permission == "E off":
            title, tone = "发布已关闭", "gray"
        elif permission == "E on":
            blocked = [f"{labels[link.channel]}：{link.state}" for link in snapshot.links
                       if link.state not in ("站姿输出", "跟随输出", "过渡中")]
            if not snapshot.links:
                title, tone = "等待发布状态", "orange"
            elif blocked:
                title, tone = "输出受阻", "orange"
                detail += "；" + "；".join(blocked)
            else:
                title, tone = "正在发布", "green"
                detail += "；本机 ROS 输出"
        else:
            title, tone = "发布状态未知", "orange"
        content = banner("ROS 发布", title, detail, tone)
        content += banner("控制模式", {"stand": "X · 回站待命", "follow": "A · 跟随"}.get(mode, "模型预览"),
                          "状态更新已过期" if stale and mode != "Preview" else "",
                          "orange" if stale and mode != "Preview" else "blue" if mode == "follow" else "gray")
        raw = next((line.removeprefix("recording: ") for line in snapshot.status
                    if line.startswith("recording: ")), "disabled")
        state, *fields = raw.split("; ")
        values = dict(field.split("=", 1) for field in fields if "=" in field)
        if state.startswith("disabled"):
            state = "disabled"
        elif stale:
            state = "unknown"
        if state not in ("unknown", "disabled") and values.get("pending") in ("stop", "stop-after-start"):
            state = "stopping"
        title, tone = {
            "disabled": ("录制功能未启用", "gray"), "idle": ("未录制", "gray"),
            "starting": ("正在启动录制", "orange"), "recording": ("录制中", "red"),
            "stopping": ("正在停止录制", "orange"), "saving": ("正在保存", "orange"),
            "saved": ("已保存", "green"), "incomplete": ("保存不完整", "red"),
            "error": ("录制异常", "red"), "unknown": ("录制状态未知", "orange"),
        }.get(state, ("录制状态未知", "orange"))
        detail = ""
        if state == "unknown":
            detail = "服务未连接或状态已过期，机器人可能仍在录制"
        elif state not in ("disabled", "idle"):
            try:
                seconds = max(0, int(float(values.get("elapsed", "0s").removesuffix("s"))))
                duration = f"{seconds // 60:02d}:{seconds % 60:02d}"
                if state == "recording":
                    title += " · " + duration
                else:
                    detail = "本段时长 " + duration
            except (ValueError, OverflowError):
                pass
        for prefix, label in (("recording error: ", "异常"), ("recording missing topics: ", "缺失话题"),
                              ("recording path: ", "保存路径")):
            for line in snapshot.status:
                if line.startswith(prefix):
                    detail += ("；" if detail else "") + label + "：" + line.removeprefix(prefix)
        return content + banner("机器人录制", title, detail, tone)

    def refresh_status(self, snapshot):
        with self._lock:
            now = time.monotonic()
            if now - self._status_at >= 0.2:
                self._status(snapshot)
                self._status_at = now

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
                self.hand_roots[side].show_axes = self.wrist_axes.value
                self.hand_views[side].update_cfg(values)
            for view, visible in ((self.body_view, self.body_visible.value),
                                  (self.hand_views["left"], self.left_visible.value),
                                  (self.hand_views["right"], self.right_visible.value)):
                view.show_visual = visible
                # ViserUrdf exposes visibility, but mesh opacity is on its mesh handles.
                for mesh in view._meshes:
                    mesh.opacity = self.opacity.value
            self.root.show_axes = self.root_axes.value
            self.origin.visible = self.origin_visible.value
            self.origin_label.text = "展示原点" if self.layers.display_mode == "centered" else "世界原点"
            position = self.root.position
            self.root_projection.points = np.array([[position, (*position[:2], 0)]], dtype=np.float32)
            self.root_projection.visible = self.projection.value
            self.target_label.visible = self.body_visible.value
            self.refresh_status(snapshot)
            self.layers.render(snapshot)
        layout = (self.layers.display_mode, self.layers.spacing.value, self.layers.alignment.value)
        first_human = snapshot.preview.human is not None and not self._seen_human
        if layout != self._layout or first_human:
            for client in self.server.get_clients().values():
                self.set_camera(client, self.focus.value)
        self._layout = layout
        self._seen_human |= snapshot.preview.human is not None

    def close(self) -> None:
        self.server.stop()

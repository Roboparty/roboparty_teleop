"""Optional ROS 2 Trigger services for the deploy reference policy."""

from __future__ import annotations

from typing import Any

from .policy import DeployReferencePolicy


class DeployTeleopServices:
    """Attach ``/start_teleop`` and ``/stop_teleop`` to an existing ROS 2 node."""

    def __init__(
        self,
        policy: DeployReferencePolicy,
        *,
        start_service: str = "start_teleop",
        stop_service: str = "stop_teleop",
    ) -> None:
        self.policy = policy
        self.start_service = str(start_service)
        self.stop_service = str(stop_service)
        self._rclpy: Any = None
        self._node: Any = None
        self._start = None
        self._stop = None

    def attach(self, node: Any) -> None:
        if node is None:
            raise ValueError("deploy services require an open ROS 2 node")
        if self._node is node and self._start is not None:
            return
        self.close()
        try:
            import rclpy
            from std_srvs.srv import Trigger
        except ImportError as exc:
            raise RuntimeError(
                "deploy.services requires rclpy and std_srvs (ROS 2)"
            ) from exc
        self._rclpy = rclpy
        self._node = node
        self._start = node.create_service(Trigger, self.start_service, self._on_start)
        self._stop = node.create_service(Trigger, self.stop_service, self._on_stop)

    def spin_once(self) -> None:
        if self._rclpy is None or self._node is None:
            return
        self._rclpy.spin_once(self._node, timeout_sec=0.0)

    def close(self) -> None:
        destroy = getattr(self._node, "destroy_service", None)
        if destroy is not None:
            for service in (self._start, self._stop):
                if service is not None:
                    destroy(service)
        self._start = None
        self._stop = None
        self._node = None
        self._rclpy = None

    def _on_start(self, request: Any, response: Any) -> Any:
        del request
        error = self.policy.request_start(wait=False)
        if error is None:
            response.success = True
            response.message = "Teleop reference transition started"
            return response
        response.success = False
        response.message = error
        return response

    def _on_stop(self, request: Any, response: Any) -> Any:
        del request
        self.policy.request_stop()
        response.success = True
        response.message = "Transitioning to the default reference"
        return response

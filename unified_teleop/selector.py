"""YAML-driven component selection and processor capability checks."""

from dataclasses import replace

from .acquisition import AcquisitionPlan
from .contract import TeleopFrame


class FrameSelector:
    def __init__(
        self,
        components: set[str] | frozenset[str],
        acquisition_plan: AcquisitionPlan | None = None,
    ) -> None:
        valid = {"head", "controllers", "hands", "body", "motion_trackers"}
        unknown = set(components) - valid
        if unknown:
            raise ValueError(f"unknown teleop components: {sorted(unknown)}")
        self.components = frozenset(components)
        self.acquisition_plan = acquisition_plan or AcquisitionPlan.legacy(
            self.components
        )
        if self.acquisition_plan.components != self.components:
            raise ValueError(
                "FrameSelector components must match the acquisition plan"
            )

    def select(self, frame: TeleopFrame) -> TeleopFrame:
        return replace(
            frame,
            headset=frame.headset if "head" in self.components else None,
            controllers=(
                frame.controllers if "controllers" in self.components else {}
            ),
            hands=frame.hands if "hands" in self.components else {},
            body=frame.body if "body" in self.components else None,
            motion_trackers=(
                frame.motion_trackers
                if "motion_trackers" in self.components
                else {}
            ),
        )


def validate_processors(frame: TeleopFrame, processors: list[object]) -> None:
    for processor in processors:
        missing = set(getattr(processor, "required_components", ())) - set(
            frame.available_components
        )
        if missing:
            raise ValueError(f"{processor.name} missing components: {sorted(missing)}")

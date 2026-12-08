"""Immutable, YAML-driven XRobot field acquisition plans."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from .contract import TeleopValidationError


COMPONENT_FIELDS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "body": ("pose", "velocity", "acceleration"),
        "controllers": (
            "pose",
            "trigger",
            "grip",
            "axis",
            "axis_click",
            "primary",
            "secondary",
        ),
        "hands": ("pose", "active"),
        "head": ("pose",),
        "motion_trackers": ("pose", "velocity", "acceleration"),
    }
)

_SAFE_DEFAULTS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "body": frozenset({"pose"}),
        "controllers": frozenset({"pose"}),
        "hands": frozenset({"pose", "active"}),
        "head": frozenset({"pose"}),
        "motion_trackers": frozenset({"pose"}),
    }
)


def _field_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "false"}:
            return normalized == "true"
    raise TeleopValidationError(f"{name} must be true or false")


@dataclass(frozen=True, slots=True)
class AcquisitionPlan:
    """The exact SDK payload fields selected before source getter calls."""

    components: frozenset[str]
    _fields: Mapping[str, Mapping[str, bool]]

    def __post_init__(self) -> None:
        components = frozenset(str(component) for component in self.components)
        unknown_components = components - set(COMPONENT_FIELDS)
        if unknown_components:
            raise TeleopValidationError(
                f"components contains unsupported input(s): {sorted(unknown_components)}"
            )

        if not isinstance(self._fields, Mapping):
            raise TeleopValidationError("acquisition plan fields must be a mapping")

        complete: dict[str, Mapping[str, bool]] = {}
        unknown_field_components = set(self._fields) - set(COMPONENT_FIELDS)
        if unknown_field_components:
            raise TeleopValidationError(
                "input contains unsupported component field block(s): "
                f"{sorted(unknown_field_components)}"
            )
        for component, field_names in COMPONENT_FIELDS.items():
            values = self._fields.get(component)
            if not isinstance(values, Mapping):
                raise TeleopValidationError(
                    f"acquisition plan {component} fields must be a mapping"
                )
            unknown = set(values) - set(field_names)
            if unknown:
                raise TeleopValidationError(
                    f"unsupported input.{component} options: {sorted(unknown)}"
                )
            missing = set(field_names) - set(values)
            if missing:
                raise TeleopValidationError(
                    f"acquisition plan {component} is missing fields: {sorted(missing)}"
                )
            normalized = {
                field: _field_bool(values[field], f"input.{component}.{field}")
                for field in field_names
            }
            complete[component] = MappingProxyType(normalized)

        object.__setattr__(self, "components", components)
        object.__setattr__(self, "_fields", MappingProxyType(complete))

    @classmethod
    def legacy(cls, components: Iterable[str]) -> "AcquisitionPlan":
        """Enable every historical getter for each selected component."""

        return cls.from_input(components)

    @classmethod
    def from_input(
        cls,
        components: Iterable[str],
        fields: Mapping[str, Any] | None = None,
    ) -> "AcquisitionPlan":
        """Build a plan from selected components and explicitly present YAML blocks.

        A missing block preserves the legacy all-fields-enabled behavior. An
        explicitly present empty or null block uses the component's safe defaults.
        """

        selected = frozenset(str(component) for component in components)
        unknown_components = selected - set(COMPONENT_FIELDS)
        if unknown_components:
            raise TeleopValidationError(
                f"components contains unsupported input(s): {sorted(unknown_components)}"
            )
        if fields is None:
            raw_fields: Mapping[str, Any] = {}
        elif isinstance(fields, Mapping):
            raw_fields = fields
        else:
            raise TeleopValidationError("input_fields must be a mapping")
        unknown_blocks = set(raw_fields) - set(COMPONENT_FIELDS)
        if unknown_blocks:
            raise TeleopValidationError(
                f"unsupported input component field blocks: {sorted(unknown_blocks)}"
            )

        resolved: dict[str, dict[str, bool]] = {}
        for component, field_names in COMPONENT_FIELDS.items():
            is_selected = component in selected
            explicitly_present = component in raw_fields
            raw = raw_fields.get(component)
            if explicitly_present and raw is None:
                raw = {}
            if explicitly_present and not isinstance(raw, Mapping):
                raise TeleopValidationError(f"input.{component} must be a mapping")
            raw = raw if isinstance(raw, Mapping) else {}
            unknown = set(raw) - set(field_names)
            if unknown:
                raise TeleopValidationError(
                    f"unsupported input.{component} options: {sorted(unknown)}"
                )

            if not is_selected:
                defaults = {field: False for field in field_names}
            elif not explicitly_present:
                defaults = {field: True for field in field_names}
            else:
                safe = _SAFE_DEFAULTS[component]
                defaults = {field: field in safe for field in field_names}
            values = {
                field: _field_bool(
                    raw.get(field, defaults[field]),
                    f"input.{component}.{field}",
                )
                for field in field_names
            }

            if not is_selected:
                enabled = [field for field in field_names if values[field]]
                if enabled:
                    raise TeleopValidationError(
                        f"input.{component} fields require {component} in "
                        f"input.components: {', '.join(enabled)}"
                    )
            elif component in {"body", "motion_trackers"} and not values["pose"]:
                derivative = next(
                    (
                        field
                        for field in ("velocity", "acceleration")
                        if values[field]
                    ),
                    None,
                )
                if derivative is not None:
                    raise TeleopValidationError(
                        f"input.{component}.{derivative} requires "
                        f"input.{component}.pose: true"
                    )
                raise TeleopValidationError(
                    f"the {component} component requires "
                    f"input.{component}.pose: true"
                )
            elif not any(values.values()):
                raise TeleopValidationError(
                    f"the {component} component requires at least one "
                    f"input.{component} field set to true"
                )
            resolved[component] = values

        cls._validate_field_dependencies(resolved)
        return cls(selected, resolved)

    @staticmethod
    def _validate_field_dependencies(
        fields: Mapping[str, Mapping[str, bool]],
    ) -> None:
        body = fields["body"]
        for derivative in ("velocity", "acceleration"):
            if body[derivative] and not body["pose"]:
                raise TeleopValidationError(
                    f"input.body.{derivative} requires input.body.pose: true"
                )
        trackers = fields["motion_trackers"]
        for derivative in ("velocity", "acceleration"):
            if trackers[derivative] and not trackers["pose"]:
                raise TeleopValidationError(
                    f"input.motion_trackers.{derivative} requires "
                    "input.motion_trackers.pose: true"
                )
        hands = fields["hands"]
        if hands["pose"] and not hands["active"]:
            raise TeleopValidationError(
                "input.hands.pose requires input.hands.active: true"
            )

    def enabled(self, component: str, field: str) -> bool:
        if component not in COMPONENT_FIELDS:
            raise KeyError(f"unknown acquisition component: {component}")
        if field not in COMPONENT_FIELDS[component]:
            raise KeyError(f"unknown acquisition field: {component}.{field}")
        return self._fields[component][field]

    @property
    def fields(self) -> Mapping[str, Mapping[str, bool]]:
        """Return the complete, immutable component/field selection."""

        return self._fields

    def as_dict(self) -> dict[str, dict[str, bool]]:
        return {
            component: {
                field: self._fields[component][field]
                for field in COMPONENT_FIELDS[component]
            }
            for component in COMPONENT_FIELDS
        }

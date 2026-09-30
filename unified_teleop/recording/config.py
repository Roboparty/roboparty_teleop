"""Configuration for the remote ROS recording client."""
from collections.abc import Mapping
import math


def validate_recording(raw):
    if raw is not None and not isinstance(raw, Mapping):
        raise ValueError('recording must be a mapping')
    values = dict(raw or {})
    defaults = dict(enabled=False, task='', start_service='/recording/start',
                    stop_service='/recording/stop', status_topic='/recording/status',
                    status_timeout_s=3.0, request_timeout_s=45.0)
    unknown = set(values) - set(defaults)
    if unknown:
        raise ValueError(f'Unsupported recording options: {sorted(unknown)}')
    defaults.update(values)
    if not isinstance(defaults['enabled'], bool):
        raise ValueError('recording.enabled must be true or false')
    for key in ('task', 'start_service', 'stop_service', 'status_topic'):
        if not isinstance(defaults[key], str):
            raise ValueError(f'recording.{key} must be a string')
        if key != 'task' and not defaults[key].startswith('/'):
            raise ValueError(f'recording.{key} must be an absolute ROS name')
    for key in ('status_timeout_s', 'request_timeout_s'):
        value = float(defaults[key])
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f'recording.{key} must be finite and positive')
        defaults[key] = value
    return defaults

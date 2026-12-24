"""Wire contract of the local control/status API (version 1).

Transport is ZeroMQ on the local host:

* **Commands** use REQ/REP on ``command_endpoint``. Each request is one JSON
  object ``{"v": 1, "id": "<client id>", "cmd": "<name>", "args": {...}}`` and
  gets exactly one JSON reply ``{"v": 1, "id": ..., "ok": bool, "code": str,
  "message": str, "result": {...}}``. ``id`` is echoed so a client can match
  replies after a timeout/reconnect.
* **Status and events** use PUB on ``status_endpoint`` as two-frame messages
  ``[topic, json]``. ``status`` carries a full snapshot (periodic and on every
  change); ``event`` carries discrete events such as PICO button edges.

Every published payload has ``schema`` and a per-process monotonically
increasing ``seq`` so subscribers can detect gaps and restarts (``boot_id``).
"""

from __future__ import annotations

PROTOCOL_VERSION = 1
STATUS_SCHEMA = "roboparty_teleop.status/1"
EVENT_SCHEMA = "roboparty_teleop.event/1"

TOPIC_STATUS = b"status"
TOPIC_EVENT = b"event"

DEFAULT_COMMAND_ENDPOINT = "tcp://127.0.0.1:5590"
DEFAULT_STATUS_ENDPOINT = "tcp://127.0.0.1:5591"

# Reply codes. ``ok`` is the only success code.
OK = "ok"
BAD_REQUEST = "bad_request"
UNKNOWN_COMMAND = "unknown_command"
PUBLISH_DISABLED = "publish_disabled"
NOT_IN_STAND = "not_in_stand"
STOP_HELD = "stop_held"
PN_BUSY = "pn_busy"
NO_FRESH_FRAME = "no_fresh_frame"
LEASE_REQUIRED = "lease_required"
UNSUPPORTED = "unsupported"
INTERNAL_ERROR = "internal_error"

COMMANDS = (
    "ping",
    "status",
    "follow",
    "restore",
    "publish",
    "input_lock",
    "pn",
    "lease",
)

# Optional control lease (``control.lease_timeout_ms`` > 0). The holder renews
# it periodically; while it is enabled, ``publish enabled=true`` and ``follow``
# must carry the current ``token``. Losing the lease (timeout, release or a
# different token acquiring) withdraws publish permission E the same way as
# ``publish enabled=false``: blend back to the stand, then close the gate.
LEASE_ACTIONS = ("acquire", "renew", "release")
LEASE_TOKEN_MAX_LEN = 128

# PN-Link actions exposed by the ``pn`` command, mapped to the vendor CLI keys
# understood by :meth:`PNLinkPollingSource.send_command`. Every action can make
# the retargeted reference jump, so all of them require the stand.
PN_ACTIONS = {
    "start_capture": "n",
    "stop_capture": "f",
    "calibrate": "c",
    "clear_drift": "0",
    "reset_posture": "o",
    "reset_hands": "r",
    "zero_position": "z",
}

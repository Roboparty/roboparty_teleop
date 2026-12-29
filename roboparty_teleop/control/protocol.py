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

When launched with RP_TELEOP_LAUNCH_ID, commands other than ping, status
and restore must include the top-level boot_id from the verified status.
Every published payload has ``monotonic_s``, ``schema`` and a per-process monotonically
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
NO_FRESH_FRAME = "no_fresh_frame"
PN_BUSY = "pn_busy"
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
    "lease",
)

# Optional control lease (``control.lease_timeout_ms`` > 0). The holder renews
# it periodically; granting E, unlocking input and requesting follow
# must carry the current ``token``. Losing the lease (timeout or release) withdraws E like
# ``publish enabled=false``: blend back to the stand, then close the gate.
LEASE_ACTIONS = ("acquire", "renew", "release")
LEASE_TOKEN_MAX_LEN = 128

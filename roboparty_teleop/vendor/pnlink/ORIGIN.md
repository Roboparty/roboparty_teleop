# PN-Link SDK provenance

`mocap_api.py` and the Linux shared libraries are copied from the PN official
Python SDK sample used by `roboparty_pnlink` (`mocapapi_python`, baseline
`e2ac018`). The wrapper is loaded only by `load_pn_sdk` in
`roboparty_teleop/sources/pnlink.py`. The x86_64 and arm64 libraries retain
their upstream bytes and are not covered by this project's license.
Redistribution and use remain subject to the PN vendor's terms.

# PN-Link SDK provenance

`mocap_api.py` and the Linux shared libraries are copied from the PN official
Python SDK sample used by `roboparty_pnlink` (`mocapapi_python`, baseline
`e2ac018`). The wrapper is loaded only by `PNLinkProvider` inside the PN source
owner process. The x86_64 and arm64 libraries retain their upstream bytes and
are not covered by the `rp_teleop` project license. Redistribution and use
remain subject to the PN vendor's terms.

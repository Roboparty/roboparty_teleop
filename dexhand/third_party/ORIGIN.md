# Migration provenance

Migrated from RoboParty `roboparty_dexhand_teleop` at commit
`e7bcb45e0698246f21af3524bc52f1eb70ef8d09` (version 0.1.1).

The original package's GPL-3.0 license is preserved in `../LICENSE`.
The DexPilot core and its upstream MIT / Apache-2.0 notices are preserved here.
See `README.md` for the RP_Hand model and mimic-joint provenance.

Local changes: package layout and standalone launch/configuration, packaged
resources, a corrected default right-hand command topic, and accounting for
solve duration in skeleton input freshness.
The vendored optimizer and RP_Hand models are retained unchanged.

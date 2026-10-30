# RPHand Coupling Data

`rphand_coupling.json` is production runtime data, shared by the solver and preview.
It must be versioned with `configs/hands/rphand.yaml`; it is not an experiment output
that can be omitted from a checkout.

Source: the manufacturer's `DH116S被动与主动关系.7z` attachment and its five XLSX
active/passive displacement tables. Original workbook names and SHA-256 hashes are
recorded per table. Manufacturer filenames are retained for provenance; runtime
model/config naming is `rphand`.

Each `samples_degrees` row is `[active displacement, passive displacement]` in
degrees. All numeric pairs are retained, not replaced by a polynomial fit.
Because the first frame has blank displacement cells, `(0, 0)` was added as a
zero anchor. This assumption is recorded in the JSON, not a measured zero offset.
Linear interpolation between adjacent rows represents the nonlinear relationship.
Values outside the data domain hold the endpoint; production active ranges are
validated to remain inside that domain.

| Driver | Follower |
|---|---|
| finger12 | finger13 |
| finger21 | finger22 |
| finger31 | finger32 |
| finger41 | finger42 |
| finger51 | finger52 |

Thumb side swing (`finger11`) is independent. The tables are mechanical coupling
data, not a direct motor-count calibration or encoder feedback. Active angles
still map linearly to the six hardware command counts.

The loader converts degrees to radians and precomputes segment slopes once at
startup. FK uses table values; analytic Jacobians use the same segment slopes.
No source workbook, absolute workstation path, or experiment module is needed at
runtime. Validation results and limitations are recorded in
[`docs/archive/RPHAND_VALIDATION.md`](../../../../docs/archive/RPHAND_VALIDATION.md).

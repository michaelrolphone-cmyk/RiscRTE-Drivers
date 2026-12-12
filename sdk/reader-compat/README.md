# Current Reader source interfaces

These three exact headers come from Reader commit
`9c8783d6f20659a514bfaeb3847a77c7213dc4f6` and are pinned in
`manifest/current-sdk.json`. They are required by the imported current Reader
EPD, TPS65185, frontlight and X4 battery sources.

The existing headers with the same names in `sdk/driver` independently evolved
in this repository. Their layouts or function signatures are incompatible:

| Header | Existing local interface | Imported Reader interface |
| --- | --- | --- |
| `RiscBatteryGaugeV1.h` | Sample flags include charging/profile state | Sample contains a charging byte |
| `RiscDisplayPowerV1.h` | Sleep preparation and resume callbacks | Exclusive acquire/release power grants |
| `RiscFrontlightV1.h` | Two-channel set/off callbacks | Single-level set/get callbacks |

Current Reader-derived builds explicitly use `-I sdk/reader-compat` before
`-I sdk/driver`. Existing local power, audio, BLE and board builds continue to
use `sdk/driver`. Never replace those local headers or mix providers across the
two contracts merely because a capability name or API number matches.

This directory preserves source compatibility within each cohort. It does not
authorize installing both incompatible implementations in one runtime graph.
Historical release replay uses its entire original SDK and producer checkout.

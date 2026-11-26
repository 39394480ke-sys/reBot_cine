# shared/robot

- `urdf/`, `mjcf/`, `meshes/`: the cine model (camera bracket on link6, tool0 at the Ø7 hole on the mounting plate),
  copied from `reBot_B601_DM_custom` commit 8e16882. Only the meshes these two files use are copied.
- Added by hand in `mjcf/` only (keep it when the model is copied again): `wrist_rest_pad` on link5, the
  silicone pad that is not in the CAD. At the zero pose the wrist hangs on it against the joint-3 motor, so with
  the motors off joint4 stays at 0 like the real arm (without it the sim wrist drops 0.165 rad).
- Added by hand in `mjcf/` only: 14 boxes of class `collision_box` (group 4, no physics) for the
  stage-6 planning collision check, placed to cover each link's CAD parts (the base plate is left out,
  it is below the table). Re-place them when the camera bracket or the model changes.
- `p7/`: the AIRBOT P7 model and its own factory config (`p7/defaults/`), see `p7/README.md`.
- `defaults/`: reBot's factory templates. `robot_config.json` limits, speeds, `parking_q` and `payload_calib_q` are
  placeholders until measured on the real arm (`calibrated: false`).
  `payload_calib_q` was picked in MuJoCo: no self-collision, at least 3 cm from the ground, tool0 above 0.5 m.
  The camera body is not in the model, so check these poses on the real arm with the camera mounted.

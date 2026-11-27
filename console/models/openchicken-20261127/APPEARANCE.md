# OpenChicken appearance

The MJCF variants and the source head-only URDF share this palette:

| Material | sRGB hex | Parts |
| --- | --- | --- |
| Warm white | #F1EFE8 | Upper shell, body covers, thigh covers, soles |
| Vermillion | #D9362B | Comb, feet, ankle covers |
| Terracotta | #D96A32 | Bottom head shell |
| Beak gold | #EFC477 | Upper and lower beak |
| Charcoal | #292D2E | Eye frame, neck, servos, leg structure |
| Silver | #A6ADB0 | Bearings and exposed metal fittings |

MJCF uses low specular/shininess for the plastic parts. URDF defines base RGBA; shading depends on the viewer.

`assets/visual/` contains display-only components separated from the original upper-head STL along existing disconnected component boundaries. The shell, upper beak, eye frame and internal components retain every original triangle. Original meshes remain the collision sources. The matching URDF visual meshes are under `source/urdf/meshes/visual/`; its comb is separated from the original combined upper-head visual. No lens geometry or wattles have been added.

The original URDF describes the head assembly only; its joints, inertias and collision geometry are unchanged. Body and foot colors apply to the complete MJCF models. The source URDF contains a pre-existing duplicate `xl330_neck_yaw_fixed` joint, which prevents direct loading; this appearance-only update preserves that joint structure.

The comb is visual-only in every MJCF collision variant. The URDF upper-head collision uses `meshes/collision/openchicken_upper_head.stl` (the runtime upper head without the comb); its original combined head STL is retained as source data. Comb appearance and all body mass/inertia values are preserved.

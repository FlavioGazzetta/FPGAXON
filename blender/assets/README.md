# Brain mesh

Put a brain mesh here as `brain.glb`, `brain.gltf`, `brain.obj`, `brain.stl` or `brain.ply` and `make blender` will use it instead of the procedural brain. It is scaled to 167 mm long and centred automatically.

Expected orientation: +Y anterior, +Z superior, -X left. If the mesh comes in rotated, pass `--brain-rot x,y,z` (degrees). The automatic implant-site search is tuned for the procedural brain, so with a real mesh you may need `--target x,y,z` (mm) to place the implant on the hand area of the left precentral gyrus.

Sources:
- FreeSurfer `fsaverage` pial surfaces: `mris_convert lh.pial lh.stl` (most accurate)
- BodyParts3D (CC BY-SA)
- Sketchfab models under CC-BY (check each model's licence)

Mesh files are not committed; check the licence before adding one to the repo.

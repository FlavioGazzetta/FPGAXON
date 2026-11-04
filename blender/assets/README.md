# Head and brain meshes

`head_mri.obj` is the head used by `make blender`: skull, jaw, brain and skin of one person, modelled on their MRI scan ("Brain and Skull" by drummyfish, [OpenGameArt](https://opengameart.org/content/brain-and-skull), CC0). The scene builder turns it to +Y anterior, centres it on the brain, subdivides it, gives the skin 5 mm of thickness, leaves out the eyes and cuts the craniotomy and the illustration cutaway.

`make blender ARGS=--procedural-head` (or `--procedural-head` on the command line) uses the lofted head instead, built to ANSUR II proportions, with the procedural brain.

A different brain can be dropped in as `brain.glb`, `brain.gltf`, `brain.obj`, `brain.stl` or `brain.ply`. It is scaled to 167 mm long and centred, and used with the lofted head. Expected orientation: +Y anterior, +Z superior, -X left (`--brain-rot x,y,z` in degrees to fix it). The implant-site search is tuned for the procedural brain, so with another mesh pass `--target x,y,z` (mm) for the hand area of the left precentral gyrus.

Other sources: FreeSurfer `fsaverage` pial surfaces (`mris_convert lh.pial lh.stl`), BodyParts3D (CC BY-SA). Check each licence before committing a mesh.

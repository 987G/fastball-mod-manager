"""The game's 3D models (IFF0MODL: NAME.MOD + NAME.0.MOD), on their own (no manager imports), standard library only:

iff.py        the chunk lists of both files: read, and write again with the game's padding rules
modl.py       a model: its meshes, vertex layouts, buffers, textures, bounds; decode the vertices; edits (hide,
              scale, replace a mesh, put a mesh back) written as new .MOD + .0.MOD bytes
obj.py        Wavefront OBJ + MTL out, OBJ in
batshapes.py  the Bat Shapes presets: a new radius along the bat, worked into positions and normals

Errors are one plain sentence (IffError, ModelError, ObjError).
"""

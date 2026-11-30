#!/usr/bin/env python3
"""Build the web model of the Mango Control Hub from its EasyEDA Pro STEP export.

The STEP file names every part by its designator (U1, CN3, F7 ...). This script
meshes it, bakes every part into one mesh per functional group, and writes

  <destination>/mango-control-board.glb    model for the Electronics section
  <destination>/control-board.json         marker and camera data per group

Each group gets its own copies of the materials, named "<group>/<n>", so the
page can highlight one group by recolouring materials. Edit GROUPS below when
the board changes; the descriptions shown on the page live in dist/index.html.

Pass --textures with the folder written by render-board-textures.py to wrap the
copper and silkscreen onto the board. Without it the board is plain green.

Requires: pip install cascadio numpy
"""
import argparse
import json
import re
import struct
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import numpy as np

# Meshing tolerances: linear deflection in millimetres, angular in radians.
TOL_LINEAR = 0.2
TOL_ANGULAR = 0.6

# (group id, designators, areas). Order sets the marker numbers on the page.
#   designators  parts in the 3D model. Ranges are inclusive: 'Q1-Q18'.
#   areas        rectangles (x0, y0, x1, y1) in board millimetres, measured as in EasyEDA
#                from the board's bottom-left corner. Use them for footprints whose parts
#                have no 3D model (plug-in boards, bare headers). Each becomes a highlight
#                patch on the board surface that stays invisible until its group is selected.
# Parts not listed fall into 'passives'; the bare PCB is 'board'. Neither gets a marker.
GROUPS = (
    ('battery-input', 'CN1 Q1 Q2 D1 D2', ()),
    ('fuses', 'F1-F8 F19 F22-F24', ()),
    ('regulators', 'U9 U10 U30 L1-L3', ()),
    ('controllers', '', ((0, 83, 61.5, 108.5), (0, 45.5, 61.5, 70.5))),
    ('hd-motor-channels', 'U1-U4 Q3-Q18 RS1-RS4 C14 C15 C18 C19 C22 C23 C26 C27', ()),
    ('core-motor-channels', 'U5-U8 C30 C35 C40 C45', ()),
    ('encoders', '', ((70, 56.5, 81, 60), (93, 56.5, 104, 60), (115.5, 56.5, 126.5, 60),
                      (135, 56.5, 146, 60), (0.3, 11, 11.5, 28))),
    ('output-terminals', 'CN2-CN11 CN14 CN16 CN18 CN19 CN24 CN25', ()),
    ('servo-ports', 'J28 J36-J42 J45 J46', ()),
    ('control-chips', 'U21-U23 U29 U31-U34 Y1', ()),
    ('safety', 'CN22 U28 D6', ()),
    ('links', 'J25', ((18.5, 41.5, 30, 45), (81.5, 53.5, 93, 57))),
    ('expansion', 'J26 J27 J29-J32 J43 J44', ()),
)
# Groups drawn flat-shaded without stored normals. Their parts are small boxes, so this
# looks the same and roughly halves the file.
FLAT = {'passives'}
BOARD_GREEN = [0.03, 0.2, 0.08, 1]         # board faces when no textures are given
BOARD_EDGE = [0.62, 0.58, 0.36, 1]         # bare laminate on the board's edge and hole walls
PATCH_COLOUR = [0.77, 0.95, 0.42, 0]       # highlight patch; the page raises its alpha when selected
PATCH_LIFT = 0.0003                        # metres above the board surface
DESIGNATOR = re.compile(r'^([A-Z]+)(\d+)$')


def expand(spec):
    names = set()
    for token in spec.split():
        if '-' in token:
            first, last = (DESIGNATOR.match(part) for part in token.split('-'))
            if not first or not last or first[1] != last[1]:
                raise ValueError(f'Bad designator range: {token}')
            names.update(f'{first[1]}{n}' for n in range(int(first[2]), int(last[2]) + 1))
        else:
            names.add(token)
    return names


def read_glb(path):
    data = Path(path).read_bytes()
    if data[:4] != b'glTF':
        raise ValueError(f'{path} is not a binary glTF file')
    length = struct.unpack_from('<I', data, 12)[0]
    document = json.loads(data[20:20 + length])
    return document, data[20 + length + 8:]


def node_matrix(node):
    if 'matrix' in node:
        return np.array(node['matrix'], dtype=np.float64).reshape(4, 4).T
    matrix = np.eye(4)
    if 'scale' in node:
        matrix = np.diag([*node['scale'], 1.0]) @ matrix
    if 'rotation' in node:
        x, y, z, w = node['rotation']
        rotation = np.eye(4)
        rotation[:3, :3] = [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
        matrix = rotation @ matrix
    if 'translation' in node:
        matrix[:3, 3] += node['translation']
    return matrix


def accessor(document, binary, index):
    spec = document['accessors'][index]
    view = document['bufferViews'][spec['bufferView']]
    dtype = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}[spec['componentType']]
    width = {'SCALAR': 1, 'VEC3': 3}[spec['type']]
    offset = view.get('byteOffset', 0) + spec.get('byteOffset', 0)
    stride = view.get('byteStride')
    if stride and stride != np.dtype(dtype).itemsize * width:
        raw = np.frombuffer(binary, np.uint8, stride * spec['count'], offset).reshape(spec['count'], stride)
        return raw[:, :np.dtype(dtype).itemsize * width].copy().view(dtype).reshape(spec['count'], width)
    return np.frombuffer(binary, dtype, spec['count'] * width, offset).reshape(spec['count'], width)


def read_parts(document, binary):
    """Yield (designator or None, mesh name, material index, positions, normals, triangles) in world space."""
    nodes = document['nodes']

    def walk(index, parent, designator):
        node = nodes[index]
        world = parent @ node_matrix(node)
        name = node.get('name', '')
        if DESIGNATOR.match(name):
            designator = name
        if 'mesh' in node:
            mesh = document['meshes'][node['mesh']]
            normal_matrix = np.linalg.inv(world[:3, :3]).T
            for primitive in mesh['primitives']:
                if primitive.get('mode', 4) != 4 or 'indices' not in primitive:
                    continue
                positions = accessor(document, binary, primitive['attributes']['POSITION']).astype(np.float64)
                normals = accessor(document, binary, primitive['attributes']['NORMAL']).astype(np.float64)
                triangles = accessor(document, binary, primitive['indices']).astype(np.int64).reshape(-1, 3)
                positions = positions @ world[:3, :3].T + world[:3, 3]
                normals = normals @ normal_matrix.T
                if np.linalg.det(world[:3, :3]) < 0:
                    triangles = triangles[:, ::-1]
                yield designator, mesh.get('name', ''), primitive.get('material'), positions, normals, triangles
        for child in node.get('children', []):
            yield from walk(child, world, designator)

    for root in document['scenes'][document.get('scene', 0)]['nodes']:
        yield from walk(root, np.eye(4), None)


def weld(positions, normals, triangles, smooth=True):
    """Merge duplicate vertices and drop degenerate triangles. Positions are quantized integers."""
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.round(normals / np.where(lengths == 0, 1, lengths) * 127)
    key = np.hstack([positions, normals]) if smooth else positions
    _, first, inverse = np.unique(key.astype(np.int64), axis=0, return_index=True, return_inverse=True)
    triangles = inverse.reshape(-1)[triangles]
    keep = (triangles[:, 0] != triangles[:, 1]) & (triangles[:, 1] != triangles[:, 2]) & (triangles[:, 0] != triangles[:, 2])
    return positions[first], normals[first], triangles[keep]


def merge(items):
    """Join (positions, normals, triangles) tuples into single arrays."""
    offsets = np.cumsum([0, *[len(positions) for positions, _, _ in items]])
    return (np.vstack([positions for positions, _, _ in items]),
            np.vstack([normals for _, normals, _ in items]),
            np.vstack([triangles + offset for (_, _, triangles), offset in zip(items, offsets)]))


class Writer:
    """Collects the binary buffer, buffer views and accessors of the output file."""

    def __init__(self):
        self.blob = bytearray()
        self.views = []
        self.accessors = []

    def align(self):
        while len(self.blob) % 4:
            self.blob.append(0)

    def add(self, values, component, kind, target, bounds=False, normalized=False):
        values = np.ascontiguousarray(values)
        self.align()
        view = {'buffer': 0, 'byteOffset': len(self.blob), 'target': target}
        if kind == 'VEC3' and values.itemsize < 4:      # vertex data must sit on 4-byte boundaries
            stride = -(-values.itemsize * 3 // 4) * 4
            padded = np.zeros((len(values), stride // values.itemsize), dtype=values.dtype)
            padded[:, :3] = values
            view['byteStride'] = stride
            self.blob += padded.tobytes()
        else:
            self.blob += values.tobytes()
        view['byteLength'] = len(self.blob) - view['byteOffset']
        self.views.append(view)
        spec = {'bufferView': len(self.views) - 1, 'componentType': component, 'count': len(values), 'type': kind}
        if normalized:
            spec['normalized'] = True
        if bounds:
            spec['min'] = values.min(axis=0).tolist()
            spec['max'] = values.max(axis=0).tolist()
        self.accessors.append(spec)
        return len(self.accessors) - 1

    def add_indices(self, triangles, vertex_count):
        small = vertex_count <= 65535
        return self.add(triangles.astype(np.uint16 if small else np.uint32).reshape(-1), 5123 if small else 5125, 'SCALAR', 34963)

    def add_bytes(self, data):
        self.align()
        self.views.append({'buffer': 0, 'byteOffset': len(self.blob), 'byteLength': len(data)})
        self.blob += data
        return len(self.views) - 1


def build(document, binary, textures=None):
    membership = {}
    for group, spec, _ in GROUPS:
        for name in expand(spec):
            if name in membership:
                raise ValueError(f'{name} is listed in both {membership[name]} and {group}')
            membership[name] = group

    buckets = defaultdict(list)                 # (group, source material) -> primitives
    part_points = defaultdict(list)             # designator -> positions
    for designator, mesh_name, source_material, positions, normals, triangles in read_parts(document, binary):
        if designator is None:
            group = 'board' if mesh_name.startswith('Board') else 'passives'
        else:
            group = membership.get(designator, 'passives')
            part_points[designator].append(positions)
        buckets[group, source_material].append((positions, normals, triangles))
    missing = sorted(set(membership) - set(part_points))
    if missing:
        raise ValueError(f'Designators in GROUPS that are not in the model: {", ".join(missing)}')

    # Put the board flat with its top face on y = 0 and its centre on the origin, in metres.
    board = np.vstack([p for (group, _), items in buckets.items() if group == 'board' for p, _, _ in items])
    low, high = board.min(axis=0), board.max(axis=0)
    thin = int(np.argmin(high - low))
    if thin == 2:                               # Z-up export: turn it to glTF's Y-up
        turn = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=np.float64)
        for items in buckets.values():
            items[:] = [(p @ turn.T, n @ turn.T, t) for p, n, t in items]
        for points in part_points.values():
            points[:] = [p @ turn.T for p in points]
        board = board @ turn.T
        low, high = board.min(axis=0), board.max(axis=0)
    elif thin != 1:
        raise ValueError('Expected the board to lie flat in a Y-up or Z-up model')
    scale = 0.001 if (high - low).max() > 5 else 1.0
    origin = np.array([(low[0] + high[0]) / 2, high[1], (low[2] + high[2]) / 2])
    size = (high - low) * scale                 # board width, thickness, depth

    def place(points):
        return (points - origin) * scale

    # Vertex positions are stored as 16-bit integers (KHR_mesh_quantization); each node scales them back.
    model = place(np.vstack([p for items in buckets.values() for p, _, _ in items]))
    model_centre = (model.min(axis=0) + model.max(axis=0)) / 2
    step = float((model.max(axis=0) - model.min(axis=0)).max() / 65000)

    def quantize(points):
        return np.round((points - model_centre) / step)

    writer = Writer()
    out = {'asset': {'version': '2.0', 'generator': 'Landex Mango Control Hub export'}, 'scene': 0,
           'extensionsUsed': ['KHR_mesh_quantization'], 'extensionsRequired': ['KHR_mesh_quantization'],
           'scenes': [{'nodes': []}], 'nodes': [], 'meshes': [], 'materials': []}

    def add_material(name, colour, metallic=0.0, roughness=0.55, texture=None, blend=False):
        pbr = {'baseColorFactor': colour, 'metallicFactor': metallic, 'roughnessFactor': roughness}
        if texture is not None:
            pbr['baseColorTexture'] = {'index': texture}
        spec = {'name': name, 'pbrMetallicRoughness': pbr}
        if blend:
            spec.update(alphaMode='BLEND', doubleSided=True)
        out['materials'].append(spec)
        return len(out['materials']) - 1

    def board_primitives():
        """Split the bare board into its top face, bottom face and edges, and map the textures."""
        positions, normals, triangles = merge([item for (owner, _), items in buckets.items() if owner == 'board' for item in items])
        positions, _, triangles = weld(quantize(place(positions)), normals, triangles, smooth=False)
        real = positions * step + model_centre
        corners = real[triangles]
        facing = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        lengths = np.linalg.norm(facing, axis=1)
        upward = facing[:, 1] / np.where(lengths == 0, 1, lengths)
        if textures:
            out['samplers'] = [{'magFilter': 9729, 'minFilter': 9987, 'wrapS': 33071, 'wrapT': 33071}]
            out['images'] = [{'bufferView': writer.add_bytes(textures[side]), 'mimeType': 'image/jpeg'} for side in ('top', 'bottom')]
            out['textures'] = [{'sampler': 0, 'source': 0}, {'sampler': 0, 'source': 1}]
        primitives = []
        for name, chosen in (('top', upward > 0.9), ('bottom', upward < -0.9), ('edge', np.abs(upward) <= 0.9)):
            used, remapped = np.unique(triangles[chosen], return_inverse=True)
            if not len(used):
                continue
            attributes = {'POSITION': writer.add(positions[used].astype(np.int16), 5122, 'VEC3', 34962, bounds=True)}
            if name == 'edge':
                material = add_material('board/edge', BOARD_EDGE)
            elif textures:
                # Image x runs along the board's width. The bottom image is drawn as seen from below.
                u = real[used, 0] / size[0] + 0.5
                v = real[used, 2] / size[2] + 0.5
                attributes['TEXCOORD_0'] = writer.add(np.column_stack([u if name == 'top' else 1 - u, v]).astype(np.float32), 5126, 'VEC2', 34962)
                material = add_material(f'board/{name}', [1, 1, 1, 1], texture=0 if name == 'top' else 1)
            else:
                material = add_material(f'board/{name}', BOARD_GREEN)
            primitives.append({'attributes': attributes, 'indices': writer.add_indices(remapped.reshape(-1, 3), len(used)),
                               'material': material, 'mode': 4})
        return primitives, len(triangles)

    def group_primitives(group):
        primitives, count = [], 0
        sources = sorted((material for owner, material in buckets if owner == group), key=lambda value: -1 if value is None else value)
        for source_material in sources:
            positions, normals, triangles = merge(buckets[group, source_material])
            positions, normals, triangles = weld(quantize(place(positions)), normals, triangles, smooth=group not in FLAT)
            if not len(triangles):
                continue
            pbr = (document['materials'][source_material] if source_material is not None else {}).get('pbrMetallicRoughness', {})
            attributes = {'POSITION': writer.add(positions.astype(np.int16), 5122, 'VEC3', 34962, bounds=True)}
            if group not in FLAT:
                attributes['NORMAL'] = writer.add(normals.astype(np.int8), 5120, 'VEC3', 34962, normalized=True)
            material = add_material(f'{group}/{len(primitives)}', pbr.get('baseColorFactor', [0.6, 0.6, 0.6, 1]),
                                    pbr.get('metallicFactor', 0.1), pbr.get('roughnessFactor', 0.6))
            primitives.append({'attributes': attributes, 'indices': writer.add_indices(triangles, len(positions)),
                               'material': material, 'mode': 4})
            count += len(triangles)
        return primitives, count

    def patch_corners(areas):
        """Corner points of the highlight rectangles, just above the board surface."""
        corners = []
        for x0, y0, x1, y1 in areas:
            for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
                corners.append([x / 1000 - size[0] / 2, PATCH_LIFT, size[2] / 2 - y / 1000])
        return np.array(corners)

    def patch_primitive(group, corners):
        faces = np.array([[start, start + 1, start + 2, start, start + 2, start + 3] for start in range(0, len(corners), 4)])
        return {'attributes': {'POSITION': writer.add(quantize(corners).astype(np.int16), 5122, 'VEC3', 34962, bounds=True)},
                'indices': writer.add_indices(faces.reshape(-1, 3), len(corners)),
                'material': add_material(f'{group}/patch', PATCH_COLOUR, blend=True), 'mode': 4}

    patches = {group: patch_corners(areas) for group, _, areas in GROUPS if areas}
    triangles_total = 0
    for group in ['board', 'passives', *[group for group, _, _ in GROUPS]]:
        primitives, count = board_primitives() if group == 'board' else group_primitives(group)
        triangles_total += count
        if group in patches:
            primitives.append(patch_primitive(group, patches[group]))
        if primitives:
            out['meshes'].append({'name': group, 'primitives': primitives})
            out['nodes'].append({'name': group, 'mesh': len(out['meshes']) - 1,
                                 'translation': [float(v) for v in model_centre], 'scale': [step] * 3})
            out['scenes'][0]['nodes'].append(len(out['nodes']) - 1)
    out['accessors'] = writer.accessors
    out['bufferViews'] = writer.views
    out['buffers'] = [{'byteLength': len(writer.blob)}]

    # Marker and camera data. The marker sits on top of the part (or patch) nearest the group's centre.
    metadata = {'board': {'size': [round(float(v), 5) for v in size]}, 'groups': []}
    for group, spec, _ in GROUPS:
        boxes = [place(np.vstack(part_points[name])) for name in expand(spec)]
        if group in patches:
            boxes += [patches[group][start:start + 4] for start in range(0, len(patches[group]), 4)]
        everything = np.vstack(boxes)
        centre = (everything.min(axis=0) + everything.max(axis=0)) / 2
        nearest = min(boxes, key=lambda points: np.linalg.norm(((points.min(axis=0) + points.max(axis=0)) / 2 - centre)[[0, 2]]))
        marker = (nearest.min(axis=0) + nearest.max(axis=0)) / 2
        underside = everything[:, 1].max() < -size[1] / 2
        marker[1] = nearest[:, 1].min() if underside else nearest[:, 1].max()
        metadata['groups'].append({
            'id': group,
            'side': 'bottom' if underside else 'top',
            'marker': [round(float(v), 5) for v in marker],
            'target': [round(float(v), 5) for v in centre],
            'radius': round(float(np.linalg.norm((everything.max(axis=0) - everything.min(axis=0))[[0, 2]]) / 2), 5),
        })
    return out, bytes(writer.blob), metadata, triangles_total


def write_glb(path, document, binary):
    text = json.dumps(document, separators=(',', ':')).encode()
    text += b' ' * (-len(text) % 4)
    binary += b'\0' * (-len(binary) % 4)
    with open(path, 'wb') as handle:
        handle.write(struct.pack('<4sII', b'glTF', 2, 28 + len(text) + len(binary)))
        handle.write(struct.pack('<I4s', len(text), b'JSON') + text)
        handle.write(struct.pack('<I4s', len(binary), b'BIN\0') + binary)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', type=Path, help='EasyEDA Pro STEP export of the board (or a GLB already meshed from it)')
    parser.add_argument('destination', type=Path, help='Output assets directory')
    parser.add_argument('--textures', type=Path, help='Folder holding board-top.jpg and board-bottom.jpg from render-board-textures.py')
    options = parser.parse_args()

    textures = None
    if options.textures:
        textures = {side: (options.textures / f'board-{side}.jpg').read_bytes() for side in ('top', 'bottom')}

    if options.source.suffix.lower() == '.glb':
        document, binary = read_glb(options.source)
    else:
        try:
            import cascadio
        except ImportError:
            sys.exit('STEP input needs the cascadio package: pip install cascadio')
        with tempfile.TemporaryDirectory() as folder:
            meshed = Path(folder) / 'board.glb'
            cascadio.step_to_glb(str(options.source), str(meshed), tol_linear=TOL_LINEAR, tol_angular=TOL_ANGULAR, merge_primitives=False)
            document, binary = read_glb(meshed)

    out, blob, metadata, triangles = build(document, binary, textures)
    options.destination.mkdir(parents=True, exist_ok=True)
    model = options.destination / 'mango-control-board.glb'
    write_glb(model, out, blob)
    (options.destination / 'control-board.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print(f'{model.name}: {model.stat().st_size:,} bytes, {triangles:,} triangles, {len(metadata["groups"])} groups')


if __name__ == '__main__':
    main()

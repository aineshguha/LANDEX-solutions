#!/usr/bin/env python3
"""Bind visible Onshape Assembly 5 meshes to the mate frames from its URDF export."""
import argparse
from array import array
import copy
import json
import math
import struct
import sys
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree

IDENTITY = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
# URDF is Z-up. The reference Onshape scene is Y-up with a -90° X rotation.
Y_UP = (1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1)
ARM_JOINTS = (
    ('revolute_6', 'base', 'Base rotation', 38),
    ('revolute_5', 'shoulder', 'Shoulder', 35),
    ('revolute_4', 'elbow', 'Elbow', 30),
    ('revolute_3', 'wrist-pitch', 'Wrist pitch', 32),
    ('revolute_2', 'wrist-roll', 'Wrist roll', 60),
    ('revolute_1_1', 'gripper', 'Gripper', 18),
)
# The direct export retains all four wheel occurrences in the same local mesh.
# Two are on circular mates. The other pair is fixed in this CAD assembly.
WHEEL_LINKS = {
    'wheel': ('htd5_20_tooth_custom_pulley_3', None),
    'wheel_1': ('htd5_20_tooth_custom_pulley_1', 'planar_1_2'),
    'wheel_2': ('htd5_20_tooth_custom_pulley_2', None),
    'wheel_3': ('htd5_20_tooth_custom_pulley', 'cylindrical_1_1'),
}
BASE_OVERRIDES = {
    'Base_08q:1__Body1': 'base_08q_1__body2',
    'Base_08q:1__Body3': 'base_08q_1__body2',
}


def multiply(left, right):
    return tuple(sum(left[k * 4 + row] * right[col * 4 + k] for k in range(4))
                 for col in range(4) for row in range(4))


def with_translation(matrix, xyz):
    return (*matrix[:12], *xyz, 1)


def transform(matrix, xyz, vector=False):
    return tuple(sum(matrix[i * 4 + k] * xyz[i] for i in range(3))
                 + (0 if vector else matrix[12 + k]) for k in range(3))


def inverse(matrix):
    rotation = tuple(matrix[row * 4 + col] if max(row, col) < 3 else int(row == col)
                     for col in range(4) for row in range(4))
    return with_translation(rotation, transform(rotation, tuple(-v for v in matrix[12:15]), True))


def origin(element):
    item = element.find('origin')
    if item is None:
        return IDENTITY
    x, y, z = map(float, item.get('rpy', '0 0 0').split())
    cx, cy, cz = math.cos(x), math.cos(y), math.cos(z)
    sx, sy, sz = math.sin(x), math.sin(y), math.sin(z)
    rx = (1, 0, 0, 0, 0, cx, sx, 0, 0, -sx, cx, 0, 0, 0, 0, 1)
    ry = (cy, 0, -sy, 0, 0, 1, 0, 0, sy, 0, cy, 0, 0, 0, 0, 1)
    rz = (cz, sz, 0, 0, -sz, cz, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
    return with_translation(multiply(multiply(rz, ry), rx), map(float, item.get('xyz', '0 0 0').split()))


def unit(vector):
    size = math.sqrt(sum(x * x for x in vector))
    if size == 0:
        raise ValueError('Zero-length joint axis')
    return tuple(x / size for x in vector)


def read_glb(path):
    data = path.read_bytes()
    if struct.unpack_from('<4sII', data) != (b'glTF', 2, len(data)):
        raise ValueError(f'Invalid GLB 2.0 header: {path}')
    size, kind = struct.unpack_from('<I4s', data, 12)
    bin_size, bin_kind = struct.unpack_from('<I4s', data, 20 + size)
    if kind != b'JSON' or bin_kind != b'BIN\0' or 28 + size + bin_size != len(data):
        raise ValueError(f'Unexpected GLB chunk layout: {path}')
    return json.loads(data[20:20 + size]), data[28 + size:]


def mesh_bounds(document, mesh_index=None):
    meshes = document['meshes'] if mesh_index is None else [document['meshes'][mesh_index]]
    accessors = [document['accessors'][p['attributes']['POSITION']] for m in meshes for p in m['primitives']]
    return tuple(tuple(reducer(a[key][axis] for a in accessors) for axis in range(3))
                 for key, reducer in [('min', min), ('max', max)])


def midpoint(bounds):
    return tuple((left + right) / 2 for left, right in zip(*bounds))


def read_reference(document):
    items = []

    def walk(index, parent, arm=False):
        node = document['nodes'][index]
        matrix = multiply(parent, node.get('matrix', IDENTITY))
        arm = arm or node.get('name', '').startswith('SO_ARM_100 Assembly')
        if 'mesh' in node and node['name'] != 'Origin Cube':
            mesh = node['mesh']
            center = transform(matrix, midpoint(mesh_bounds(document, mesh)))
            items.append({'name': node['name'], 'mesh': mesh, 'world': matrix, 'center': center, 'arm': arm})
        for child in node.get('children', []):
            walk(child, matrix, arm)

    for index in document['scenes'][document.get('scene', 0)]['nodes']:
        walk(index, IDENTITY)
    return items


def read_mates(urdf_path):
    robot = ElementTree.parse(urdf_path).getroot()
    joints = {j.get('name'): j for j in robot.findall('joint')}
    links = {l.get('name'): l for l in robot.findall('link')}
    children = defaultdict(list)
    for joint in joints.values():
        children[joint.find('parent').get('link')].append(joint)
    frames, parents, visuals = {}, {}, []
    bounds_cache = {}

    def walk(name, matrix, parent=None):
        frames[name], parents[name] = matrix, parent
        for visual in links[name].findall('visual'):
            mesh = Path(visual.find('geometry/mesh').get('filename')).name
            if mesh not in bounds_cache:
                geometry, _ = read_glb(urdf_path.parent.parent / 'meshes' / mesh)
                bounds_cache[mesh] = mesh_bounds(geometry)
            center = transform(multiply(matrix, origin(visual)), midpoint(bounds_cache[mesh]))
            visuals.append((name, center))
        for joint in children[name]:
            walk(joint.find('child').get('link'), multiply(matrix, origin(joint)), name)

    walk('root', Y_UP)
    if len(frames) != len(links):
        raise ValueError('The URDF root does not reach every link')
    return joints, frames, parents, visuals


def bind_reference(bodies, visuals):
    available = list(visuals)
    for body in bodies:
        if body['name'] in BASE_OVERRIDES:
            # The URDF duplicates this rigid mount across two branches. The
            # reference GLB places the three visible base bodies in one mount.
            body['link'] = BASE_OVERRIDES[body['name']]
            continue
        gap, index = min((math.dist(body['center'], center), i) for i, (_, center) in enumerate(available))
        if gap > 0.0001:
            raise ValueError(f'Could not match {body["name"]} to its URDF visual ({gap * 1000:.3f} mm)')
        body['link'], _ = available.pop(index)
    return bodies


def clip_spec(clip, label, limit):
    return {'clip': clip, 'label': label, 'min': -limit, 'max': limit,
            'initial': 0, 'duration': 1, 'step': 1, 'unit': '°'}


def source_geometry(reference, binary, bodies):
    """Batch faces by material within each rigid body without retessellating."""
    doc = {'asset': {'version': '2.0', 'generator': 'Landex Onshape Assembly 5 motion export'},
           'scene': 0, 'scenes': [{'nodes': [0]}], 'nodes': [{'name': 'ATCR 1', 'children': []}],
           'meshes': [], 'materials': [], 'accessors': [], 'bufferViews': [], 'animations': []}
    output = bytearray()
    remaps = defaultdict(dict)

    def write_accessor(blob, target, component, kind, count, bounds=None):
        output.extend(b'\0' * (-len(output) % 4))
        view = {'buffer': 0, 'byteOffset': len(output), 'byteLength': len(blob), 'target': target}
        index = len(doc['accessors'])
        accessor = {'bufferView': len(doc['bufferViews']), 'componentType': component, 'type': kind, 'count': count}
        if bounds is not None:
            accessor['min'], accessor['max'] = bounds
        doc['bufferViews'].append(view)
        doc['accessors'].append(accessor)
        output.extend(blob)
        return index

    def read_accessor(index, component, kind, width):
        accessor = reference['accessors'][index]
        if 'sparse' in accessor:
            raise ValueError('Sparse accessor not supported for these Onshape exports')
        view = reference['bufferViews'][accessor['bufferView']]
        if accessor['componentType'] != component or accessor['type'] != kind or view.get('byteStride', width) != width:
            raise ValueError('Unexpected vertex or index layout in the reference GLB')
        start = view.get('byteOffset', 0) + accessor.get('byteOffset', 0)
        return accessor, binary[start:start + width * accessor['count']]

    def merge_mesh(index):
        mesh = reference['meshes'][index]
        groups = defaultdict(list)
        for part in mesh['primitives']:
            if part.get('mode', 4) != 4 or 'targets' in part or 'extensions' in part:
                raise ValueError('Expected ordinary indexed triangle geometry')
            groups[part['material']].append(part)
        primitives = []
        for material, parts in groups.items():
            position, normal = bytearray(), bytearray()
            indices = array('I')
            count = 0
            low, high = [math.inf] * 3, [-math.inf] * 3
            for part in parts:
                attributes = part['attributes']
                if set(attributes) - {'NORMAL', 'POSITION', 'TEXCOORD_0'}:
                    raise ValueError('Unexpected reference vertex attribute')
                acc, points = read_accessor(attributes['POSITION'], 5126, 'VEC3', 12)
                _, normals = read_accessor(attributes['NORMAL'], 5126, 'VEC3', 12)
                _, triangles = read_accessor(part['indices'], 5125, 'SCALAR', 4)
                position.extend(points)
                normal.extend(normals)
                indices.extend(i + count for (i,) in struct.iter_unpack('<I', triangles))
                count += acc['count']
                low = [min(x, y) for x, y in zip(low, acc['min'])]
                high = [max(x, y) for x, y in zip(high, acc['max'])]
            index_component = 5123 if count <= 65536 else 5125
            if index_component == 5123:
                indices = array('H', indices)
            if sys.byteorder != 'little':
                indices.byteswap()
            primitives.append({
                'attributes': {
                    'POSITION': write_accessor(position, 34962, 5126, 'VEC3', count, (low, high)),
                    'NORMAL': write_accessor(normal, 34962, 5126, 'VEC3', count),
                },
                'indices': write_accessor(indices.tobytes(), 34963, index_component, 'SCALAR', len(indices)),
                'material': clone('materials', material, lambda i: copy.deepcopy(reference['materials'][i])),
            })
        return {'name': mesh['name'], 'primitives': primitives}

    def clone(kind, index, build):
        if index not in remaps[kind]:
            value = build(index)
            remaps[kind][index] = len(doc[kind])
            doc[kind].append(value)
        return remaps[kind][index]

    for body in bodies:
        clone('meshes', body['mesh'], merge_mesh)
    return doc, output, remaps['meshes']


def build_view(view, reference, binary, bodies, joints, frames, parents):
    included = [body for body in bodies if view == 'whole' or body['arm'] == (view == 'arm')]
    if view == 'drivetrain':
        included = [body for body in included if body['name'] != 'Part 12']
    doc, data, meshes = source_geometry(reference, binary, included)
    nodes = doc['nodes']
    origin_world = IDENTITY
    if view == 'arm':
        base = next(body for body in included if body['name'] == 'Base_08q:1__Body2')
        origin_world = with_translation(IDENTITY, base['center'])
    initial_frames = {0: origin_world}

    def put(name, parent, world, mesh=None):
        node = {'name': name, 'matrix': multiply(inverse(initial_frames[parent]), world)}
        if mesh is not None:
            node['mesh'] = meshes[mesh]
        index = len(nodes)
        nodes[parent].setdefault('children', []).append(index)
        nodes.append(node)
        initial_frames[index] = world
        return index

    def pivot(name, parent):
        index = len(nodes)
        nodes[parent].setdefault('children', []).append(index)
        nodes.append({'name': name, 'rotation': [0, 0, 0, 1]})
        initial_frames[index] = initial_frames[parent]
        return index

    def float_accessor(values, kind, count, bounds=None):
        data.extend(b'\0' * (-len(data) % 4))
        packed = struct.pack(f'<{len(values)}f', *values)
        index = len(doc['accessors'])
        accessor = {'bufferView': len(doc['bufferViews']), 'componentType': 5126, 'type': kind, 'count': count}
        if bounds is not None:
            accessor['min'], accessor['max'] = bounds
        doc['accessors'].append(accessor)
        doc['bufferViews'].append({'buffer': 0, 'byteOffset': len(data), 'byteLength': len(packed)})
        data.extend(packed)
        return index

    specs = []

    def add_clip(spec, targets):
        time = float_accessor([0, .25, .5, .75, 1], 'SCALAR', 5, ([0], [1]))
        samplers, channels = [], []
        for node, axis in targets:
            rotations = []
            for position in range(5):
                degrees = spec['min'] + position / 4 * (spec['max'] - spec['min'])
                angle = math.radians(degrees) / 2
                rotations.extend([*(v * math.sin(angle) for v in axis), math.cos(angle)])
            output = float_accessor(rotations, 'VEC4', 5)
            channels.append({'sampler': len(samplers), 'target': {'node': node, 'path': 'rotation'}})
            samplers.append({'input': time, 'output': output, 'interpolation': 'LINEAR'})
        doc['animations'].append({'name': spec['clip'], 'channels': channels, 'samplers': samplers})
        specs.append(spec)

    arm_pivots = {}
    if view != 'drivetrain':
        parent = 0
        for name, slug, label, limit in ARM_JOINTS:
            joint = joints[name]
            link = joint.find('child').get('link')
            frame = put(f'{name} mate frame', parent, frames[link])
            turn = pivot(f'arm-{slug} joint', frame)
            arm_pivots[link] = turn
            add_clip(clip_spec(f'arm-{slug}', label, limit), [(turn, unit(tuple(map(float, joint.find('axis').get('xyz').split()))))])
            parent = turn

    wheel_pivots = {}
    if view != 'arm':
        wheels = {body['link']: body for body in included if body['name'] == 'Wheel'}
        wheel_targets = []
        for link, (pulley, mate) in WHEEL_LINKS.items():
            wheel = wheels[link]
            if mate is not None:
                joint = joints[mate]
                frame = frames[joint.find('child').get('link')]
                axis = unit(tuple(map(float, joint.find('axis').get('xyz').split())))
                if transform(frame, axis, True)[0] < 0:
                    axis = tuple(-v for v in axis)
            else:
                # The circular wheel end faces have equal Y/Z diameter and an
                # axial normal along local X. Use the measured shaft center.
                low, high = mesh_bounds(reference, wheel['mesh'])
                if max(abs(low[1] + high[1]), abs((low[2] + high[2]) / 2 - .05715)) > .0001:
                    raise ValueError('Wheel mesh axis no longer matches the validated shaft center')
                frame = with_translation(wheel['world'], transform(wheel['world'], ((low[0] + high[0]) / 2, 0, .05715)))
                axis = (1, 0, 0) if frame[0] > 0 else (-1, 0, 0)
            fixed = put(f'{link} axle frame', 0, frame)
            turn = pivot(f'{link} axle rotation', fixed)
            wheel_targets.append((turn, axis))
            wheel_pivots[link] = wheel_pivots[pulley] = turn
        add_clip(clip_spec('drivetrain-wheels', 'Wheel rotation', 180), wheel_targets)
        if view == 'whole':
            specs.insert(0, specs.pop())

    for body in included:
        link = body['link']
        parent = wheel_pivots.get(link, 0)
        while body['arm'] and link is not None:
            if link in arm_pivots:
                parent = arm_pivots[link]
                break
            link = parents[link]
        index = put(body['name'], parent, body['world'], body['mesh'])
        # Confirm the composed mesh world matrix retains the direct export pose.
        rebuilt = multiply(initial_frames[parent], nodes[index]['matrix'])
        if max(abs(x-y) for x,y in zip(rebuilt,body['world'])) > 1e-6:
            raise ValueError(f'Neutral pose changed for {body["name"]}')
    return doc, data, specs


def write_glb(path, doc, bin_data):
    bin_data.extend(b'\0' * (-len(bin_data) % 4))
    doc['buffers'] = [{'byteLength': len(bin_data)}]
    raw = json.dumps(doc, separators=(',', ':')).encode('utf-8')
    raw += b' ' * (-len(raw) % 4)
    temporary = path.with_suffix('.glb.tmp')
    with temporary.open('wb') as output:
        output.write(struct.pack('<4sIII4s', b'glTF', 2, 28 + len(raw) + len(bin_data), len(raw), b'JSON'))
        output.write(raw)
        output.write(struct.pack('<I4s', len(bin_data), b'BIN\0'))
        output.write(bin_data)
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference', type=Path, help='Visible Assembly 5 Onshape GLB export, Y-up')
    parser.add_argument('urdf', type=Path, help='Assembly 5 URDF export, with sibling ../meshes directory')
    parser.add_argument('destination', type=Path, help='Output assets directory')
    options = parser.parse_args()
    reference, binary = read_glb(options.reference)
    joints, frames, parents, visuals = read_mates(options.urdf)
    bodies = bind_reference(read_reference(reference), visuals)
    if len(bodies) != 41:
        raise ValueError(f'Expected 41 visible bodies, found {len(bodies)}')
    options.destination.mkdir(parents=True, exist_ok=True)
    metadata = {}
    for view, slug in [('whole', 'full'), ('drivetrain', 'drivetrain'), ('arm', 'arm')]:
        document, data, metadata[view] = build_view(view, reference, binary, bodies, joints, frames, parents)
        model = options.destination / f'atcr1-{slug}-motion.glb'
        write_glb(model, document, data)
        print(f'{model.name}: {model.stat().st_size:,} bytes, {len(document["animations"])} joint controls')
    (options.destination / 'cad-motion.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()

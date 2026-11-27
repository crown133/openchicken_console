"""Snapshot the local RL robot_walk.xml as a display-only URDF and exact STL assets.

Only visual geometry and hinge transforms are exported. Simulation, actuator,
collision and calibration settings never become control settings in the console.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import xml.etree.ElementTree as ET

from build_visual_model import ROOT, numbers, origin


def build(source):
    source = source.resolve()
    model = ET.parse(source).getroot()
    assert model.find('compiler').get('angle') == 'radian'
    assert not model.findall('.//include'), 'Use the self-contained robot_walk.xml'
    out = ROOT/'models/openchicken-20261127'
    out.mkdir(parents=True, exist_ok=True)
    materials = {m.get('name'): m.get('rgba') for m in model.findall('asset/material')}
    meshes = {m.get('name', Path(m.get('file')).stem): m for m in model.findall('asset/mesh')}
    bodies = list(model.find('worldbody').iter('body'))
    indices = {id(body): i for i, body in enumerate(bodies)}
    parents = {id(child): indices[id(body)] for body in bodies for child in body.findall('body')}
    root = ET.Element('robot', name='openchicken_rl_visual')
    ET.SubElement(root, 'link', name='world')
    mapping, parts, triangles = {}, 0, 0
    for index, body in enumerate(bodies):
        link_name = f'body_{index}'
        link = ET.SubElement(root, 'link', name=link_name)
        for geom in body.findall('geom'):
            if geom.get('class') != 'visual':
                continue
            mesh = meshes[geom.get('mesh')]
            visual = ET.SubElement(link, 'visual', name=f'visual_{parts}_{geom.get("mesh")}')
            origin(visual, geom)
            geometry = ET.SubElement(visual, 'geometry')
            ET.SubElement(geometry, 'mesh', filename=mesh.get('file'), scale=mesh.get('scale', '1 1 1'))
            material = ET.SubElement(visual, 'material', name=f'visual_material_{parts}')
            ET.SubElement(material, 'color', rgba=geom.get('rgba', materials[geom.get('material')]))
            parts += 1
            triangles += struct.unpack_from('<I', (source.parent/mesh.get('file')).read_bytes(), 80)[0]
        hinges = body.findall('joint')
        assert len(hinges) <= 1, 'This display export supports one hinge per body'
        hinge = hinges[0] if hinges else None
        parent = parents.get(id(body), -1)
        joint = ET.SubElement(root, 'joint', name=hinge.get('name') if hinge is not None else f'fixed_{index}',
                              type='revolute' if hinge is not None else 'fixed')
        ET.SubElement(joint, 'parent', link='world' if parent < 0 else f'body_{parent}')
        ET.SubElement(joint, 'child', link=link_name)
        origin(joint, body)
        if hinge is not None:
            assert hinge.get('type', 'hinge') == 'hinge'
            assert numbers(hinge, 'pos', '0 0 0') == [0, 0, 0]
            assert float(hinge.get('ref', '0')) == 0
            ET.SubElement(joint, 'axis', xyz=hinge.get('axis', '0 0 1'))
            low, high = hinge.get('range').split()
            # URDF requires these placeholders; they are never hardware settings.
            ET.SubElement(joint, 'limit', lower=low, upper=high, effort='1', velocity='1')
            mapping[hinge.get('name')] = dict(link=link_name, source_body=body.get('name'),
                                             direction=1, model_offset=0, verified=False)
    files = [(source, 'source.mjcf.xml')]
    files += [(source.parent/m.get('file'), m.get('file')) for m in meshes.values()]
    files += [(source.parents[4]/name, name) for name in ('LICENSE', 'LICENSE-MODELS.md')]
    files.append((source.parent/'APPEARANCE.md', 'APPEARANCE.md'))
    rows = []
    for src, relative in files:
        dest = out/relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        rows.append(dict(source_path=str(src), destination=relative, size=dest.stat().st_size,
                         sha256=hashlib.sha256(dest.read_bytes()).hexdigest()))
    ET.indent(root)
    ET.ElementTree(root).write(out/'robot.urdf', encoding='utf-8', xml_declaration=True)
    (out/'SOURCES.json').write_text(json.dumps(rows, indent=2)+'\n')
    provenance = dict(model_id='openchicken-20261127', source='local openchicken_rl',
                      source_path=str(source), source_sha256=rows[0]['sha256'],
                      meshes=len(meshes), bodies=len(bodies), parts=parts, instanced_triangles=triangles,
                      quality='original STL, no decimation', model_verified=False, joints=mapping,
                      note='Display-only snapshot. 14 feedback joints retain their names; passive_beak stays at zero without telemetry. No homing offset reapplied.',
                      attribution='Pollen Robotics / microduck_rl, with local OpenChicken model and appearance updates. See LICENSE-MODELS.md and APPEARANCE.md.')
    (out/'provenance.json').write_text(json.dumps(provenance, indent=2)+'\n')
    print(json.dumps({k: provenance[k] for k in ('meshes', 'bodies', 'parts', 'instanced_triangles')}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Local openchicken_rl robot_walk.xml')
    build(parser.parse_args().source)

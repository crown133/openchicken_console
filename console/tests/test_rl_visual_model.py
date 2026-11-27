"""The current display snapshot must preserve the RL model's geometry and frames."""
import hashlib
import json
import math
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

from protocol.model import JOINTS, MODEL_DIRECTORY, MODEL_ID
from tests.test_model_transforms import multiply, quaternion_transform, reference_poses, urdf_transform

FOLDER = Path(__file__).resolve().parents[1]/'models'/MODEL_DIRECTORY


class RlVisualModelTests(unittest.TestCase):
    def test_snapshot_assets_and_identity(self):
        rows = json.loads((FOLDER/'SOURCES.json').read_text())
        for row in rows:
            data = (FOLDER/row['destination']).read_bytes()
            self.assertEqual(len(data), row['size'])
            self.assertEqual(hashlib.sha256(data).hexdigest(), row['sha256'])
        provenance = json.loads((FOLDER/'provenance.json').read_text())
        self.assertEqual(provenance['model_id'], MODEL_ID)
        self.assertFalse(provenance['model_verified'])
        root = ET.parse(FOLDER/'robot.urdf').getroot()
        joints = {j.get('name') for j in root.findall('joint') if j.get('type') != 'fixed'}
        self.assertEqual(joints, {name for _, name, _, _ in JOINTS} | {'passive_beak'})
        self.assertFalse(root.findall('.//collision'))
        source = ET.parse(FOLDER/'source.mjcf.xml').getroot()
        geoms = [g for g in source.findall('.//worldbody//geom') if g.get('class') == 'visual']
        visuals = root.findall('.//visual')
        self.assertEqual(len(visuals), len(geoms))
        materials = {m.get('name'): m.get('rgba') for m in source.findall('asset/material')}
        meshes = {m.get('name', Path(m.get('file')).stem): m for m in source.findall('asset/mesh')}
        for geom, visual in zip(geoms, visuals, strict=True):
            mesh = meshes[geom.get('mesh')]
            self.assertEqual(visual.find('geometry/mesh').get('filename'), mesh.get('file'))
            self.assertEqual(visual.find('geometry/mesh').get('scale'), mesh.get('scale', '1 1 1'))
            self.assertEqual(visual.find('material/color').get('rgba'), geom.get('rgba', materials[geom.get('material')]))

    def test_world_transforms_in_all_joint_poses(self):
        root = ET.parse(FOLDER/'robot.urdf').getroot()
        links = {link.get('name'): link for link in root.findall('link')}
        for case in reference_poses(FOLDER/'source.mjcf.xml'):
            world = {'world': quaternion_transform((1, 0, 0, 0))}
            for joint in root.findall('joint'):
                child, parent = joint.find('child').get('link'), joint.find('parent').get('link')
                matrix = urdf_transform(joint.find('origin'))
                if joint.get('type') != 'fixed':
                    axis = [float(v) for v in joint.find('axis').get('xyz').split()]
                    angle = case['angles'][joint.get('name')]
                    matrix = multiply(matrix, quaternion_transform((math.cos(angle/2), *(v*math.sin(angle/2) for v in axis))))
                world[child] = multiply(world[parent], matrix)
                pairs = [(child, world[child])]
                pairs += [(v.get('name'), multiply(world[child], urdf_transform(v.find('origin'))))
                          for v in links[child].findall('visual')]
                for name, actual in pairs:
                    with self.subTest(pose=case['name'], frame=name):
                        expected = case['matrices'][name]
                        self.assertLess(max(abs(actual[i][j]-expected[i][j]) for i in range(4) for j in range(4)), 2e-7)


if __name__ == '__main__':
    unittest.main()

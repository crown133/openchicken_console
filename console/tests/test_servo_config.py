import copy
import json
from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from host.servo_audit import defaults, compare
from host.servo_config import apply_parameters, write_register
from agent.dxl_wire import crc16, HEADER, take_frame


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.expected = defaults()
        self.fields = {r['id']:dict(r, id_register=r['id'], drive_mode=4, torque=0, hardware_error=0) for r in self.expected}
        self.audit = SimpleNamespace(
            dxl=SimpleNamespace(JOINTS={r['id']:r['name'] for r in self.expected}, serial_port=lambda:nullcontext(99)),
            READS=[(0, 148)],
            read=lambda fd, identity, *args:json.dumps(self.fields[identity]).encode(),
            decode=lambda identity, image:dict(id=identity, fields=json.loads(image)))

    def write(self, audit, fd, identity, key, value):
        self.fields[identity]['drive_mode' if key == 'direction' else key] = value

    def test_differences_only_and_other_direction_bits_preserved(self):
        self.expected[0].update(direction=1, homing_offset=-512, pwm_slope=200)
        with patch('host.servo_config.write_register', side_effect=self.write) as write:
            result = apply_parameters(self.audit, self.expected)
        self.assertEqual(write.call_count, 3)
        self.assertEqual(write.call_args_list[0].args[3:], ('direction', 5))
        self.assertEqual(result['before']['results'][0]['fields']['homing_offset'], 0)
        self.assertTrue(all(w['status']=='success' for w in result['writes']))
        self.assertTrue(all(r['status']=='match' for r in compare(self.expected, result['audit'])))

    def test_matching_values_send_no_writes(self):
        with patch('host.servo_config.write_register') as write:
            result = apply_parameters(self.audit, self.expected)
        write.assert_not_called()
        self.assertEqual(result['writes'], [])

    def test_any_torque_on_prevents_all_writes(self):
        self.expected[0]['pwm_slope'] = 100
        self.fields[33]['torque'] = 1
        with patch('host.servo_config.write_register') as write:
            with self.assertRaisesRegex(ValueError, 'Torque'): apply_parameters(self.audit, self.expected)
        write.assert_not_called()

    def test_invalid_modes_offsets_and_changed_ids(self):
        for key, value in [('operating_mode', 2), ('homing_offset', 1025), ('return_delay', 255), ('direction', 2), ('id', 100)]:
            expected = copy.deepcopy(self.expected);expected[0][key] = value
            with patch('host.servo_config.write_register') as write:
                with self.assertRaises(ValueError): apply_parameters(self.audit, expected)
            write.assert_not_called()

    def test_readback_mismatch_and_timeout_are_not_success(self):
        self.expected[0]['pwm_slope'] = 100
        with patch('host.servo_config.write_register'):
            result = apply_parameters(self.audit, self.expected)
        self.assertEqual(result['writes'][0]['status'], 'failed')
        self.assertEqual(result['writes'][0]['actual'], 255)
        with patch('host.servo_config.write_register', side_effect=TimeoutError('lost response')):
            result = apply_parameters(self.audit, self.expected)
        self.assertEqual(result['writes'][0]['status'], 'unknown')
        self.assertNotIn(10, [r['id'] for r in result['audit']['results']])
        self.assertEqual(compare(self.expected,result['audit'])[0]['status'],'missing')

    def test_write_packet_address_signed_value_and_crc(self):
        audit = SimpleNamespace(dxl=SimpleNamespace(HEADER=HEADER, crc16=crc16))
        for key, value, address, payload in [('homing_offset', -512, 20, (-512).to_bytes(4,'little',signed=True)), ('direction', 5, 10, b'\x05')]:
            packets=[]
            with patch('host.servo_config.termios.tcflush'), patch('host.servo_config.termios.tcdrain'), patch('host.servo_config.time.sleep'), patch('host.servo_config.select.select',return_value=([],[99],[])), patch('host.servo_config.os.write',side_effect=lambda fd,p:packets.append(p) or len(p)):
                write_register(audit,99,10,key,value)
            identity, body = take_frame(bytearray(b''.join(packets)),dict(invalid_lengths=0,crc_errors=0))
            self.assertEqual(identity,10)
            self.assertEqual(body,b'\x03'+address.to_bytes(2,'little')+payload)
        with self.assertRaises(KeyError): write_register(audit,99,10,'torque',1)


if __name__ == '__main__': unittest.main()

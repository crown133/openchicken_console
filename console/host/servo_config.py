"""N03 difference-only configuration, sent over SSH; never enables torque.

Register addresses/ranges: https://emanual.robotis.com/docs/en/dxl/x/xl330-m288/
Uses the installed audit's serial transport and register decoder.
"""
import importlib.util
import os
import select
import struct
import termios
import time

# Operating mode first: a mode change can reset other runtime registers.
WRITABLE = {'operating_mode': (11, 1), 'direction': (10, 1),
            'homing_offset': (20, 4), 'pwm_slope': (62, 1),
            'return_delay': (9, 1), 'shutdown': (63, 1)}


def validate_write_targets(expected, joints):
    if len(expected) != len(joints) or {r['id'] for r in expected} != set(joints):
        raise ValueError('ID changes require separate configuration')
    for row in expected:
        if joints[row['id']] != row['name']:
            raise ValueError('ID changes require separate configuration')
        mode = row['operating_mode']
        limits = {'direction': (0, 1), 'homing_offset': (-1024, 1024) if mode == 3 else (-1044479, 1044479),
                  'pwm_slope': (0, 255), 'return_delay': (0, 254), 'shutdown': (0, 255)}
        if type(mode) is not int or mode not in (0, 1, 3, 4, 5, 16):
            raise ValueError('Invalid operating mode')
        for key, (lo, hi) in limits.items():
            if type(row[key]) is not int or not lo <= row[key] <= hi:
                raise ValueError('Invalid '+key+' for ID '+str(row['id']))


def write_register(audit, fd, identity, key, value):
    address, size = WRITABLE[key]
    body = b'\x03'+struct.pack('<H', address)+value.to_bytes(size, 'little', signed=key == 'homing_offset')
    body = body.replace(b'\xff\xff\xfd', b'\xff\xff\xfd\xfd')
    packet = audit.dxl.HEADER+bytes([identity])+struct.pack('<H', len(body)+2)+body
    packet += struct.pack('<H', audit.dxl.crc16(packet))
    termios.tcflush(fd, termios.TCIFLUSH)
    sent, deadline = 0, time.monotonic()+0.2
    while sent < len(packet):
        if not select.select([], [fd], [], max(0, deadline-time.monotonic()))[1]:
            raise TimeoutError('Serial write timed out')
        count = os.write(fd, packet[sent:])
        if not count: raise OSError('Serial write returned no bytes')
        sent += count
    termios.tcdrain(fd)
    # EEPROM writes need settling time; readback is authoritative, even if ACKs are disabled.
    time.sleep(0.02)


def apply_parameters(audit, expected):
    validate_write_targets(expected, audit.dxl.JOINTS)
    stats = dict.fromkeys(('requests', 'replies', 'crc_errors', 'invalid_lengths', 'timeouts', 'alert_packets'), 0)
    def read(fd, identity):
        image = b''.join(audit.read(fd, identity, address, size, stats) for address, size in audit.READS)
        return audit.decode(identity, image)
    before, after, writes = [], {}, []
    with audit.dxl.serial_port() as fd:
        # Read all joints before the first write, under the same exclusive port ownership.
        for row in expected:
            item = read(fd, row['id'])
            before.append(item)
            if item['fields']['torque'] != 0:
                raise ValueError('Torque is on for ID '+str(row['id']))
        for row, initial in zip(expected, before):
            identity = row['id']
            current = initial
            after[identity] = current
            for key in WRITABLE:
                fields = current['fields']
                actual = fields['drive_mode'] & 1 if key == 'direction' else fields[key]
                if actual == row[key]: continue
                # Change only the direction bit; retain the other Drive Mode bits.
                value = (fields['drive_mode'] & ~1) | row[key] if key == 'direction' else row[key]
                record = dict(id=identity, field=key, before=actual, expected=row[key], actual=None, status='unknown')
                writes.append(record)
                try:
                    if fields['torque'] != 0: raise ValueError('Torque is on')
                    write_register(audit, fd, identity, key, value)
                    current = read(fd, identity)
                    after[identity] = current
                    actual = current['fields']['drive_mode'] & 1 if key == 'direction' else current['fields'][key]
                    record.update(actual=actual, status='success' if actual == row[key] else 'failed')
                    if actual != row[key]: record['error'] = 'Readback differs from requested value'
                except (OSError, ValueError) as error:
                    record['error'] = str(error)
                    after.pop(identity, None)  # Do not present the old snapshot as post-write feedback.
                    break
    return dict(before=dict(results=before, motor_writes_sent=False),
                audit=dict(results=list(after.values()), motor_writes_sent=False), writes=writes)


def configure(script, expected):
    services = check_bus()  # Supplied by servo_audit.REMOTE in the SSH command.
    spec = importlib.util.spec_from_file_location('servo_audit_board', script)
    audit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit)
    result = apply_parameters(audit, expected)
    result.update(script=script, services=services)
    return result

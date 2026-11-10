"""Send a test tone or a 24 kHz mono 16-bit WAV to the robot speaker.

python -m tools.voice_say --robot-config config/observers/openchicken1.host.json --tone 1.5
python -m tools.voice_say --robot-config ... --wav speech-24k.wav
"""
import argparse
import asyncio
import json
import math
from pathlib import Path
import struct
import time
import uuid
import wave

import zmq.asyncio

from host.voice_out import RATE, VoiceLink

CHUNK = RATE // 10  # 100 ms frames


def tone(seconds, volume):
    n = int(RATE * seconds)
    fade = RATE // 50  # 20 ms ramps avoid clicks
    return b''.join(struct.pack('<h', int(32767 * volume * min(1, i / fade, (n - i) / fade) *
                                          math.sin(2 * math.pi * 440 * i / RATE))) for i in range(n))


def read_wav(path):
    with wave.open(str(path)) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (RATE, 1, 2):
            raise SystemExit('WAV must be 24000 Hz mono 16-bit (got %d Hz, %d ch, %d byte)'
                             % (w.getframerate(), w.getnchannels(), w.getsampwidth()))
        return w.readframes(w.getnframes())


async def main(args):
    config = json.loads(args.robot_config.read_text())
    if not config.get('audio_endpoint'):
        raise SystemExit('host config has no audio_endpoint')
    pcm = read_wav(args.wav) if args.wav else tone(args.tone, args.volume)
    context = zmq.asyncio.Context()
    link = VoiceLink(context, config)
    try:
        deadline = time.monotonic() + 3
        while not await link._send(dict(type='probe')):
            if time.monotonic() > deadline:
                raise SystemExit('robot audio endpoint not reachable: ' + config['audio_endpoint'])
            await asyncio.sleep(.05)
        utterance, step = str(uuid.uuid4()), CHUNK * 2
        for offset in range(0, len(pcm), step):
            if not await link.send(utterance, pcm[offset:offset + step], final=offset + step >= len(pcm)):
                raise SystemExit('link dropped while sending')
            await asyncio.sleep(.1)  # roughly real time, like a streaming TTS
        print('sent %.2f s of audio as %s' % (len(pcm) / 2 / RATE, utterance))
    finally:
        link.close()
        context.destroy(linger=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--robot-config', type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--wav', type=Path)
    source.add_argument('--tone', type=float, metavar='SECONDS')
    parser.add_argument('--volume', type=float, default=.2, help='tone amplitude 0..1 (default 0.2)')
    asyncio.run(main(parser.parse_args()))

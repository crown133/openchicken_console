"""Host side of the robot speaker downlink (see agent/voice_out.py)."""
import json

import zmq

RATE = 24000


class VoiceLink:
    def __init__(self, context, config):
        self.robot_id = config['robot_id']
        self.socket = context.socket(zmq.PUSH)
        self.socket.setsockopt(zmq.LINGER, 0)
        self.socket.setsockopt(zmq.SNDHWM, 256)
        # Without a live connection, refuse instead of queueing speech that would play late.
        self.socket.setsockopt(zmq.IMMEDIATE, 1)
        self.socket.curve_publickey = config['public_key'].encode()
        self.socket.curve_secretkey = config['secret_key'].encode()
        self.socket.curve_serverkey = config['peer_public_key'].encode()
        self.socket.connect(config['audio_endpoint'])

    async def _send(self, header, pcm=b''):
        try:
            await self.socket.send_multipart([json.dumps(dict(header, robot_id=self.robot_id)).encode(), pcm],
                                             flags=zmq.NOBLOCK)
            return True
        except zmq.Again:
            return False

    async def send(self, utterance, pcm, final=False):
        """Queue 24 kHz mono S16LE PCM. False means the robot link is down or full."""
        return await self._send(dict(type='chunk', utterance=utterance, final=final), pcm)

    async def stop(self):
        """Cut whatever is playing, e.g. when the user starts speaking."""
        return await self._send(dict(type='stop'))

    def close(self):
        self.socket.close()

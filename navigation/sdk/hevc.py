"""H.265 receive support for the pinned aiortc release."""

from fractions import Fraction

import av
from aiortc import rtcrtpreceiver
from aiortc.codecs import CODECS
from aiortc.rtcrtpparameters import RTCRtcpFeedback

START_CODE = b"\x00\x00\x00\x01"
TIME_BASE = Fraction(1, 90000)


def unpack_hevc(data):
    # RFC 7798, a single-layer stream with no decoding-order numbers.
    if len(data) < 2:
        raise ValueError("H.265 RTP header is truncated")
    nal = (data[0] >> 1) & 63
    if nal < 48:
        return START_CODE + data
    if nal == 48:
        units = []
        offset = 2
        while offset + 2 <= len(data):
            size = int.from_bytes(data[offset:offset + 2], "big")
            offset += 2
            if size < 2 or offset + size > len(data):
                raise ValueError("Invalid H.265 aggregation packet")
            units.extend((START_CODE, data[offset:offset + size]))
            offset += size
        if not units or offset != len(data):
            raise ValueError("Incomplete H.265 aggregation packet")
        return b"".join(units)
    if nal == 49 and len(data) > 3:
        fragment = data[2]
        header = bytes([(data[0] & 129) | ((fragment & 63) << 1), data[1]])
        return (START_CODE + header if fragment & 128 else b"") + data[3:]
    raise ValueError("Unsupported H.265 RTP payload")


class HevcDecoder:
    def __init__(self):
        self.context = av.CodecContext.create("hevc", "r")

    def decode(self, frame):
        packet = av.Packet(frame.data)
        packet.pts = frame.timestamp
        packet.time_base = TIME_BASE
        try:
            return self.context.decode(packet)
        except av.FFmpegError:
            return []


def install_hevc():
    depayload, get_decoder = rtcrtpreceiver.depayload, rtcrtpreceiver.get_decoder

    def decode_payload(codec, data):
        return unpack_hevc(data) if codec.name.upper() == "H265" else depayload(codec, data)

    def decoder_for(codec):
        return HevcDecoder() if codec.name.upper() == "H265" else get_decoder(codec)

    rtcrtpreceiver.depayload = decode_payload
    rtcrtpreceiver.get_decoder = decoder_for
    for codec in CODECS["video"]:
        if codec.mimeType == "video/H265":
            codec.rtcpFeedback = [
                RTCRtcpFeedback(type="nack"), RTCRtcpFeedback(type="nack", parameter="pli"),
                RTCRtcpFeedback(type="goog-remb"),
            ]

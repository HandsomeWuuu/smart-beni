"""BENI pairing, TLS-PSK, SDP and Zenoh session transport."""

import asyncio
import base64
from contextlib import asynccontextmanager, suppress
import ipaddress
import json
from pathlib import Path
import secrets
import ssl
import sys

from aiortc import RTCBundlePolicy, RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aiortc.codecs import CODECS
from aiortc.rtcrtpparameters import RTCRtcpFeedback, RTCRtpCodecCapability, RTCRtpCodecParameters
from aiortc.sdp import SessionDescription
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
import zenoh

PORT = 1024
PSK_IDENTITY = "Beni-SDK-v1"
PSK_INFO = b"Beni LAN TLS 1.3 external PSK v1"
TLS_CIPHER = "TLS_AES_128_GCM_SHA256"
OFFER = "app/sdk/webrtc/offer"
ANSWER = "device/sdk/webrtc/answer"
SESSION = "beni/session"
HEVC_PARAMETERS = {"profile-id": "1", "tier-flag": "0", "level-id": "180", "tx-mode": "SRST"}


class ProtocolError(Exception):
    pass


def decoded_field(credentials, field, length):
    try:
        value = base64.b64decode(credentials[field], validate=True)
    except (KeyError, TypeError, ValueError):
        raise ProtocolError(f"Invalid Base64 in credentials field {field}") from None
    if len(value) != length:
        raise ProtocolError(f"Credentials field {field} must contain {length} bytes")
    return value


def credentials_for(path, ip_override=None):
    try:
        credentials = json.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, ValueError):
        raise ProtocolError("Expected the credentials JSON exported by the Mondo app") from None
    return parse_credentials(credentials, ip_override)


def parse_credentials(credentials, ip_override=None):
    if not isinstance(credentials, dict):
        raise ProtocolError("Expected the credentials JSON object exported by the Mondo app")
    try:
        ip = str(ipaddress.IPv4Address(ip_override or credentials.get("local_ip")))
    except ipaddress.AddressValueError:
        raise ProtocolError("Specify BENI's current IPv4 address with --ip") from None
    private = X25519PrivateKey.from_private_bytes(decoded_field(credentials, "private_key", 32))
    device_public = X25519PublicKey.from_public_bytes(
        decoded_field(credentials, "device_public_key", 32)
    )
    psk = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=decoded_field(credentials, "pair_id", 16),
        info=PSK_INFO,
    ).derive(private.exchange(device_public))
    return ip, psk


def tls_context(psk):
    if not ssl.HAS_PSK:
        raise ProtocolError("This Python build lacks OpenSSL PSK support")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_3
    context.check_hostname = False
    # BENI authenticates with an external PSK. Check that OpenSSL selected it before sending SDP.
    context.verify_mode = ssl.CERT_NONE
    context.set_psk_client_callback(lambda _: (PSK_IDENTITY, psk))
    return context


def make_peer(video_tracks=1):
    if not any(codec.mimeType == "video/H265" for codec in CODECS["video"]):
        CODECS["video"].append(RTCRtpCodecParameters(
            mimeType="video/H265", clockRate=90000, payloadType=120,
            rtcpFeedback=[RTCRtcpFeedback(type="nack"), RTCRtcpFeedback(type="nack", parameter="pli"),
                          RTCRtcpFeedback(type="goog-remb")],
            parameters=HEVC_PARAMETERS.copy(),
        ))
    peer = RTCPeerConnection(RTCConfiguration(iceServers=[], bundlePolicy=RTCBundlePolicy.MAX_BUNDLE))
    for _ in range(video_tracks):
        video = peer.addTransceiver("video", direction="recvonly")
        video.setCodecPreferences([RTCRtpCodecCapability(
            mimeType="video/H265", clockRate=90000, parameters=HEVC_PARAMETERS.copy()
        )])
    return peer


def receive_only_offer(offer):
    description = SessionDescription.parse(offer)
    video = [media for media in description.media if media.kind == "video"]
    if len(video) not in (1, 2) or any(m.direction != "recvonly" for m in video):
        raise ProtocolError("BENI 的 SDP 必须包含只接收的 H.265 视频轨")

    # aiortc 1.14 adds sender stream and SSRC declarations even to a recvonly offer.
    # Keep the populated ICE, DTLS, codec and DataChannel fields on the wire.
    for media in video:
        media.msid = None
        media.ssrc.clear()
        media.ssrc_group.clear()
    description.msid_semantic.clear()
    return str(description)


async def close_stream(writer):
    writer.close()
    with suppress(ConnectionError, OSError, TimeoutError):
        await asyncio.wait_for(writer.wait_closed(), 1)


async def relay_stream(reader, writer):
    while chunk := await reader.read(16384):
        writer.write(chunk)
        await writer.drain()


async def relay_pair(first, second):
    tasks = [asyncio.create_task(first), asyncio.create_task(second)]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@asynccontextmanager
async def zenoh_link(relay):
    """Let upstream Zenoh handle wire framing over a local, single-use byte relay."""
    connection = asyncio.get_running_loop().create_future()

    def accepted(reader, writer):
        if connection.done():
            writer.close()
            return
        connection.set_result((reader, writer))

    server = await asyncio.start_server(accepted, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    config = zenoh.Config.from_json5(json.dumps({
        "mode": "client",
        "connect": {"endpoints": [f"tcp/127.0.0.1:{port}"], "timeout_ms": 5000},
        "listen": {"endpoints": []},
        "scouting": {"multicast": {"enabled": False}, "gossip": {"enabled": False}},
        "transport": {"shared_memory": {"enabled": False}},
    }))

    async def run_relay():
        reader, writer = await connection
        server.close()
        try:
            await relay(reader, writer)
        finally:
            await close_stream(writer)

    relay_task = asyncio.create_task(run_relay())
    session = None
    try:
        session = await asyncio.to_thread(zenoh.open, config)
        yield session
    finally:
        server.close()
        try:
            if session is not None:
                await asyncio.to_thread(session.close)
        finally:
            relay_task.cancel()
            await asyncio.gather(relay_task, return_exceptions=True)
            if connection.done() and not connection.cancelled():
                await close_stream(connection.result()[1])
            await server.wait_closed()


@asynccontextmanager
async def subscribe(session, key):
    events = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def callback(sample):
        loop.call_soon_threadsafe(events.put_nowait, sample.payload.to_bytes())

    subscriber = await asyncio.to_thread(session.declare_subscriber, key, callback)
    try:
        yield events
    finally:
        await asyncio.to_thread(subscriber.undeclare)


def terminal_progress(message, phase=None):
    print(message, file=sys.stderr)


async def exchange_sdp(ip, psk, offer, progress=terminal_progress):
    progress("正在连接 TCP 1024 并验证配对凭据…", "tls")
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(ip, PORT, ssl=tls_context(psk), server_hostname=""), 8
    )
    clock = asyncio.get_running_loop().time
    offer_payload = offer.encode("utf-8")
    offer_at = None
    offer_wire_at = None
    remote_end = None
    tx_since_submit = 0
    rx_since_submit = 0

    def signaling_bytes():
        return f"提交后 TLS 信令写入 {tx_since_submit} 字节，收到 {rx_since_submit} 字节"
    try:
        tls = writer.get_extra_info("ssl_object")
        if not tls.session_reused or tls.cipher()[0] != TLS_CIPHER:
            raise ProtocolError("BENI did not select the required TLS 1.3 external PSK and cipher")
        progress("TLS 配对成功，正在建立 Zenoh 信令…", "signaling")

        async def send_signaling(local_reader):
            nonlocal offer_wire_at, tx_since_submit
            tail = b""
            while chunk := await local_reader.read(16384):
                writer.write(chunk)
                if offer_at is not None:
                    tx_since_submit += len(chunk)
                if offer_at is not None and offer_wire_at is None:
                    window = tail + chunk
                    if offer_payload in window:
                        offer_wire_at = clock()
                        progress(f"已将 SDP offer 写入 TLS 信令（{len(offer_payload)} 字节）")
                    else:
                        tail = window[-(len(offer_payload) - 1):]
                await writer.drain()

        async def receive_signaling(local_writer):
            nonlocal remote_end, rx_since_submit
            while True:
                try:
                    chunk = await reader.read(16384)
                except OSError as exc:
                    reason = f"读到信令连接错误 {type(exc).__name__}"
                    break
                if not chunk:
                    reason = "读到对端关闭 TCP 信令"
                    break
                if offer_at is not None:
                    rx_since_submit += len(chunk)
                local_writer.write(chunk)
                await local_writer.drain()
            if offer_wire_at is not None:
                when = f"SDP offer 写入 TLS 后 {clock() - offer_wire_at:.3f} 秒"
            elif offer_at is not None:
                when = f"提交 SDP offer 后 {clock() - offer_at:.3f} 秒，尚未确认写入 TLS"
            else:
                when = "提交 SDP offer 前"
            remote_end = f"{when}，{reason}"
            detail = f"。{signaling_bytes()}" if offer_at is not None else ""
            progress(remote_end + detail)

        async def relay(local_reader, local_writer):
            await relay_pair(send_signaling(local_reader), receive_signaling(local_writer))

        async with zenoh_link(relay) as session, subscribe(session, ANSWER) as answers:
            description = SessionDescription.parse(offer)
            candidate_ips = {candidate.ip for media in description.media for candidate in media.ice_candidates}
            route_ip = writer.get_extra_info("sockname")[0]
            route_match = "包含当前 LAN 路由" if route_ip in candidate_ips else "缺少当前 LAN 路由地址"
            progress(f"Zenoh 信令已建立，候选地址 {len(candidate_ips)} 个（{route_match}）", "offer")
            offer_at = clock()
            await asyncio.to_thread(
                session.put, OFFER, offer_payload, encoding=zenoh.Encoding.APPLICATION_OCTET_STREAM
            )
            progress("Zenoh 信令已建立，已提交 SDP offer，等待设备应答…", "offer")
            try:
                answer = (await asyncio.wait_for(answers.get(), 10)).decode("utf-8")
            except TimeoutError:
                detail = remote_end or "等待的 10 秒内未读到对端关闭信令"
                marker = "。未观测到连续完整的 offer 字节串" if offer_wire_at is None else ""
                raise ProtocolError(f"未收到 {ANSWER}。{detail}。{signaling_bytes()}{marker}") from None
            if offer_wire_at is None:
                progress(f"收到 SDP answer。{signaling_bytes()}。offer 未以连续字节串出现")
            return answer
    finally:
        await close_stream(writer)


class DataChannelStream:
    def __init__(self, channel):
        self.channel = channel
        self.opened = asyncio.Event()
        self.closed = asyncio.Event()
        self.incoming = asyncio.Queue()
        channel.on("open", self.opened.set)
        channel.on("close", self.close)
        channel.on("message", self.receive)

    def close(self):
        self.closed.set()
        self.incoming.put_nowait(None)

    def receive(self, payload):
        if isinstance(payload, bytes) and payload:
            self.incoming.put_nowait(payload)

    async def relay(self, reader, writer):
        async def send():
            while chunk := await reader.read(16384):
                self.channel.send(chunk)

        async def receive():
            while (chunk := await self.incoming.get()) is not None:
                writer.write(chunk)
                await writer.drain()

        await relay_pair(send(), receive())


@asynccontextmanager
async def open_robot(ip, psk, progress=terminal_progress, on_track=None, *, stereo=False, on_video=None):
    peer = make_peer(2 if stereo else 1)
    try:
        if on_track is not None:
            peer.on("track", on_track)
        stream = DataChannelStream(peer.createDataChannel("beni", ordered=True))
        offer = await peer.createOffer()
        await peer.setLocalDescription(offer)
        receive_offer = receive_only_offer(peer.localDescription.sdp)
        try:
            answer = await exchange_sdp(ip, psk, receive_offer, progress)
        except Exception as exc:
            raise ProtocolError(f"配对或 SDP 交换失败 ({type(exc).__name__}: {exc})") from None
        progress("已收到 SDP answer，正在建立 DataChannel…", "webrtc")
        await peer.setRemoteDescription(RTCSessionDescription(sdp=answer, type="answer"))
        if on_video is not None:
            media_by_mid = {m.rtp.muxId: m for m in SessionDescription.parse(answer).media if m.kind == "video"}
            directions = [f"{m.rtp.muxId}: {m.direction or 'sendrecv'}" + ("（拒绝）" if not m.port else "") for m in media_by_mid.values()]
            progress("设备协商的视频轨 " + " / ".join(directions))
            for index, transceiver in enumerate(peer.getTransceivers()):
                media = media_by_mid.get(transceiver.mid)
                track = transceiver.receiver.track
                if media and media.port and media.direction in (None, "sendonly", "sendrecv") and track:
                    on_video(track, "main" if index == 0 else "stereo")
        try:
            await asyncio.wait_for(stream.opened.wait(), 15)
        except TimeoutError:
            raise ProtocolError(f"WebRTC DataChannel 未打开 (ICE={peer.iceConnectionState})") from None
        progress("DataChannel 已打开，正在建立 Zenoh 业务会话…", "session")
        async with zenoh_link(stream.relay) as session, subscribe(session, SESSION) as ids:
            try:
                session_notice = await asyncio.wait_for(ids.get(), 8)
            except TimeoutError:
                raise ProtocolError("没有收到 beni/session 会话通知") from None
            if len(session_notice) != 17 or session_notice[-1] != 0:
                raise ProtocolError("BENI 返回了无法识别的会话通知")
            yield session, session_notice[:16], stream.closed
    finally:
        await peer.close()

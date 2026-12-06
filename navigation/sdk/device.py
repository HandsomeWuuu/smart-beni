"""Standalone BENI connection, main camera and navigation controls."""
import asyncio
from collections import deque
from contextlib import suppress
import io
from ipaddress import IPv4Address
import secrets
import time

from aiortc.mediastreams import MediaStreamError
from google.protobuf.message import DecodeError
import zenoh

from .protocol import decode, encode
from .transport import ProtocolError, open_robot

ROBOT = "device/status/robot/status"
SCHEDULER = "device/status/scheduler/status"
JOYSTICK = "app/cmd/rc/joystick"
PREVIEW = "app/cmd/vt/sdk_preview_req"
PREVIEW_REPLY = "device/cmd/vt/sdk_preview_rsp"
FRAME_TIMEOUT = 2.0
JOYSTICK_FIELDS = {
    "forward": (0, 2000, 1000), "turn": (11, 2000, 1000), "gimbal": (22, 2000, 1000),
    "pitch": (33, 62, 31), "roll": (39, 63, 31), "height": (45, 31, 15),
    "speed": (54, 2, 0),
    "navigation": (56, 2, 0), "pause": (58, 1, 0), "lock": (59, 1, 0),
    "pitch_stick": (60, 1, 0), "third_person": (61, 1, 0),
    "no_liveview": (63, 1, 0),
}
DRIVE_FIELDS = ("forward", "turn", "gimbal", "pitch", "roll", "height", "speed", "navigation",
                "pitch_stick", "third_person", "no_liveview")
FOLD_TIMEOUT = 5.0


def make_jpeg(frame):
    output = io.BytesIO()
    frame.to_image().save(output, format="JPEG", quality=90)
    return output.getvalue()


class Robot:
    def __init__(self):
        self.ip = ""
        self.profile = None
        self.joystick_lock = asyncio.Lock()
        self.preview_lock = asyncio.Lock()
        self.connection = self.session = self.motion_task = self.fold_task = None
        self.track_task = self.preview_task = None
        self.preview = False
        self.frame = None
        self.frame_at = 0.0
        self.camera_issue = ""
        self.preview_reply = None
        self.session_id = b""
        self.control_session = secrets.token_hex(12)
        self.mode = "offline"
        self.stage = "等待连接"
        self.link_error = False
        self.phase = None
        self.latest = {}
        self.sequence = secrets.randbits(30)
        self.deadline = 0
        self.motion = {}
        self.motion_flags = {}
        self.gesture = None
        self.stopped_gestures = deque(maxlen=32)

    def snapshot(self):
        return {"ip": self.ip, "mode": self.mode, "stage": self.stage, "latest": self.latest,
                "linkError": self.link_error, "canReconnect": self.profile is not None,
                "driveIssue": self.drive_issue(), "frame": self.frame_available,
                "preview": self.preview, "cameraIssue": self.camera_issue, "phase": self.phase}

    def progress(self, stage, phase=None):
        self.stage = stage
        if phase:
            self.phase = phase

    def data(self, key):
        return self.latest.get(key, {}).get("data", {})

    async def stop_motion(self):
        self.deadline = 0
        tasks = [t for t in (self.fold_task, self.motion_task) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.fold_task = self.motion_task = None

    async def disconnect(self):
        await self.stop_motion()
        if self.connection is not None:
            self.connection.cancel()
            await asyncio.gather(self.connection, return_exceptions=True)
            self.connection = None
        self.mode = "offline"
        self.stage = "等待连接"
        self.phase = None
        self.link_error = False

    async def connect(self, ip, psk):
        await self.disconnect()
        self.ip, self.profile = ip, (ip, psk)
        self.mode = "connecting"
        self.progress("开始连接 BENI")
        self.connection = asyncio.create_task(self.live(ip, psk))

    async def reconnect(self, ip):
        if self.profile is None:
            raise ProtocolError("请先选择凭据 JSON")
        saved_ip, psk = self.profile
        await self.connect(str(IPv4Address(ip or saved_ip)), psk)

    async def live(self, ip, psk):
        loop = asyncio.get_running_loop()
        generation = self.control_session
        try:
            async with open_robot(ip, psk, self.progress, on_track=self.on_track) as (session, sid, closed):

                def inbound(sample):
                    loop.call_soon_threadsafe(self.receive, generation, str(sample.key_expr), sample.payload.to_bytes())

                listeners = []
                try:
                    for topic in (ROBOT, SCHEDULER, PREVIEW_REPLY):
                        listeners.append(await asyncio.to_thread(session.declare_subscriber, topic, inbound))
                    self.session, self.session_id = session, sid
                    self.mode = "live"
                    self.progress("已连接 BENI", "ready")
                    self.preview_task = asyncio.create_task(self.start_preview())
                    await closed.wait()
                    self.progress("BENI 已断开连接")
                finally:
                    self.session = None
                    for listener in listeners:
                        await asyncio.to_thread(listener.undeclare)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.link_error = True
            self.progress(f"连接失败 · {exc}")
        finally:
            self.mode = "offline"
            self.control_session = secrets.token_hex(12)
            await self.stop_motion()
            tasks = [task for task in (self.preview_task, self.track_task) if task is not None]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.track_task = self.preview_task = None
            self.preview = False
            self.frame = None
            self.frame_at = 0.0
            self.camera_issue = ""
            self.session_id = b""
            self.latest.clear()
            self.motion_flags.clear()
            self.motion.clear()
            self.stopped_gestures.clear()
            self.gesture = None

    def on_track(self, track):
        if track.kind == "video":
            self.track_task = asyncio.create_task(self.read_frames(track))

    async def read_frames(self, track):
        last = 0.0
        try:
            while True:
                frame = await track.recv()
                now = time.monotonic()
                if self.preview and now - last >= .1:
                    self.frame = await asyncio.to_thread(make_jpeg, frame)
                    self.frame_at = time.monotonic()
                    self.camera_issue = ""
                    last = now
        except MediaStreamError:
            self.camera_issue = "BENI 主摄视频流已结束"
        except Exception as exc:
            self.camera_issue = f"主摄解码失败 · {type(exc).__name__}"

    @property
    def frame_available(self):
        return self.frame is not None and time.monotonic() - self.frame_at < FRAME_TIMEOUT

    def camera_frame(self):
        if self.mode != "live":
            raise ProtocolError("BENI 控制连接已断开")
        if not self.frame_available:
            raise ProtocolError(self.camera_issue or (
                "BENI 在线，主摄超过 2 秒没有新画面" if self.frame is not None
                else "BENI 在线，尚未收到主摄画面"))
        return self.frame

    async def camera(self):
        async with self.preview_lock:
            if self.mode != "live":
                raise ProtocolError("请先连接 BENI")
            if self.frame_available:
                return
            self.camera_issue = ""
            self.sequence = self.sequence % (2**32 - 1) + 1
            sequence = self.sequence
            reply = asyncio.get_running_loop().create_future()
            self.preview_reply = sequence, reply
            try:
                payload = encode(PREVIEW, sequence, {
                    "version":1, "operation":1, "enabled":1, "session_id":self.session_id,
                })
                await self.put(PREVIEW, payload)
                try:
                    data = await asyncio.wait_for(reply, 3)
                except TimeoutError:
                    raise ProtocolError("BENI 在线，未收到主摄开启回执") from None
            finally:
                self.preview_reply = None
            code = data.get("ret_code", 0)
            if code or not data.get("stream_mask", data.get("enabled", 0)) & 1:
                raise ProtocolError(f"BENI 未确认主摄预览（回执 {code}）")
            for _ in range(20):
                if self.frame_available:
                    return
                if self.mode != "live" or self.camera_issue:
                    break
                await asyncio.sleep(.2)
            self.camera_frame()

    async def start_preview(self):
        try:
            await self.camera()
        except (ProtocolError, zenoh.ZError) as exc:
            self.camera_issue = str(exc)

    def receive(self, generation, key, payload):
        if generation != self.control_session:
            return
        try:
            sequence, data = decode(key, payload)
        except (ValueError, TypeError, DecodeError):
            return
        self.latest[key] = {"data": data, "time": time.time()}
        if key == PREVIEW_REPLY and self.preview_reply is not None:
            wanted, reply = self.preview_reply
            if sequence == wanted and not reply.done():
                if not data.get("ret_code", 0):
                    self.preview = bool(data.get("stream_mask", data.get("enabled", 0)) & 1)
                reply.set_result(data)
        if key == SCHEDULER:
            for flag, field in (("pause", "is_paused"), ("lock", "is_locked")):
                if flag in self.motion_flags and self.motion_flags[flag] == data.get(field):
                    del self.motion_flags[flag]

    def drive_issue(self):
        if self.mode != "live":
            return "等待建立真机会话"
        scheduler, body = self.data(SCHEDULER), self.data(ROBOT)
        if not scheduler or not body:
            return "等待机身和调度回馈"
        if self.mode == "live" and time.time() - min(self.latest[SCHEDULER]["time"], self.latest[ROBOT]["time"]) > 2:
            return "机身或调度回馈已过期"
        if scheduler.get("current_mode") != 1 or scheduler.get("sub_mode", 0) not in (0, 1):
            return "请先切换到相机手动或聚焦任务"
        if scheduler.get("is_paused") or self.motion_flags.get("pause"):
            return "运动已暂停"
        if self.folding or scheduler.get("is_locked") or self.motion_flags.get("lock") or body.get("robot_state") != 3:
            return "等待机身起身并进入活动状态"
        if scheduler.get("ego_active"):
            return "设备自主互动正在接管"
        if body.get("abnormal_flags"):
            return "机身回报异常，请检查 HMS 故障"
        return None

    def require_manual(self):
        if issue := self.drive_issue():
            raise ProtocolError(issue)

    @property
    def folding(self):
        return self.fold_task is not None and not self.fold_task.done()

    async def posture_frame(self, current, **overrides):
        await self.joystick({
            **self.motion, "forward": 1000, "turn": 1000, "gimbal": 1000,
            "pause": current.get("is_paused", 0), "lock": current.get("is_locked", 0),
            **(self.motion_flags | overrides),
        })

    async def joystick(self, requested):
        number = 0
        for name, (shift, limit, default) in JOYSTICK_FIELDS.items():
            value = int(requested.get(name, default))
            if not 0 <= value <= limit:
                raise ValueError(f"{name} 超出 0–{limit}")
            number |= value << shift
        self.sequence = self.sequence % (2**32 - 1) + 1
        await self.put(JOYSTICK, encode(JOYSTICK, self.sequence, {"joystick": str(number)}))

    async def put(self, topic, payload):
        if self.mode != "live" or self.session is None:
            raise ProtocolError("BENI 控制连接已断开")
        await asyncio.to_thread(self.session.put, topic, payload,
                                encoding=zenoh.Encoding.APPLICATION_PROTOBUF, attachment=self.session_id)

    async def set_posture(self, standing):
        async with self.joystick_lock:
            current = self.data(SCHEDULER)
            if not current:
                raise ProtocolError("等待调度回馈，以便保留设备的当前暂停和收纳状态")
            self.stopped_gestures.append(self.gesture)
            self.deadline = 0
            if standing and self.folding:
                self.fold_task.cancel()
                self.fold_task = None
            self.motion_flags["lock"] = int(not standing)
            started = time.time()
            await self.posture_frame(current)
            if not standing and not self.folding:
                self.fold_task = asyncio.create_task(self.finish_fold(started))

    async def finish_fold(self, started):
        deadline = time.monotonic() + FOLD_TIMEOUT
        try:
            while time.monotonic() < deadline:
                await asyncio.sleep(0.02)
                async with self.joystick_lock:
                    if self.mode != "live":
                        return
                    current = self.data(SCHEDULER)
                    body = self.data(ROBOT)
                    if (current.get("is_locked") == 1 and body.get("robot_state") == 0
                            and min(self.latest[SCHEDULER]["time"], self.latest[ROBOT]["time"]) >= started):
                        self.stage = "收纳完成"
                        return
                    if time.monotonic() >= deadline:
                        break
                    await self.posture_frame(current, lock=1)
            self.stage = "收纳超时，未收到机身释放回馈"
        except (ProtocolError, ValueError, zenoh.ZError) as exc:
            self.stage = f"收纳发送中断 · {exc}"
        finally:
            if self.fold_task is asyncio.current_task():
                self.motion_flags.pop("lock", None)

    def hold(self, values, active, gesture):
        if not active:
            self.stopped_gestures.append(gesture)
            if self.gesture == gesture:
                self.deadline = 0
            return
        if gesture in self.stopped_gestures:
            return
        self.require_manual()
        self.gesture = gesture
        self.motion = {key: value for key, value in values.items() if key in DRIVE_FIELDS}
        self.deadline = time.monotonic() + 0.35
        if self.motion_task is None or self.motion_task.done():
            self.motion_task = asyncio.create_task(self.drive_loop())

    async def drive_loop(self):
        try:
            while time.monotonic() < self.deadline:
                async with self.joystick_lock:
                    self.require_manual()
                    if time.monotonic() >= self.deadline:
                        break
                    await self.joystick(self.motion)
                await asyncio.sleep(0.02)
        except (ValueError, ProtocolError, zenoh.ZError) as exc:
            self.stage = str(exc)
        finally:
            self.motion = {**self.motion, "forward": 1000, "turn": 1000, "gimbal": 1000}
            if self.mode == "live":
                async with self.joystick_lock:
                    current = self.data(SCHEDULER)
                    with suppress(ProtocolError, ValueError, zenoh.ZError):
                        if self.folding:
                            await self.posture_frame(current, lock=1)
                        else:
                            await self.posture_frame(current)


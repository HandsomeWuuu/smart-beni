"""Optional local recording of the BENI camera during a navigation task."""
import asyncio
from contextlib import suppress
from datetime import datetime
import shutil
import time
from zoneinfo import ZoneInfo

from sdk.transport import ProtocolError

FPS = 8


class CameraRecording:
    def __init__(self, beni, directory, run_id):
        timestamp = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y%m%d-%H%M%S")
        self.beni = beni
        self.output = directory / f"beni-{timestamp}-{run_id[:8]}.mp4"
        self.partial = directory / f".{self.output.stem}.partial.mp4"
        self.process = None
        self.task = None
        self.started = None
        self.started_at = None

    async def start(self):
        encoder = shutil.which("ffmpeg")
        if not encoder:
            raise ValueError("本机未找到 FFmpeg")
        frame = self.beni.frame()
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.process = await asyncio.create_subprocess_exec(
            encoder, "-nostdin", "-v", "error", "-f", "image2pipe", "-framerate", str(FPS),
            "-c:v", "mjpeg", "-i", "pipe:0", "-an", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(self.partial),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        self.started_at = time.time()
        self.started = time.monotonic()
        self.process.stdin.write(frame)
        self.task = asyncio.create_task(self.capture(frame))

    async def capture(self, previous):
        written = 1
        while True:
            await asyncio.sleep(max(0, self.started + written/FPS - time.monotonic()))
            try:
                frame = self.beni.frame()
            except ProtocolError:
                frame = previous
            frame_count = int((time.monotonic()-self.started)*FPS) + 1
            while written < frame_count-1:
                self.process.stdin.write(previous)
                written += 1
            self.process.stdin.write(frame)
            written += 1
            await self.process.stdin.drain()
            previous = frame

    async def finish(self):
        try:
            if self.task:
                self.task.cancel()
                with suppress(asyncio.CancelledError, BrokenPipeError, ConnectionResetError):
                    await self.task
            self.process.stdin.close()
            try:
                code = await asyncio.wait_for(self.process.wait(), 8)
            except asyncio.TimeoutError:
                with suppress(ProcessLookupError):
                    self.process.kill()
                await self.process.wait()
                raise ValueError("录制保存超时") from None
            if code != 0 or not self.partial.is_file():
                raise ValueError("FFmpeg 未生成可播放的视频")
            self.partial.replace(self.output)
            return self.output
        finally:
            self.partial.unlink(missing_ok=True)

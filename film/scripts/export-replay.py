"""Composite the original-speed videos into the rendered V2 graphic layers."""
import argparse
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FOOTAGE = ROOT / "public" / "footage"


def write_mask(path, width, height, radius=14):
    pixels = bytearray(b"\xff" * (width * height))
    for y in range(height - radius, height):
        dy = y + .5 - (height - radius)
        for x in range(radius):
            dx = radius - x - .5
            pixel = round(255 * min(1, max(0, radius + .5 - math.hypot(dx, dy))))
            pixels[y * width + x] = pixel
            pixels[(y + 1) * width - x - 1] = pixel
    path.write_bytes(f"P5\n{width} {height}\n255\n".encode() + pixels)


def hold_at_landmarks(filters, stream, holds, fps):
    sources = [f"field-source{i}" for i in range(len(holds) + 1)]
    clips = [f"field-part{i}" for i in range(len(sources))]
    filters.append(f"[{stream}]split={len(sources)}" + "".join(f"[{source}]" for source in sources))
    begin = 0
    for source, clip, hold in zip(sources, clips, holds):
        end = hold["sourceFrame"]
        filters.append(
            f"[{source}]trim=start_frame={begin}:end_frame={end},setpts=PTS-STARTPTS,"
            f"tpad=stop_mode=clone:stop={hold['frames']}[{clip}]"
        )
        begin = end
    filters.append(f"[{sources[-1]}]trim=start_frame={begin},setpts=PTS-STARTPTS[{clips[-1]}]")
    filters.append("".join(f"[{clip}]" for clip in clips) + f"concat=n={len(clips)}:v=1:a=0,fps={fps}[field-aligned]")
    return "field-aligned"


def guide_chapters(timeline, path):
    shots = {shot["id"]: shot["startFrame"] / timeline["fps"] for shot in timeline["shots"]}
    cues = json.loads((ROOT / "replay-guide.json").read_text())
    chapters = [(0, "Smart Beni · Agent 与 LightNav-0.5"), (shots["full-replay"], "完整回放 · 主摄输入")]
    chapters.extend((shots["full-replay"] + cue["start"], cue["label"]) for cue in cues[1:])
    chapters.append((shots["close"], "Beni 自由探索导航"))
    ends = [t for t, _ in chapters[1:]] + [timeline["durationSeconds"]]
    data = [";FFMETADATA1"]
    for (start, title), end in zip(chapters, ends):
        data.extend(("[CHAPTER]", "TIMEBASE=1/1000", f"START={round(start*1000)}",
                     f"END={round(end*1000)}", "title=" + title))
    path.write_text("\n".join(data) + "\n", encoding="utf-8")


def composite(layers, output, *, separate=False, aligned=False, guided=False):
    aligned = aligned or guided
    suffix = "-v4" if aligned else "-v3" if separate else "-v2"
    timeline = json.loads((ROOT / f"timeline{suffix}.json").read_text())
    if guided:
        suffix = "-v5"
    fps = timeline["fps"]
    shots = {shot["id"]: shot for shot in timeline["shots"]}
    layout = [
        ("onboard.mp4", 866, 650, 174, 218, "full-main"),
        ("field.mp4", 474, 842, 1214, 138, "full-field"),
    ] if separate else [
        ("onboard.mp4", 758, 566, 48, 218, "full-replay"),
        ("field.mp4", 372, 662, 832, 218, "full-replay"),
    ]
    with TemporaryDirectory() as temp:
        command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(layers)]
        command.extend(part for name, *_ in layout for part in ("-i", str(FOOTAGE / name)))
        command.extend(("-i", str(FOOTAGE / f"soundtrack{suffix}.wav")))
        filters = []
        for i, (_, width, height, x, y, shot_id) in enumerate(layout, 1):
            first, last = shots[shot_id]["startFrame"], shots[shot_id]["endFrame"]
            run_time = (last - first) / fps
            visible = f"between(t,{(first - .5) / fps:.6f},{(last - .5) / fps:.6f})"
            mask = Path(temp) / f"mask-{i}.pgm"
            write_mask(mask, width, height)
            command.extend(("-loop", "1", "-framerate", str(fps), "-i", str(mask)))
            source = f"scaled{i}"
            filters.append(f"[{i}:v]fps={fps},scale={width}:{height}:flags=lanczos,setsar=1,format=yuv420p[{source}]")
            if aligned and i == 2:
                source = hold_at_landmarks(filters, source, timeline["alignment"]["holds"], fps)
                first += timeline["alignment"]["delayFrames"]
            filters.append(f"[{source}]tpad=stop_mode=clone:stop_duration={run_time},trim=end_frame={last-first}[clip{i}]")
            filters.append(f"[clip{i}][{i+3}:v]alphamerge=shortest=1,setpts=PTS+{first}[video{i}]")
            background = "0:v" if i == 1 else f"mix{i-1}"
            filters.append(
                f"[{background}][video{i}]overlay={x}:{y}:eof_action=pass:repeatlast=0:"
                f"enable='{visible}'[mix{i}]"
            )
        if guided:
            chapters = Path(temp) / "chapters.ffmetadata"
            guide_chapters(timeline, chapters)
            command.extend(("-f", "ffmetadata", "-i", str(chapters),
                            "-map_chapters", str(2 + 2 * len(layout))))
        subprocess.run(command + [
            "-filter_complex_threads", "3", "-filter_complex", ";".join(filters),
            "-map", "[mix2]", "-map", "3:a:0", "-t", str(timeline["durationSeconds"]),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output),
        ], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layers", type=Path)
    parser.add_argument("output", type=Path)
    versions = parser.add_mutually_exclusive_group()
    versions.add_argument("--separate", action="store_true")
    versions.add_argument("--aligned", action="store_true")
    versions.add_argument("--guided", action="store_true")
    options = parser.parse_args()
    composite(options.layers, options.output, separate=options.separate, aligned=options.aligned, guided=options.guided)

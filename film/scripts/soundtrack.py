"""Generate the original pulse bed and fit local Mandarin narration to the eight shots."""
from array import array
import argparse
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import wave

ROOT = Path(__file__).resolve().parents[1]
SHORT_LINES = [
    "一句话，让 Beni 开始探索。", "比如，找到茶水间，在门前停下。",
    "智能体把总目标拆成导航指令。", "LightNav 读取主摄，预测局部轨迹。",
    "导航台把轨迹转成前进和转向。", "执行一段，再看新画面，继续下一轮。",
    "每一轮的画面、轨迹和执行回报，都能回看。", "Beni，自由探索导航。",
]
FULL_LINES = [
    "一句话，让班尼开始探索。", "比如，找到茶水间，在门前停下。",
    "智能体把总目标拆成导航指令。", "LightNav 读取主摄，预测局部轨迹。",
    "导航台把轨迹转成前进和转向。", "每一轮的画面、轨迹和回报，都能回看。",
    "现在看完整回放。两路录像都用原速播放。右侧是这趟班尼主摄任务的轨迹和动作指令。",
    "班尼，自由探索导航。",
]
SEPARATE_LINES = [
    *FULL_LINES[:6],
    "现在看主摄完整回放。右侧显示班尼这趟任务的轨迹和动作指令。",
    "接下来是现场第三视角，完整原速播放。",
    FULL_LINES[-1],
]
ALIGNED_LINES = [
    *FULL_LINES[:6],
    "两路录像按共同路标对齐，行驶画面保留原速。右侧显示班尼的轨迹、动作和执行回报。",
    FULL_LINES[-1],
]
SAMPLE_RATE = 24000


def make_bed(path, duration, replay):
    beat_seconds = 60 / 96
    bass = [55, 55, 65.406, 49]
    notes = [220, 261.626, 329.628, 293.665, 261.626, 329.628, 392, 329.628]
    samples = array("h")
    for sample in range(round(SAMPLE_RATE * duration)):
        t = sample / SAMPLE_RATE
        position = t / beat_seconds
        beat = int(position)
        beat_t = (position - beat) * beat_seconds
        deep_frequency = bass[(beat // 4) % len(bass)]
        bass_note = math.sin(math.tau * deep_frequency * t) * math.exp(-4 * beat_t) * .22
        pluck = math.sin(math.tau * notes[beat % len(notes)] * beat_t) * math.exp(-12 * beat_t) * .10
        onset = min(1, beat_t / .018)
        fade = min(1, t / .55, (duration - t) / .8)
        level = .62 if replay and replay[0] < t < replay[1] else 1
        samples.append(round((bass_note * min(1, beat_t / .15) + pluck * onset) * fade * level * 32767))
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        audio.writeframes(samples.tobytes())


def duration(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                          "-of", "csv=p=0", str(path)], text=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    versions = parser.add_mutually_exclusive_group()
    versions.add_argument("--full", action="store_true")
    versions.add_argument("--separate", action="store_true")
    versions.add_argument("--aligned", action="store_true")
    versions.add_argument("--guided", action="store_true")
    args = parser.parse_args()
    guided = args.guided
    aligned = args.aligned or guided
    suffix = "-v4" if aligned else "-v3" if args.separate else "-v2" if args.full else ""
    timeline = json.loads((ROOT/f"timeline{suffix}.json").read_text())
    beats, fps = timeline["shots"], timeline["fps"]
    lines = ALIGNED_LINES if aligned else SEPARATE_LINES if args.separate else FULL_LINES if args.full else SHORT_LINES
    replay_beats = [beat for beat in beats if beat["id"].startswith("full-")]
    replay = (replay_beats[0]["startFrame"]/fps, replay_beats[-1]["endFrame"]/fps) if replay_beats else None
    if guided:
        suffix = "-v5"
    with TemporaryDirectory() as folder:
        temp = Path(folder)
        bed = temp/"bed.wav"
        make_bed(bed, timeline["durationSeconds"], replay)
        args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(bed)]
        filters = []
        if len(lines) != len(beats):
            raise ValueError("旁白与分镜数量不一致")
        narration = []
        for line, beat in zip(lines, beats):
            if guided and beat["id"] == "hook":
                narration.append(("扔掉你的遥控器和人物跟随，让班尼自主探索！",
                                  beat["startFrame"]/fps+.26, beats[1]["endFrame"]/fps-.15))
                continue
            if guided and beat["id"] == "intent":
                continue
            if guided and beat["id"] == "full-replay":
                for cue in json.loads((ROOT/"replay-guide.json").read_text()):
                    narration.append((cue["voice"], replay[0]+cue["start"]+.16, replay[0]+cue["end"]-.16))
            else:
                if guided and beat["id"] == "trajectory":
                    line = "导航模型读取主摄，预测局部轨迹。"
                narration.append((line, beat["startFrame"]/fps+.26, beat["endFrame"]/fps-.15))
        for i, (line, start, end) in enumerate(narration, 1):
            file = temp/f"{i}.aiff"
            subprocess.run(["say", "-v", "Tingting", "-r", "190", "-o", str(file), line], check=True)
            if duration(file) < .2:
                raise RuntimeError(f"语音生成失败 · {i}")
            args.extend(["-i", str(file)])
            speed = max(1, duration(file)/(end-start))
            filters.append(f"[{i}:a]atempo={speed:.3f},adelay={round(start*1000)},volume=1.2[v{i}]")
        inputs = "[0:a]"+"".join(f"[v{i}]" for i in range(1,len(narration)+1))
        filters.append(f"{inputs}amix=inputs={len(narration)+1}:normalize=0:duration=first,alimiter=limit=0.92[out]")
        subprocess.run(args+["-filter_complex",";".join(filters),"-map","[out]","-ar","48000",
                             str(ROOT/"public"/"footage"/f"soundtrack{suffix}.wav")], check=True)


if __name__ == "__main__":
    main()

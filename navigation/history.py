"""Local, per-run archives of the navigation trace and its camera frames."""
import base64
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time

RUN_ID = re.compile(r"[a-f0-9]{32}")
VIDEO_TYPES = {".mp4":"video/mp4", ".mov":"video/quicktime", ".webm":"video/webm"}


class RunHistory:
    def __init__(self, directory):
        self.directory = Path(directory)

    def save(self, trace, mission):
        run_id = trace["id"]
        if not run_id or not RUN_ID.fullmatch(run_id):
            return
        destination = self.directory / run_id
        if destination.exists():
            return
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        rounds = list(trace["rounds"].values())
        started = trace.get("started") or (rounds[0]["time"] if rounds else time.time())
        summary = {key:mission.get(key) for key in ("goal","planner","mode","state","detail","recording")}
        summary.update(id=run_id, started=started, roundCount=len(rounds))
        if rounds:
            summary["cover"] = rounds[0]["seq"]
        if "ended" in trace:
            summary["durationSeconds"] = max(0, trace["ended"] - started)
        with TemporaryDirectory(dir=self.directory, prefix=".pending-") as folder:
            path = Path(folder)
            (path/"summary.json").write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
            (path/"trace.json").write_text(json.dumps({
                "id":run_id,"version":trace["version"],"rounds":rounds,
            }, ensure_ascii=False), encoding="utf-8")
            for seq, jpg in trace["frames"].items():
                (path/f"{int(seq)}.jpg").write_bytes(base64.b64decode(jpg))
            path.rename(destination)

    def list_runs(self):
        results = []
        for entry in self.directory.glob("*/summary.json"):
            if not RUN_ID.fullmatch(entry.parent.name):
                continue
            try:
                row = json.loads(entry.read_text(encoding="utf-8"))
                if "cover" not in row and row["roundCount"]:
                    frames = (int(path.stem) for path in entry.parent.glob("*.jpg") if path.stem.isdigit())
                    row["cover"] = min(frames, default=None)
                if self.third_view(row["id"]) is not None:
                    row["thirdView"] = f'/api/history/{row["id"]}/third-view'
                results.append(row)
            except (OSError, ValueError):
                continue
        return sorted(results, key=lambda row:row["started"], reverse=True)

    def run_path(self, run_id, filename):
        if not RUN_ID.fullmatch(run_id):
            return None
        path = self.directory / run_id / filename
        return path if path.is_file() else None

    def third_view(self, run_id):
        for suffix in VIDEO_TYPES:
            path = self.run_path(run_id, "third-view" + suffix)
            if path is not None and not path.is_symlink():
                return path
        return None

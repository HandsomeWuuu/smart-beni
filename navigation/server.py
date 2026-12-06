"""Local standalone BENI navigation console."""
import argparse
import asyncio
import base64
from contextlib import suppress
from dataclasses import asdict
from ipaddress import IPv4Address
import json
import re
from tempfile import NamedTemporaryFile
import time
from pathlib import Path
import uuid
import webbrowser

from aiohttp import WSMsgType, web
from zenoh import ZError

from history import RunHistory, VIDEO_TYPES
from navigation import (
    AGENT_MOVES, Beni, LightNav, STICK_CENTER, agent_decision,
    agent_intervals, capture_change, instructions, trajectory_intervals,
)
from recording import CameraRecording
from sdk.device import ROBOT, SCHEDULER, Robot
from sdk.hevc import install_hevc
from sdk.transport import ProtocolError, credentials_for, parse_credentials

DIST = Path(__file__).parent / "dist"
RECORDINGS = Path(__file__).parent / "recordings"
HISTORY = Path(__file__).parent / "history"
DEFAULT_CREDENTIALS_FILE = Path.home() / ".config" / "beni" / "credentials.json"
PORT = 8766
MAX_ROUNDS_PER_STEP = 500
MAX_RUN_SECONDS = 60 * 60


async def navigate(send, beni, goal, mode, planner, avoidance=True, recorder=None):
    await send("phase", text="等待 BENI 主摄")
    await beni.camera()
    if recorder:
        try:
            await recorder.start()
            await send("recording", state="recording")
        except (OSError, ValueError, ProtocolError, asyncio.TimeoutError) as exc:
            await send("recording", state="failed", detail=str(exc))

    if planner == "agent_only":
        return await navigate_agent(send, beni, goal, mode, avoidance)

    await send("phase", text="Agent 正在拆解目标" if planner=="agent" else "读取原文指令")
    steps = await instructions(goal) if planner=="agent" else [goal]
    await send("plan", steps=steps)
    await send("phase", text="连接 LightNav")
    async with LightNav() as nav:
        caps = await nav.call("login", {"clientId":"beni-nav-"+uuid.uuid4().hex[:10]})
        if caps.get("task")!="vlnce":
            raise ValueError("当前 LightNav 端点未提供 VLN-CE")
        seq = 0
        for index, step in enumerate(steps):
            await nav.call("reset", {"camera":"pinhole"})
            await send("step", index=index)
            stationary = 0
            failed_advances = 0
            retries = 0
            for _ in range(MAX_ROUNDS_PER_STEP):
                initial = await beni.check() if mode=="drive" else None
                if initial and abs(initial["velocity"])>8:
                    retries += 1
                    if retries >= 3:
                        return "blocked", "连续三次等待后机身仍在移动"
                    await send("phase", text="等待机身停稳后重新取帧")
                    await asyncio.sleep(.35)
                    continue
                start = time.monotonic()
                jpg = beni.frame()
                frame_seq = seq
                await send("capture", seq=frame_seq, jpg=base64.b64encode(jpg).decode(), instruction=step)
                prediction = await nav.predict(frame_seq, jpg, step, caps.get("waypoint_dt_s"))
                seq += 1
                await send("prediction", seq=frame_seq, **prediction)
                stop = prediction["stop"]
                if mode=="observe":
                    mapping = {"label":"停止" if stop else "保持",
                               "reason":"LightNav 返回 stop=true" if stop else "轨迹未形成可执行位移"}
                    if not stop:
                        try:
                            mapping, _ = prepare_trajectory(prediction, avoidance)
                        except ValueError as exc:
                            mapping = {"label":"拦截", "reason":str(exc)}
                    await send("decision", seq=frame_seq, preview=True, **mapping)
                    return "finished", "单帧观察完成" + ("，模型建议停止" if stop else "")
                current = await beni.check()
                recent = beni.frame()
                change = ("轨迹已超过 5 秒" if time.monotonic()-start>5
                          else capture_change(initial,current,jpg,recent))
                if change:
                    await send("decision", seq=frame_seq, label="重新取帧", reason=change)
                    retries += 1
                    if retries >= 3:
                        return "blocked", f"连续三次无法取得稳定轨迹：{change}"
                    await send("phase", text=f"{change}，重新取帧推理（{retries}/3）")
                    await asyncio.sleep(.25)
                    continue
                retries = 0
                if stop:
                    await send("decision", seq=frame_seq, label="停止当前子任务", reason="LightNav 返回 stop=true")
                    await send("phase",text="模型建议在当前子目标停止")
                    break
                try:
                    mapping, intervals = prepare_trajectory(prediction, avoidance)
                except ValueError as exc:
                    await send("decision", seq=frame_seq, label="拦截", reason=str(exc))
                    raise
                await send("decision", seq=frame_seq, **mapping)
                moves = any(s.forward != STICK_CENTER or s.turn != STICK_CENTER for s in intervals)
                if moves:
                    await send("phase", text=f"SDK 执行全轨迹：{len(intervals)} 个点 · 约 {mapping['seconds']:.2f} 秒")
                    async def send_history(frame):
                        nonlocal seq
                        buffered = await nav.call("next", {"seq":seq,"instruction":"",
                                                  "image":base64.b64encode(frame).decode()})
                        if buffered.get("seq")!=seq:
                            raise ValueError("运动历史帧编号不匹配")
                        seq += 1

                    receipt = await beni.move_and_sample(intervals, avoidance, send_history)
                    after = await beni.check()
                    traveled = after["session_odom_dis"]-current["session_odom_dis"]
                    translating = any(abs(s.forward - STICK_CENTER) >= 120 for s in intervals)
                    failed_advances = failed_advances+1 if translating and traveled<.01 else 0
                    await send("motion", seq=frame_seq, text=mapping["label"], odometry=round(traveled*100, 1),
                               **receipt)
                    if failed_advances>=3:
                        return "blocked", "连续三次平移均未测到 1 cm 位移"
                else:
                    await send("motion", seq=frame_seq, text="保持")
                stationary = 0 if moves else stationary+1
                if stationary>=3:
                    return "blocked", "连续三轮轨迹无可执行位移"
                await asyncio.sleep(.45)
            else:
                return "blocked", f"达到单个子目标的 {MAX_ROUNDS_PER_STEP} 轮上限"
    return "finished", "LightNav 已对全部子目标发出停止信号"


async def navigate_agent(send, beni, goal, mode, avoidance):
    await send("plan", steps=[goal])
    history = []
    retries = waiting = stalls = 0
    for seq in range(MAX_ROUNDS_PER_STEP):
        initial = await beni.check() if mode == "drive" else None
        if initial and abs(initial["velocity"]) > 8:
            retries += 1
            if retries >= 3:
                return "blocked", "连续三次等待后机身仍在移动"
            await send("phase", text="等待机身停稳后重新取帧")
            await asyncio.sleep(.35)
            continue

        jpg = beni.frame()
        await send("capture", seq=seq, jpg=base64.b64encode(jpg).decode(), instruction=goal, engine="agent")
        started = time.monotonic()
        try:
            choice = await agent_decision(goal, jpg, history[-6:])
        except asyncio.TimeoutError as exc:
            raise ValueError("Agent 看图决策超时") from exc
        label = AGENT_MOVES[choice["action"]]
        stopped = choice["action"] == "done"
        intervals = agent_intervals(choice)
        await send("prediction", seq=seq, engine="agent", points=[], stop=stopped,
                   visible=choice["target_visible"], ms=round((time.monotonic()-started)*1000),
                   agent={**choice, "label":label})
        mapping = {
            "label": label, "reason":choice["reason"], "segments":[asdict(s) for s in intervals],
            "seconds":sum(s.seconds for s in intervals), "avoidance":avoidance,
        }
        if mode == "observe":
            await send("decision", seq=seq, preview=True, **mapping)
            return "finished", "单帧 Agent 观察完成"

        current = await beni.check()
        change = capture_change(initial, current, jpg, beni.frame())
        if change:
            await send("decision", seq=seq, label="重新取帧", reason=change)
            retries += 1
            if retries >= 3:
                return "blocked", f"连续三次无法取得稳定画面：{change}"
            continue
        retries = 0
        await send("decision", seq=seq, **mapping)
        if stopped:
            return "finished", f"Agent 判定已完成：{choice['reason']}"
        if not intervals:
            history.append({"action":label, "reason":choice["reason"]})
            waiting += 1
            if waiting >= 3:
                return "blocked", f"Agent 连续三轮选择等待：{choice['reason']}"
            await asyncio.sleep(.45)
            continue

        waiting = 0
        await send("phase", text=f"SDK 执行 Agent 动作：{label}")
        receipt = await beni.drive_intervals(intervals, avoidance)
        await asyncio.sleep(.35)
        after = await beni.check()
        traveled = round((after["session_odom_dis"]-current["session_odom_dis"])*100, 1)
        history.append({"action":label, "reason":choice["reason"], "odometry_cm":traveled})
        await send("motion", seq=seq, text=label, odometry=traveled, **receipt)
        stalls = stalls+1 if choice["distance_cm"] and traveled < 1 else 0
        if stalls >= 3:
            return "blocked", "连续三次平移均未测到 1 cm 位移"
    return "blocked", f"达到 {MAX_ROUNDS_PER_STEP} 轮上限"


def prepare_trajectory(prediction, avoidance):
    intervals = trajectory_intervals(prediction["points"], prediction["dt"])
    moves = any(s.forward != STICK_CENTER or s.turn != STICK_CENTER for s in intervals)
    return {
        "label": f"执行全轨迹 · {len(intervals)} 点" if moves else "保持",
        "reason": "按轨迹点顺序转换为前后与转向摇杆" if moves else "轨迹未形成可执行位移",
        "segments": [asdict(segment) for segment in intervals],
        "seconds": sum(segment.seconds for segment in intervals),
        "avoidance": avoidance,
    }, intervals


def update_mission(app, **updates):
    app["mission"].update(updates, updatedAt=time.monotonic())


async def archive_current_run(app):
    app["trace"]["ended"] = time.time()
    try:
        await asyncio.to_thread(app["history"].save, app["trace"], app["mission"])
    except (OSError, ValueError):
        update_mission(app, archiveError="本机历史保存失败")
    else:
        app["history_version"][0] += 1


def record_trace(trace, kind, data):
    if kind == "capture":
        seq = data["seq"]
        trace["rounds"][seq] = {"seq":seq, "instruction":data["instruction"], "time":time.time(),
                                "engine":data.get("engine","lightnav")}
        trace["frames"][seq] = data["jpg"]
    elif kind in ("prediction", "decision", "motion"):
        trace["rounds"][data["seq"]][kind] = data
    else:
        return
    trace["version"] += 1


async def socket(request):
    if request.headers.get("Origin") != "http://"+request.host:
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(max_msg_size=4096, heartbeat=10)
    await ws.prepare(request)
    app = request.app
    job = None
    last_ping = time.monotonic()
    stop_reason = "已停止导航"

    async def send(kind, **data):
        record_trace(app["trace"], kind, data)
        if kind == "phase":
            update_mission(app, detail=data["text"])
        elif kind == "plan":
            update_mission(app, steps=data["steps"])
        elif kind == "step":
            update_mission(app, step=data["index"], detail=f"执行第 {data['index'] + 1} 个子目标")
        elif kind == "capture":
            update_mission(app, detail="Agent 正在看图决策" if data.get("engine")=="agent" else "LightNav 正在推理")
        elif kind == "motion":
            update_mission(app, detail=f"{data['text']}，等待下一轮画面")
        elif kind == "recording":
            update_mission(app, recording=data)
        if not ws.closed:
            message = dict(type=kind, **data)
            if kind != "rejected":
                message["mission"] = app["mission"]
            await ws.send_json(message)

    async def execute(goal, mode, planner, avoidance, record):
        recorder = CameraRecording(app["beni"], RECORDINGS, app["trace"]["id"]) if record else None
        try:
            await send("started", mode=mode, runId=app["trace"]["id"])
            state, detail = await asyncio.wait_for(
                navigate(send, app["beni"], goal, mode, planner, avoidance, recorder),
                MAX_RUN_SECONDS,
            )
        except asyncio.CancelledError:
            state, detail = "stopped", stop_reason
        except (asyncio.TimeoutError,TimeoutError):
            state, detail = "blocked", "任务或服务等待超时"
        except Exception as exc:
            state, detail = "blocked", str(exc)[:220] or type(exc).__name__
        if recorder and recorder.process:
            with suppress(ConnectionError):
                await send("recording", state="saving")
            try:
                output = await recorder.finish()
            except (OSError, ValueError) as exc:
                recording = {"state":"failed", "detail":str(exc)}
            else:
                recording = {"state":"saved", "url":"/api/recordings/"+output.name,
                             "startedAt":recorder.started_at}
            update_mission(app, recording=recording)
        elif record and app["mission"].get("recording", {}).get("state") == "waiting":
            update_mission(app, recording={"state":"failed", "detail":"未收到可录制的主摄画面"})
        update_mission(app, state=state, detail=detail)
        await archive_current_run(app)
        app["active"].clear()
        await send("error" if state == "blocked" else "end", text=detail)

    async def stop_job(reason):
        nonlocal stop_reason
        if job is None or job.done() or job.cancelling() or app["mission"].get("state") != "running":
            return
        stop_reason = reason
        job.cancel()
        with suppress(asyncio.CancelledError, ConnectionError):
            await asyncio.shield(job)
        if job.cancelled():
            update_mission(app, state="stopped", detail=reason)
            if app["mission"].get("recording"):
                update_mission(app, recording={"state":"failed", "detail":"任务在取帧前停止"})
            await archive_current_run(app)
            app["active"].clear()
            with suppress(ConnectionError):
                await send("end", text=reason)

    async def watchdog():
        while True:
            await asyncio.sleep(.5)
            if job and not job.done() and time.monotonic()-last_ping>3:
                await stop_job("启动任务的页面心跳中断")
                return

    await send("snapshot")
    watcher = asyncio.create_task(watchdog())
    try:
        async for message in ws:
            if message.type!=WSMsgType.TEXT:
                break
            body=message.json()
            op=body.get("op")
            if op=="ping":
                last_ping=time.monotonic()
            elif op=="stop":
                cancel = app["active"].get("cancel")
                if cancel:
                    await cancel("用户点击停止或按下 Esc")
            elif op=="leave":
                await stop_job("启动任务的页面已切到后台、离开或刷新")
            elif op=="start":
                if app["active"]:
                    await send("rejected",text="已有导航任务正在运行")
                    continue
                if app["link_lock"].locked():
                    await send("rejected",text="请等待 BENI 连接完成")
                    continue
                mode,planner,goal=body.get("mode"),body.get("planner"),body.get("goal")
                avoidance = body.get("avoidance", True)
                record = body.get("record", False)
                if mode not in ("observe","drive") or planner not in ("agent","direct","agent_only"):
                    await send("rejected", text="请选择真机观察或真机导航")
                    continue
                if not (isinstance(goal,str) and 0<len(goal.strip())<=400):
                    await send("rejected", text="请填写 1–400 字的导航目标")
                    continue
                if type(avoidance) is not bool:
                    await send("rejected", text="请选择开启或关闭车载避障")
                    continue
                if type(record) is not bool:
                    await send("rejected", text="录制选项无效")
                    continue
                if mode=="drive" and body.get("frontConfirmed") is not True:
                    await send("rejected", text="请确认主摄朝向行驶正前方")
                    continue
                last_ping=time.monotonic()
                if watcher.done():
                    watcher=asyncio.create_task(watchdog())
                update_mission(app, goal=goal, planner=planner, mode=mode, avoidance=avoidance, state="running",
                               detail="正在启动", steps=[], step=None,
                               recording={"state":"waiting"} if record else None, archiveError=None)
                app["trace"].update(id=uuid.uuid4().hex, version=0, started=time.time(), rounds={}, frames={})
                app["active"]["cancel"] = stop_job
                app["active"]["runId"] = app["trace"]["id"]
                job=asyncio.create_task(execute(goal,mode,planner,avoidance,record))
    finally:
        await stop_job("启动任务的页面已断开")
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher
    return ws


async def leave_session(request):
    if request.headers.get("Origin") != "http://" + request.host:
        raise web.HTTPForbidden()
    try:
        data = await request.json()
    except ValueError:
        raise web.HTTPBadRequest() from None
    if not isinstance(data, dict) or not isinstance(data.get("runId"), str):
        raise web.HTTPBadRequest()
    active = request.app["active"]
    if data["runId"] == active.get("runId"):
        await active["cancel"]("启动任务的页面已离开或刷新")
    return web.json_response({"ok":True})


def posture_state(state):
    robot = state["latest"].get(ROBOT, {})
    scheduler = state["latest"].get(SCHEDULER, {})
    motion = robot.get("data", {})
    control = scheduler.get("data", {})
    posture = motion.get("robot_state")
    if state["mode"] != "live":
        issue = "请先连接 BENI"
    elif posture not in (0,1,2,3) or not control or state.get("now", time.time())-min(
            robot.get("time",0), scheduler.get("time",0)) > 2:
        posture, issue = None, "等待机身回报"
    elif posture in (1,2):
        issue = "等待机身动作完成"
    elif control.get("is_paused"):
        issue = "运动已暂停，请在 Mondo App 恢复"
    elif motion.get("abnormal_flags"):
        issue = "机身回报异常，请检查 Mondo App"
    else:
        issue = None
    standing = state["mode"] == "live" and posture == 3 and not control.get("is_locked")
    return {
        "posture": posture, "standing": standing,
        "standIssue": issue or ("机身已起身" if standing else None),
        "sitIssue": issue or ("机身已收纳" if not standing else None),
    }


async def status(request):
    mission = request.app["mission"]
    trace = request.app["trace"]
    trace_info = {"traceId":trace["id"], "traceVersion":trace["version"],
                  "historyVersion":request.app["history_version"][0]}
    latest = max((f.name for f in RECORDINGS.glob("beni-*.mp4") if not f.is_symlink()), default=None)
    trace_info["latestRecording"] = "/api/recordings/"+latest if latest else None
    s = request.app["robot"].snapshot()
    robot_sample = s["latest"].get(ROBOT, {})
    robot = robot_sample.get("data", {})
    scheduler = s["latest"].get(SCHEDULER, {}).get("data", {})
    live = s["mode"] == "live"
    fresh = live and time.time() - robot_sample.get("time", 0) <= 2
    issue = s["driveIssue"]
    if live and not issue and scheduler.get("sub_mode") != 0:
        issue = "请在 Mondo App 切换至相机手动任务"
    return web.json_response({
        "app":"beni-navigation", "live":live, "issue":issue,
        "distance":robot.get("obstacle_dis"), "velocity":robot.get("velocity") if fresh else None,
        "avoidance":bool(scheduler.get("obstacle_avoidance_flags", 0) & 2),
        "preview":s["frame"], "cameraEnabled":s["preview"], "cameraIssue":s["cameraIssue"],
        "ip":s["ip"], "mission":mission, "sdkAvailable":True,
        "linkMode":s["mode"], "linkStage":s["stage"], "linkError":s["linkError"],
        "canReconnect":s["canReconnect"], "hasDefaultCredentials":DEFAULT_CREDENTIALS_FILE.is_file(),
        **posture_state(s), **trace_info,
    })


async def connect_device(request):
    if request.headers.get("Origin") != "http://" + request.host:
        raise web.HTTPForbidden()
    if request.content_type != "application/json" or (
            request.content_length is not None and request.content_length > 32_768):
        raise web.HTTPBadRequest(text="请选择 Mondo App 导出的配对 JSON")
    try:
        data = await request.json()
        if not isinstance(data, dict) or not isinstance(data.get("ip",""), str):
            raise ValueError("请输入有效的 BENI IPv4 地址")
        ip = data.get("ip","").strip()
        if ip:
            IPv4Address(ip)
        credentials = data.get("credentials")
        if credentials is not None and not isinstance(credentials, dict):
            raise ValueError("请选择 Mondo App 导出的配对 JSON")
    except ValueError:
        return web.json_response({"error":"请检查 BENI 的 IPv4 地址和配对 JSON 格式"}, status=400)

    async with request.app["link_lock"]:
        if request.app["active"]:
            return web.json_response({"error":"请先停止当前导航任务"}, status=409)
        robot = request.app["robot"]
        if robot.mode == "connecting":
            return web.json_response({"error":"BENI 正在协商连接，请稍候"}, status=409)
        try:
            if credentials is not None:
                await robot.connect(*parse_credentials(credentials, ip))
            elif robot.profile is not None:
                await robot.reconnect(ip)
            elif DEFAULT_CREDENTIALS_FILE.is_file():
                await robot.connect(*credentials_for(DEFAULT_CREDENTIALS_FILE, ip))
            else:
                raise ValueError("请选择 Mondo App 导出的配对 JSON")
        except (ValueError, ProtocolError, OSError) as exc:
            return web.json_response({"error":str(exc)}, status=400)
    return web.json_response({"ok":True})


async def disconnect_device(request):
    async with request.app["link_lock"]:
        if request.app["active"]:
            return web.json_response({"error":"请先停止当前导航任务"}, status=409)
        await request.app["robot"].disconnect()
    return web.json_response({"ok":True})


async def change_posture(request):
    async with request.app["link_lock"]:
        if request.app["active"]:
            return web.json_response({"error":"请先停止当前导航任务"}, status=409)
        robot = request.app["robot"]
        stand = request.match_info["posture"] == "stand"
        state = posture_state(robot.snapshot())
        issue = state["standIssue"] if stand else state["sitIssue"]
        if issue:
            return web.json_response({"error":issue}, status=409)
        try:
            await robot.set_posture(stand)
        except (ProtocolError, ZError, ValueError) as exc:
            return web.json_response({"error":str(exc)}, status=400)
    return web.json_response({"ok":True})


async def retry_camera(request):
    async with request.app["link_lock"]:
        if request.app["active"]:
            return web.json_response({"error":"请先停止当前导航任务"}, status=409)
        robot = request.app["robot"]
        try:
            await robot.camera()
        except (ProtocolError, ZError) as exc:
            robot.camera_issue = str(exc)
            return web.json_response({"error":str(exc)}, status=400)
    return web.json_response({"ok":True})


async def live_frame(request):
    try:
        frame = request.app["robot"].camera_frame()
    except ProtocolError:
        raise web.HTTPNotFound() from None
    return web.Response(body=frame, content_type="image/jpeg")


async def trace_status(request):
    trace = request.app["trace"]
    return web.json_response({"id":trace["id"], "version":trace["version"],
                              "started":trace.get("started"),
                              "rounds":list(trace["rounds"].values())})


async def trace_frame(request):
    trace = request.app["trace"]
    seq = int(request.match_info["seq"])
    run = request.match_info["run"]
    if trace["id"] == run and seq in trace["frames"]:
        return web.Response(body=base64.b64decode(trace["frames"][seq]), content_type="image/jpeg")
    path = request.app["history"].run_path(run, f"{seq}.jpg")
    if path is None:
        raise web.HTTPNotFound()
    return web.FileResponse(path)


async def history_list(request):
    runs = await asyncio.to_thread(request.app["history"].list_runs)
    return web.json_response({"runs":runs})


async def history_trace(request):
    path = request.app["history"].run_path(request.match_info["run"], "trace.json")
    if path is None:
        raise web.HTTPNotFound()
    return web.FileResponse(path)


async def history_video(request):
    path = request.app["history"].third_view(request.match_info["run"])
    if path is None:
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={
        "Content-Type": VIDEO_TYPES[path.suffix], "X-Content-Type-Options":"nosniff",
    })


async def add_third_view(request):
    history = request.app["history"]
    run_id = request.match_info["run"]
    trace = history.run_path(run_id, "summary.json")
    if trace is None:
        raise web.HTTPNotFound()
    suffix = request.query.get("format")
    if suffix not in VIDEO_TYPES:
        return web.json_response({"error":"请选择 MP4、MOV 或 WebM 视频"}, status=400)
    limit = 2 * 1024**3
    if request.content_length is not None and request.content_length > limit:
        return web.json_response({"error":"视频大小须在 2 GB 以内"}, status=413)
    if history.third_view(run_id) is not None or run_id in request.app["uploads"]:
        return web.json_response({"error":"这趟任务已关联视频或正在上传"}, status=409)
    request.app["uploads"].add(run_id)
    temporary = None
    try:
        try:
            head = await request.content.readexactly(12)
        except asyncio.IncompleteReadError:
            head = b""
        signature = (head.startswith(b"\x1a\x45\xdf\xa3") if suffix == ".webm"
                     else head[4:8] in (b"ftyp", b"wide", b"moov", b"mdat", b"free"))
        if not signature:
            return web.json_response({"error":"文件内容与所选视频格式不符"}, status=400)
        size = len(head)
        with NamedTemporaryFile(dir=trace.parent, prefix=".third-view-", delete=False) as video:
            temporary = Path(video.name)
            video.write(head)
            async for chunk in request.content.iter_chunked(256 * 1024):
                size += len(chunk)
                if size > limit:
                    return web.json_response({"error":"视频大小须在 2 GB 以内"}, status=413)
                video.write(chunk)
        temporary.replace(trace.parent / ("third-view" + suffix))
        request.app["history_version"][0] += 1
        return web.json_response({"url":f"/api/history/{run_id}/third-view"}, status=201)
    except OSError:
        return web.json_response({"error":"无法保存到本机，请检查磁盘空间"}, status=507)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        request.app["uploads"].discard(run_id)


async def download_recording(request):
    name = request.match_info["name"]
    if not re.fullmatch(r"beni-\d{8}-\d{6}-[0-9a-f]{8}\.mp4", name):
        raise web.HTTPNotFound()
    path = RECORDINGS / name
    if path.is_symlink() or not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Content-Disposition":f'attachment; filename="{name}"'})


@web.middleware
async def local(request, handler):
    if request.host not in request.app["hosts"]:
        raise web.HTTPForbidden()
    if request.method not in ("GET", "HEAD") and request.headers.get("Origin") != "http://" + request.host:
        raise web.HTTPForbidden()
    result = await handler(request)
    result.headers["Cache-Control"]="no-store"
    return result


async def stop_on_shutdown(app):
    cancel = app["active"].get("cancel")
    if cancel:
        await cancel("导航服务正在关闭")


async def close_device(app):
    await app["robot"].disconnect()


def make_app(port=PORT, *, robot=None):
    app = web.Application(middlewares=[local])
    app.on_shutdown.append(stop_on_shutdown)
    app.on_cleanup.append(close_device)
    app["hosts"] = {f"localhost:{port}", f"127.0.0.1:{port}"}
    app["robot"] = robot or Robot()
    app["beni"] = Beni(app["robot"])
    app["active"]={}
    app["link_lock"]=asyncio.Lock()
    app["mission"]={}
    app["history"]=RunHistory(HISTORY)
    app["uploads"]=set()
    app["history_version"]=[0]
    app["trace"]={"id":None, "version":0, "rounds":{}, "frames":{}}
    async def home(_):
        return web.FileResponse(DIST/"index.html")
    app.router.add_get("/", home)
    app.router.add_get("/api/status", status)
    app.router.add_post("/api/device/connect", connect_device)
    app.router.add_post("/api/device/disconnect", disconnect_device)
    app.router.add_post("/api/device/camera", retry_camera)
    app.router.add_get("/api/device/frame", live_frame)
    app.router.add_post(r"/api/device/{posture:stand|sit}", change_posture)
    app.router.add_get("/api/trace", trace_status)
    app.router.add_get("/api/history", history_list)
    app.router.add_get("/api/history/{run}", history_trace)
    app.router.add_get("/api/history/{run}/third-view", history_video)
    app.router.add_put("/api/history/{run}/third-view", add_third_view)
    app.router.add_get("/api/recordings/{name}", download_recording)
    app.router.add_get(r"/api/trace/{run}/{seq:\d+}.jpg", trace_frame)
    app.router.add_get("/api/session", socket)
    app.router.add_post("/api/session/leave", leave_session)
    app.router.add_static("/assets/", DIST)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open", action="store_true", help="启动后打开浏览器")
    parser.add_argument("--port", type=int, default=PORT, help="本机页面端口")
    options = parser.parse_args()
    install_hevc()
    app = make_app(options.port)
    if options.open:
        async def open_page(_):
            async def open_when_listening():
                await asyncio.sleep(.25)
                await asyncio.to_thread(webbrowser.open, f"http://127.0.0.1:{options.port}/")

            asyncio.create_task(open_when_listening())

        app.on_startup.append(open_page)
    web.run_app(app, host="127.0.0.1", port=options.port, shutdown_timeout=2)


if __name__ == "__main__":
    main()

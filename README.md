# Smart Beni

**扔掉你的遥控器和人物跟随，让 Beni 自主探索！**

[![播放 Smart Beni 真机导航演示。主摄、现场跟拍、预测轨迹和 SDK 动作并排显示。](docs/media/replay.jpg)](https://handsomewuuu.github.io/smart-beni/)

**[▶ 播放完整演示 · 1 分 25 秒](https://handsomewuuu.github.io/smart-beni/)**　·　[下载 1080p MP4](https://raw.githubusercontent.com/HandsomeWuuu/smart-beni/main/docs/media/Beni-Explorer-v5.mp4?v=smart-beni)

给 Beni 一个目标，例如「找到茶水间，在门前停下」。导航台把主摄画面送给 Agent 或 LightNav-0.5，将决策转成 Beni SDK 摇杆指令，再用新画面继续导航。视频记录了其中一趟真机探索，保留六轮规划、六十个轨迹点和执行回报。这趟任务最终中止，录像保留了当时的结果。

## 已实现

| 导航方式 | 每一轮由谁决定动作 |
| --- | --- |
| 纯 Agent 导航 | Agent 查看当前主摄画面、任务目标和近期执行反馈，选择前进、转向、等待或结束。 |
| Agent + LightNav-0.5 | Agent 将总目标拆成局部指令。LightNav 根据指令和主摄预测轨迹，导航台逐点下发前后杆、转向杆和保持时长。 |
| LightNav 直测 | 手动输入局部指令，直接观察模型预测，或让 Beni 执行返回的轨迹。 |

导航台可独立连接 Beni、预览主摄、开启或停止任务，并选择车载避障和全程录制。历史页按轮次回看输入帧、预测轨迹和动作回报，也可导入现场第三视角。

## 路线图

- [x] 纯 Agent 导航
- [x] LightNav-0.5 导航，支持直接测试与 Agent 拆解任务
- [ ] **带建图的导航**。把多轮观测放进同一张空间地图，供后续路线规划使用。
- [ ] **带记忆的导航**。保存已探索的位置、地标和执行结果，后续任务可以调用。

## 快速启动

Mac 与 Beni 连接到可互访的局域网。在 Mondo App 开启 SDK 并导出本机配对 JSON。安装 uv 后运行以下命令，再在导航台选择配对文件。使用 Agent 时需要本机已登录的 Codex CLI，使用 LightNav 时需要可访问的 LightNav WebSocket 服务。

```sh
cd navigation
# 使用 LightNav 时把下面的值换成自己的服务地址
export LIGHTNAV_URL='wss://your-vln-server.example/'
uv run --no-project --python 3.13 --with-requirements requirements.txt python server.py --open
```

- [导航台代码和使用说明](navigation/README.md)
- [演示片制作、双机位对齐与重新渲染](film/README.md)
- [六轮轨迹与 SDK 指令数据](film/replay-record.json)
- [LightNav-0.5 模型](https://github.com/lightorigins/LightNav-0.5) · [官方 Beni SDK](https://github.com/Mondo-Robotics/Beni-SDK)

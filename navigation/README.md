# Beni Navigation · BENI 视觉导航

在 Mac 上独立连接 BENI、预览主摄、发起视觉导航并回放每一轮。设备连接、H.265 主摄接收、指令执行、任务历史和录像由同一个本地服务提供。

## 启动

在 Finder 双击 **Beni Navigation.command**，或在项目目录运行：

```sh
uv run --no-project --python 3.13 --with-requirements requirements.txt python server.py --open
```

在浏览器打开 [导航工作台](http://127.0.0.1:8766/)。需要 uv、带 TLS 外部 PSK 支持的 Python 3.13（uv 默认提供）和与 BENI 互通的局域网。首次启动由 uv 安装依赖。录制可选，使用本机 FFmpeg，例如通过 `brew install ffmpeg` 安装。

1. 在 Mondo App 开启 BENI 的 SDK 访问并导出配对 JSON。点击「连接 BENI」，需要时填写机器人的当前 IPv4。已有本次会话的配对记录或 `~/.config/beni/credentials.json` 时，可直接连接。网页导入的其他配对文件仅用于当前服务会话。
2. 连接完成后实时主摄会自动开启。「真机观察」只预测一帧。导航前在 Mondo App 选相机手动任务，在导航台让 BENI 起身，并确认主摄朝前。
3. 根据测试目的选择 **Agent + NAV**、**直测 NAV** 或 **纯 Agent**。真机导航会把模型返回的局部轨迹转换成连续的前进和转向摇杆输入，执行一段后再取新画面。可在页面停止任务、开启车载避障或勾选全程录制。

Agent 使用本机登录后的 Codex CLI。使用 LightNav 前，请将 `LIGHTNAV_URL` 设为自己部署的 WebSocket 服务地址，`BENI_AGENT_MODEL` 可覆盖 Codex 模型。LightNav 模式将主摄画面和指令发送到所配置的服务；纯 Agent 模式由 Codex 查看主摄。实时预览、设备连接和历史回放可单独使用。

```sh
LIGHTNAV_URL=wss://your-vln-server.example/ uv run --no-project --python 3.13 \
  --with-requirements requirements.txt python server.py
```

## 回放

打开 [任务历史](http://127.0.0.1:8766/#history)，选一趟，再拖动进度条或点轮次。主摄取帧、模型轨迹、指令和执行回报可以逐轮查看。启用了录制的任务可跳转到主摄录像，较早的录像使用估算时间。为对应任务添加 MP4、MOV 或 WebM 第三视角后，可与主摄并排播放，并手动设置开始时间的偏移。视频保存在本机，播放格式取决于浏览器解码支持。

## 文件

| 位置 | 用途 |
| --- | --- |
| `server.py` | HTTP / WebSocket、连接动作和任务编排 |
| `navigation.py` | Agent / LightNav、轨迹映射和执行过程 |
| `sdk/` | 复用本地 [Beni SDK](https://github.com/Mondo-Robotics/Beni-SDK) 接入逻辑，包括 TLS-PSK、WebRTC、Zenoh、消息编解码和 H.265 |
| `dist/` | 页面、实时预览、历史回放和多视角播放器 |
| `history/`、`recordings/` | 运行时创建的历史、输入帧与本机录像，均保存在项目目录 |

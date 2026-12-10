# Smart Beni · 自由探索导航

最新成片位于 [Beni-Explorer-v5.mp4](../docs/media/Beni-Explorer-v5.mp4)。84.6 秒，1920 × 1080，30 fps，H.264 / AAC。片头显示 Smart Beni 和「扔掉你的遥控器和人物跟随，让 Beni 自主探索！」。中文旁白将 Beni 读作「班尼」。

播放页使用遮罩前的原版成片。本目录中的重渲染素材带有走廊马赛克。[横屏封面](../docs/media/cover-landscape.jpg) · [竖屏封面](../docs/media/cover-portrait.jpg)

00:18.6 进入完整回放。主摄原片 57.125 秒，现场第三视角原片 46.690 秒。按玻璃门槛、工位末端转弯、蓝色隔板和亮砖入口分段对齐。跟拍延后 12.4 秒出现，中途补两处停帧，合计 3.4 秒。两路移动画面都保持素材原速。右侧预测轨迹、计划杆量和执行回报来自主摄任务归档，时间按轮次估算。

- 回放旁白与高亮共用 `replay-guide.json` 的入点和出点。00:39.5 讲解含转发的单次参考响应（约 0.65 秒），右栏同步显示该轮归档的实际请求往返耗时。00:53.1 的动作示意取自第四轮第一个计划点。
- 分镜、对齐点、停帧位置在 `timeline-v4.json`。
- 页面构图在 `remotion/beni-promo.jsx` 与 `remotion/full-replay.jsx`，回放数据在 `replay-record.json`。
- 现场第三视角来自用户提供的视频。主摄和界面截图来自本机项目。素材来源见 [asset-manifest.json](asset-manifest.json)。

## 在 macOS 重渲染

需要 Node.js、pnpm、Python 3、FFmpeg 和 Chrome。仓库附带已合成的普通话音轨。修改旁白时可用 macOS 的 Tingting 语音重新生成。

```sh
pnpm install --frozen-lockfile
mkdir -p out
# 修改旁白后执行
python3 scripts/soundtrack.py --guided
./node_modules/.bin/remotion render remotion/beni-promo.jsx BeniExplorerGuidedLayers out/Beni-Explorer-v5-layers.mp4 \
  --codec=h264 --crf=17 --browser-executable='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
python3 scripts/export-replay.py --guided out/Beni-Explorer-v5-layers.mp4 out/Beni-Explorer-v5.mp4
```

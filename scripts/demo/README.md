# LLM_COMPASS 演示视频脚本

本目录是演示视频的录制、卡片渲染、合成与清理脚本。成片见仓库内
`docs/demo/llm-compass-demo.mp4`（约 66 秒 / 1920×1080 / 30fps / H.264 / yuv420p / faststart /
无音轨，≤ 20 MB），仓库外预览在 `D:/Videos/llm-compass-demo.mp4`。

## 文件说明

| 文件 | 作用 |
| --- | --- |
| `record_llm_compass.mjs` | 用 Playwright + 真实 Chrome 录制 8080 服务的登录、三问（Q1 有据作答 + 出处抽屉、Q2 同会话追问、Q3 笔记外拒答）、历史回显与资料库，并写出 `timeline.json` 与原始 `webm`（会真实调用付费问答模型，受 `D:/Videos/llm-compass-budget.json` 预算约束，非必要不重录） |
| `render_cards.mjs` + `cards/title.html`、`cards/outro.html` | 把片头 / 片尾渲染成 1920×1080 PNG（真实 Chrome 截图，避免 drawtext 硬排中文） |
| `build_video.py` + `subs/overlay.ass.tpl` | 按 `timeline.json` 剪辑原始 webm、跳过登录白屏、等待段加速、烧录 ASS 字幕、编码成片并校验 / 抽帧 |
| `cleanup_demo_sessions.mjs` | 通过 8080 真实 API 删除或重命名演示会话（需要 `DEMO_ADMIN_PASSWORD`） |

## 依赖路径（本机）

- Node.js 22 + `playwright-core`：`D:/Orca/datapilot/frontend/node_modules/playwright-core`
- Chrome：`C:/Program Files/Google/Chrome/Application/chrome.exe`
- FFmpeg：`D:/oopz/oopz/ffmpeg.exe`
- FFprobe：`D:/QQBrowser/21.9.7011.400/ffmpeg/ffprobe.exe`（传给 `--ffprobe`；旧默认路径不存在）
- 中文字体：`C:/Windows/Fonts/msyh.ttc`（微软雅黑，ASS 字体名 `Microsoft YaHei`）
- Python 3.11（仅用标准库；`build_video.py` 不依赖 PIL）

## 复跑命令（PowerShell）

```powershell
# 1) 重新渲染片头 / 片尾（仅在卡片改动时需要）
node scripts/demo/render_cards.mjs --out-dir=D:/Temp/llm-compass-demo-work/cards

# 2) 复用已有 take1 素材重新合成（不重新录制、不调用问答模型）
$env:PYTHONIOENCODING='utf-8'
python scripts/demo/build_video.py `
  --take-dir=D:/Temp/llm-compass-demo-work/take1 `
  --cards-dir=D:/Temp/llm-compass-demo-work/cards `
  --ffmpeg=D:/oopz/oopz/ffmpeg.exe `
  --ffprobe=D:/QQBrowser/21.9.7011.400/ffmpeg/ffprobe.exe `
  --qc-dir=D:/Temp/llm-compass-demo-final-qc

# 3) 需要重录时（消耗 8080 问答预算，先清理旧演示会话）
$env:DEMO_ADMIN_PASSWORD='<admin 密码>'
node scripts/demo/record_llm_compass.mjs --take=take2
node scripts/demo/cleanup_demo_sessions.mjs --delete-from-timeline=D:/Temp/llm-compass-demo-work/take1/timeline.json
node scripts/demo/cleanup_demo_sessions.mjs --list   # 只列出当前会话，不删除
```

## 关键参数与时间轴标定

- **`--start-lag`（默认 `0.58`）**：`timeline.relSec` 以页面创建 `T0` 为零点，视频 0s 基本就是
  `T0`，换算关系为 `原始视频秒数 = timeline.relSec - start_lag`。take1 逐帧标定：
  `login_submit_click(7.819s)` 对应原始 7.28s 点击涟漪、7.40s 按钮“正在验证…”；
  `q1_first_token(38.840s)` 对应原始 38.30s 首次出现流式文字；`q1_drawer_click(43.654s)`
  加上 `clickAt` 480ms 移动对应原始 43.60s 涟漪、43.90s 抽屉打开；`q3_final(71.733s)`
  对应原始 71.10s 拒答卡片；`library_ready(81.370s)` 对应原始 80.30s 资料库渲染完成。
  综合取 `start_lag = +0.58s`（误差约 ±0.08s）。旧版误用
  `closeStartRelMs/1000 - rawDuration = -1.249s`（把浏览器关闭阶段约 1.25s 的静帧当成片头），
  会让所有事件晚 1.8s。重录新 take 后需重新抽帧标定，可传 `--start-lag` 覆盖，或在
  `timeline.json` 的 `recording.startLagSec` 写入标定值。
- **跳过登录白屏**：原始 webm 约 8.0s 是登录跳转的纯白页（8.12s 工作台已渲染）。成片登录段止于
  `login_submit_click + 0.42s`（按钮“正在验证…”），工作台从
  `max(shell_ready - 0.63s, login_submit_click + 0.90s)` 硬切进入，不把白屏剪进正片。
- **等待段加速**：Q1 / Q2 检索与核对等待默认 `--speed 3.0`（`--wait-threshold 3.0`、
  `--accel-lead 1.2`），字幕与右上角标注“生成等待 ×3 倍速”；流式输出、回答、抽屉与拒答保持 1x。
- **字幕布局**：`subs/overlay.ass.tpl` 中叙事字幕 `Sub` 为顶部居中章节条（页头空白区，
  30pt），不再压住底部输入框、发送按钮与提示文字；`SpeedTag` 仍在右上角页头下方。
- **成片校验**：`build_video.py` 自动校验 h264 / yuv420p / 1920×1080 / 30fps / 55–68s /
  ≤ 20 MB / faststart，并在 `--qc-dir` 输出 10 张关键帧（片头、登录点击、Q1 打字完成、
  Q1 等待加速、Q1 完整回答（抽屉关闭）、Q1 出处抽屉、Q3 拒答、历史回显、资料库、片尾）。
  构建报告写到 `<take-dir>/build-report.json`。

## 素材与成片位置（本机）

- 原始录屏与时间轴：`D:/Temp/llm-compass-demo-work/take1/`
- 片头片尾 PNG：`D:/Temp/llm-compass-demo-work/cards/`
- 中间产物：`D:/Temp/llm-compass-demo-sub/`
- 质检抽帧：`D:/Temp/llm-compass-demo-final-qc/`
- 成片：`docs/demo/llm-compass-demo.mp4`、`D:/Videos/llm-compass-demo.mp4`

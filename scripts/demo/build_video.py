#!/usr/bin/env python3
"""
LLM_COMPASS 演示视频 —— 合成脚本（FFmpeg / ffprobe）

输入：
  * 录制脚本产出的 timeline.json + 原始 webm（record_llm_compass.mjs）
  * 片头 / 片尾 PNG（render_cards.mjs 渲染自 cards/*.html）
  * ASS 字幕样式模板 subs/overlay.ass.tpl

输出：
  * 约 55–68 秒、1920x1080、30fps、H.264(yuv420p, faststart)、无音轨的 MP4
  * 仓库外预览：D:/Videos/llm-compass-demo.mp4
  * 工作树内：docs/demo/llm-compass-demo.mp4（≤ 20 MB，CRF 24 起自适应）
  * 质检抽帧 PNG（默认 D:/Temp/llm-compass-demo-final-qc）与 build-report.json

用法：
  python scripts/demo/build_video.py --take-dir=D:/Temp/llm-compass-demo-work/take1

时间轴标定（take1，原始 webm 86.68s / 25fps）：
  录屏脚本的 timeline.relMs 以页面创建 T0 为零点；视频 0s 基本就是 T0，所以
  “原始视频秒数 = timeline.relSec - start_lag”，start_lag 应接近 0，而不是旧版
  用 closeStartRelMs/1000 - rawDuration 算出的 -1.249s（那把浏览器关闭阶段
  ~1.25s 的静帧当成了片头，导致所有事件晚 1.8s）。逐帧抽帧标定结果：
    * login_submit_click rel=7.819 → 原始 7.28s 出现点击涟漪、7.40s 按钮“正在验证…”
    * q1_first_token     rel=38.840 → 原始 38.30s 首次出现“BM25”流式文字
    * q1_drawer_click    rel=43.654（mark 在 clickAt 480ms 移动之前）→ 原始 43.60s 点击涟漪
    * q1_drawer_loaded   rel=44.457 → 原始 43.90s 抽屉打开并显示 检索算法.md
    * q3_final           rel=71.733 → 原始 71.10s 出现“书房查无实据 / 证据不足 · 已拒答”
    * library_ready      rel=81.370 → 原始 80.30s 资料库页面渲染、80.82s 为 mark 时刻
  综合取 start_lag = +0.58s（误差约 ±0.08s，满足 ±0.15s）。重录新 take 后请重新抽帧
  标定，并可用 --start-lag 显式覆盖，或在 timeline.recording.startLagSec 写入标定值。

剪辑要点：
  * 原始 webm 约 8.0s 是登录跳转的纯白页（8.12s 工作台已渲染）。成片从登录按钮
    点击后（“正在验证…”）直接硬切到工作台就绪，跳过白屏。
  * 等待段（q1 / q2 检索+核对）按 --speed（默认 3x）加速，右上角显示倍速标记，
    字幕同步注明“生成等待 ×N 倍速”；流式输出与最终回答保持 1x。
  * 字幕改为顶部居中章节条（页头空白区），不再遮挡底部输入框、发送按钮与提示文字。

可调参数（都有默认值，常用项）：
  --ffmpeg / --ffprobe        FFmpeg / ffprobe 路径
  --take-dir                  录制产物目录（默认 D:/Temp/llm-compass-demo-work/take1）
  --cards-dir                 片头片尾 PNG 目录（默认 <take-dir>/../cards）
  --work-dir                  中间产物与字幕临时目录（默认 D:/Temp/llm-compass-demo-sub）
  --qc-dir                    质检抽帧输出目录（默认 D:/Temp/llm-compass-demo-final-qc）
  --preview-out / --repo-out  成片输出路径
  --crf / --preset            成片编码参数（默认 24 / slow；超过 20MB 自动升 CRF 重编）
  --title-sec / --outro-sec   片头 / 片尾时长（默认 2.6 / 3.6 秒）
  --speed                     等待片段加速倍数（默认 3.0）
  --wait-threshold            等待超过多少秒才加速（默认 5.0）
  --accel-lead                加速前保留 1x 的时长，让阶段链起步可见（默认 1.2 秒）
  --start-lag                 录屏时间轴起点偏移（默认 0.58，见上方标定说明）
  --login-lead / --login-tail 登录片段在打字前 / 点击后的停留（默认 0.35 / 0.42 秒）
  --shell-lead                登录后切入工作台的提前量（相对 shell_ready，默认 0.63 秒）
  --skip-verify               跳过成片校验与抽帧
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]

FOOTAGE_LIMIT_BYTES = 20 * 1024 * 1024  # 仓库内成片硬上限：≤ 20 MB
MIN_DURATION = 55.0
MAX_DURATION = 68.0
TARGET_DURATION = (58.0, 66.0)

# take1 逐帧标定值：raw_video_sec = timeline_relSec - 0.58（详见文件头说明）
DEFAULT_START_LAG = 0.58
# 登录点击后至少跳过这么久再切到工作台：raw 8.0s 是纯白跳转页，8.12s 工作台已渲染完成
WHITE_GUARD_AFTER_LOGIN_CLICK = 0.90


# ----------------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------------
def run(cmd, cwd=None, quiet=True, check=True):
    proc = subprocess.run(
        [str(c) for c in cmd],
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        tail = "\n".join((proc.stdout or "").splitlines()[-25:])
        raise RuntimeError(f"命令失败（exit {proc.returncode}）：{' '.join(str(c) for c in cmd)}\n{tail}")
    if not quiet:
        print(proc.stdout)
    return proc


def ffprobe_json(ffprobe, path):
    proc = run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        quiet=True,
    )
    return json.loads(proc.stdout)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="LLM_COMPASS 演示视频合成（FFmpeg）")
    ap.add_argument("--take-dir", default="D:/Temp/llm-compass-demo-work/take1")
    ap.add_argument("--cards-dir", default="")
    ap.add_argument("--work-dir", default="D:/Temp/llm-compass-demo-sub")
    ap.add_argument("--qc-dir", default="D:/Temp/llm-compass-demo-final-qc")
    ap.add_argument("--ffmpeg", default="D:/oopz/oopz/ffmpeg.exe")
    ap.add_argument("--ffprobe", default="D:/QQBrowser/21.9.7011.400/ffmpeg/ffprobe.exe")
    ap.add_argument("--preview-out", default="D:/Videos/llm-compass-demo.mp4")
    ap.add_argument("--repo-out", default="docs/demo/llm-compass-demo.mp4")
    ap.add_argument("--crf", type=int, default=24)
    ap.add_argument("--preset", default="slow")
    ap.add_argument("--title-sec", type=float, default=2.6)
    ap.add_argument("--outro-sec", type=float, default=3.6)
    ap.add_argument("--speed", type=float, default=3.0)
    ap.add_argument("--wait-threshold", type=float, default=3.0)
    ap.add_argument("--accel-lead", type=float, default=1.2)
    ap.add_argument("--login-lead", type=float, default=0.35)
    ap.add_argument("--login-tail", type=float, default=0.42)
    ap.add_argument("--shell-lead", type=float, default=0.63)
    ap.add_argument("--start-lag", type=float, default=None)
    ap.add_argument("--skip-verify", action="store_true")
    return ap.parse_args(argv)


# ----------------------------------------------------------------------------
# EDL 构建
# ----------------------------------------------------------------------------
def fmt_num(value):
    return f"{value:g}"


def build_edl(events, start_lag, args):
    """把 timeline 事件换算成剪辑单（source 秒 = 原始 webm 时间轴）。"""

    def E(name):
        if name not in events:
            raise KeyError(f"timeline 缺少事件 {name!r}，无法剪辑（是否未跑完整个流程？）")
        return events[name] - start_lag

    clips = []

    def add_card(name, image, duration):
        clips.append({"kind": "card", "name": name, "image": image, "duration": float(duration)})

    def add_src(name, start, end, speed=1.0, meta=None):
        if end - start < 0.05:
            raise ValueError(f"片段 {name} 时长过短：{start:.3f} → {end:.3f}")
        clip = {"kind": "src", "name": name, "start": float(start), "end": float(end), "speed": float(speed)}
        if meta:
            clip["meta"] = meta
        clips.append(clip)

    def add_wait(name, start, end):
        dur = end - start
        if dur > args.wait_threshold and args.speed > 1.0:
            lead = min(args.accel_lead, max(0.0, dur - 1.2))
            if lead > 0.05:
                add_src(f"{name}_lead", start, start + lead, 1.0)
                add_src(f"{name}_fast", start + lead, end, args.speed, meta={"wait_source": name})
            else:
                add_src(f"{name}_fast", start, end, args.speed, meta={"wait_source": name})
        else:
            add_src(name, start, end, 1.0, meta={"wait_source": name})

    login_end = E("login_submit_click") + args.login_tail
    # 登录后跳过白屏：必须晚于 login_submit_click + WHITE_GUARD_AFTER_LOGIN_CLICK，
    # 同时尽量贴近 shell_ready（工作台已渲染完成）。
    shell_start = max(E("shell_ready") - args.shell_lead, E("login_submit_click") + WHITE_GUARD_AFTER_LOGIN_CLICK)
    if shell_start >= E("q1_type_start"):
        raise ValueError("shell_start 晚于 q1_type_start，无法剪辑，请检查 --shell-lead / --start-lag")

    add_card("title", "title.png", args.title_sec)
    add_src("login", E("login_user_type_start") - args.login_lead, login_end, 1.0)
    add_src("shell_q1_type", shell_start, E("q1_send") + 0.22, 1.0)
    add_wait("q1_wait", E("q1_send") + 0.22, E("q1_first_token") - 0.66)
    add_src("q1_stream_drawer", E("q1_first_token") - 0.66, E("q1_drawer_closed") + 0.20, 1.0)
    add_src("q2_type", E("q2_type_start") - 0.42, E("q2_send") + 0.20, 1.0)
    add_wait("q2_wait", E("q2_send") + 0.20, E("q2_first_token") - 0.85)
    add_src("q2_stream_answer", E("q2_first_token") - 0.85, E("q2_final") + 0.10, 1.0)
    add_src("q2_hold_newchat", E("q2_final") + 0.10, E("q3_newchat_click") + 0.86, 1.0)
    add_src("q3_blank_type_send", E("q3_type_start") - 0.45, E("q3_send") + 0.20, 1.0)
    add_src("q3_wait", E("q3_send") + 0.20, E("q3_final") + 0.12, 1.0, meta={"wait_source": "q3_wait"})
    add_src("q3_refusal_history_library", E("q3_final") + 0.12, E("end_mark") - 0.53, 1.0)
    add_card("outro", "outro.png", args.outro_sec)

    # 计算最终时间轴
    cursor = 0.0
    for clip in clips:
        clip["out_start"] = cursor
        if clip["kind"] == "card":
            clip["out_duration"] = clip["duration"]
        else:
            clip["out_duration"] = (clip["end"] - clip["start"]) / clip["speed"]
        cursor += clip["out_duration"]
        clip["out_end"] = cursor
    return clips, E, cursor, shell_start


def make_mapper(clips):
    src_clips = [c for c in clips if c["kind"] == "src"]

    def to_final(t_src):
        if not src_clips:
            return 0.0
        if t_src <= src_clips[0]["start"]:
            return src_clips[0]["out_start"]
        for idx, c in enumerate(src_clips):
            if c["start"] - 1e-6 <= t_src <= c["end"] + 1e-6:
                return c["out_start"] + (t_src - c["start"]) / c["speed"]
            if t_src < c["start"]:
                # 落在两段之间被剪掉的区间：钳到上一段末尾
                return src_clips[idx - 1]["out_end"]
        return src_clips[-1]["out_end"]

    return to_final


def source_gaps(clips):
    """返回被剪掉的原始区间（用于报告与自检）。"""
    src = [c for c in clips if c["kind"] == "src"]
    gaps = []
    for prev, cur in zip(src, src[1:]):
        if cur["start"] > prev["end"] + 1e-6:
            gaps.append((round(prev["end"], 3), round(cur["start"], 3)))
    return gaps


# ----------------------------------------------------------------------------
# ASS 字幕生成
# ----------------------------------------------------------------------------
def ass_time(seconds):
    cs = int(round(max(0.0, seconds) * 100))
    hours = cs // 360000
    minutes = (cs % 360000) // 6000
    secs = (cs % 6000) // 100
    cents = cs % 100
    return f"{hours}:{minutes:02d}:{secs:02d}.{cents:02d}"


def build_ass(clips, evt, to_final, timeline, tpl_path, out_path, args, shell_start):
    """根据时间线生成 ASS 字幕：顶部居中章节条 + 右上角“生成等待 ×N 倍速”。"""

    wait_info = {}
    for c in clips:
        if c["kind"] == "src" and c.get("meta", {}).get("wait_source"):
            info = wait_info.setdefault(c["meta"]["wait_source"], {"accelerated": False, "speed": 1.0})
            if c["speed"] > 1.0:
                info["accelerated"] = True
                info["speed"] = c["speed"]

    def note(wait_key):
        info = wait_info.get(wait_key)
        if info and info["accelerated"]:
            return f"（生成等待 ×{fmt_num(info['speed'])} 倍速）"
        return ""

    def A(name, off=0.0):
        return evt(name) + off

    # (key, 源起, 源止, 文本, 等待片段 key)
    raw_cues = [
        ("login", A("login_user_type_start", -args.login_lead), A("login_pass_type_end", 0.25), "管理员登录 · 服务端会话鉴权", None),
        ("login_submit", A("login_pass_type_end", 0.25), A("login_submit_click", args.login_tail), "密码掩码输入 · 点击「进入书房」", None),
        ("welcome", shell_start, A("q1_type_start", -0.10), "书房问答 · 回答只依据 notes/ 学习笔记", None),
        ("q1_typing", A("q1_type_start", -0.10), A("q1_send", 0.20), "第一问：BM25 的 b 参数默认值是多少？", None),
        ("q1_wait", A("q1_send", 0.20), A("q1_first_token", -0.66), "证据链实时推进 · 流式生成回答", "q1_wait"),
        ("q1_stream", A("q1_first_token", -0.66), A("q1_final", 0.35), "流式生成：b 默认 0.75，控制文档长度归一化", None),
        ("q1_answer", A("q1_final", 0.35), A("q1_drawer_click", 0.55), "完整回答 + 引用来源 检索算法.md · 证据充分", None),
        ("q1_drawer", A("q1_drawer_click", 0.55), A("q1_drawer_closed", 0.20), "点开引用书签 → 出处阅读：检索算法.md 真实片段", None),
        ("q2_typing", A("q2_type_start", -0.42), A("q2_send", 0.20), "同会话追问：那它取 0 的时候会发生什么？", None),
        ("q2_wait", A("q2_send", 0.20), A("q2_first_token", -0.85), "多轮上下文 · 后端指代改写与有界历史", "q2_wait"),
        ("q2_stream", A("q2_first_token", -0.85), A("q2_final", 0.10), "指代改写为独立问题 → 复用同一 RAG 链路", None),
        ("q2_hold", A("q2_final", 0.10), A("q3_newchat_click", 0.05), "第二问完成：b=0 时完全不考虑文档长度", None),
        ("q3_newchat", A("q3_newchat_click", 0.05), A("q3_send", 0.20), "新建会话 · 问笔记外问题：特斯拉 2026 Q4 财报毛利率", None),
        ("q3_wait", A("q3_send", 0.20), A("q3_final", 0.12), "证据门逐事实判定 · 笔记未覆盖即拒答", None),
        ("q3_refusal", A("q3_final", 0.12), A("history_click", 0.52), "证据门拒答：证据不足 · 已拒答 ≠ 系统报错", None),
        ("history", A("history_click", 0.52), A("library_click", 0.52), "切回历史会话：多轮对话与引用完整回显", None),
        ("library", A("library_click", 0.52), A("end_mark", -0.53), "知识资料库：5 篇笔记 · 130 个索引片段只读预览", None),
    ]

    outro_start = next(c["out_start"] for c in clips if c["kind"] == "card" and c["name"] == "outro")
    max_end = outro_start - 0.10
    min_start = 0.15

    cue_rows = []
    prev_end = 0.0
    for key, s_src, e_src, text, wait_key in raw_cues:
        if wait_key:
            text = text + note(wait_key)
        start = max(min_start, to_final(s_src))
        end = min(max_end, to_final(e_src))
        if start < prev_end + 0.12:
            start = prev_end + 0.12
        if end > max_end:
            end = max_end
        if end - start < 0.55:
            print(f"[ass] 跳过过短字幕 {key}: {start:.2f}→{end:.2f}")
            continue
        cue_rows.append((start, end, "Sub", text))
        prev_end = end

    # 右上角倍速标记：只覆盖真正加速的区间
    for c in clips:
        if c["kind"] == "src" and c["speed"] > 1.0 and c.get("meta", {}).get("wait_source"):
            start = c["out_start"] + 0.12
            end = c["out_end"] - 0.06
            if end - start > 0.5:
                cue_rows.append(
                    (start, end, "SpeedTag", f"生成等待 ×{fmt_num(c['speed'])} 倍速")
                )

    cue_rows.sort(key=lambda r: (r[0], r[2]))
    tpl = Path(tpl_path).read_text(encoding="utf-8").rstrip("\n")
    lines = [tpl, ""]
    for start, end, style, text in cue_rows:
        safe = text.replace("\n", " ").replace("{", "｛").replace("}", "｝")
        lines.append(
            f"Dialogue: 0,{ass_time(start)},{ass_time(end)},{style},,0,0,0,,{{\\fad(160,140)}}{safe}"
        )
    out_path = Path(out_path)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cue_rows


# ----------------------------------------------------------------------------
# FFmpeg 各阶段
# ----------------------------------------------------------------------------
SEGMENT_ENCODE = [
    "-c:v", "libx264",
    "-preset", "veryfast",
    "-crf", "14",
    "-pix_fmt", "yuv420p",
    "-g", "30",
    "-keyint_min", "30",
    "-sc_threshold", "0",
    "-video_track_timescale", "30000",
    "-an",
]


def encode_master(ffmpeg, raw_video, master_path):
    cmd = [
        ffmpeg, "-y", "-i", raw_video, "-an",
        "-vf", "fps=30,scale=1920:1080:flags=lanczos,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "14",
        "-g", "30", "-keyint_min", "30", "-sc_threshold", "0",
        "-video_track_timescale", "30000",
        "-movflags", "+faststart", master_path,
    ]
    run(cmd)


def render_segment(ffmpeg, clip, master_path, cards_dir, seg_path):
    if clip["kind"] == "card":
        img = Path(cards_dir) / clip["image"]
        if not img.exists():
            raise FileNotFoundError(f"缺少卡片图片：{img}（先运行 render_cards.mjs）")
        frames = int(round(clip["duration"] * 30))
        cmd = [
            ffmpeg, "-y", "-loop", "1", "-framerate", "30", "-t", f"{clip['duration']:.3f}", "-i", str(img),
            "-vf", "fps=30,format=yuv420p", "-frames:v", str(frames), *SEGMENT_ENCODE, str(seg_path),
        ]
        run(cmd)
        return
    dur = clip["end"] - clip["start"]
    speed = clip["speed"]
    vf = f"setpts=(PTS-STARTPTS)/{speed:.5f},fps=30,format=yuv420p"
    cmd = [
        ffmpeg, "-y", "-ss", f"{clip['start']:.3f}", "-t", f"{dur:.3f}", "-i", str(master_path),
        "-vf", vf, *SEGMENT_ENCODE, str(seg_path),
    ]
    run(cmd)


def concat_segments(ffmpeg, seg_paths, concat_path, work_dir):
    list_file = Path(work_dir) / "concat.txt"
    body = "".join(f"file '{str(p).replace(chr(92), '/')}'\n" for p in seg_paths)
    list_file.write_text(body, encoding="utf-8")
    run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", str(concat_path)])


def burn_final(ffmpeg, concat_path, work_dir, crf, preset, out_path):
    run(
        [
            ffmpeg, "-y", "-i", str(concat_path),
            "-vf", "ass=overlay.ass",
            "-an",
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", str(crf),
            "-profile:v", "high",
            "-level", "4.1",
            "-pix_fmt", "yuv420p",
            "-r", "30",
            "-g", "60",
            "-movflags", "+faststart",
            str(out_path),
        ],
        cwd=work_dir,
    )


def check_faststart(path):
    size = Path(path).stat().st_size
    with open(path, "rb") as fh:
        head = fh.read(min(size, 1024 * 1024))
    idx_moov = head.find(b"moov")
    idx_mdat = head.find(b"mdat")
    return idx_moov != -1 and idx_mdat != -1 and idx_moov < idx_mdat


def verify_output(ffprobe, path, expect_repo_limit=True):
    info = ffprobe_json(ffprobe, path)
    streams = info.get("streams", [])
    fmt = info.get("format", {})
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        raise RuntimeError(f"{path} 没有视频流")
    result = {
        "path": str(path),
        "video_codec": video.get("codec_name"),
        "profile": video.get("profile"),
        "pix_fmt": video.get("pix_fmt"),
        "width": video.get("width"),
        "height": video.get("height"),
        "avg_frame_rate": video.get("avg_frame_rate"),
        "r_frame_rate": video.get("r_frame_rate"),
        "nb_frames": video.get("nb_frames"),
        "duration": round(float(fmt.get("duration", 0.0)), 3),
        "size_bytes": int(fmt.get("size", 0)),
        "size_mb": round(int(fmt.get("size", 0)) / 1024 / 1024, 2),
        "bit_rate": int(fmt.get("bit_rate", 0)),
        "audio_streams": sum(1 for s in streams if s.get("codec_type") == "audio"),
        "faststart": check_faststart(path),
    }
    problems = []
    if result["video_codec"] != "h264":
        problems.append(f"视频编码不是 h264：{result['video_codec']}")
    if result["pix_fmt"] != "yuv420p":
        problems.append(f"像素格式不是 yuv420p：{result['pix_fmt']}")
    if result["width"] != 1920 or result["height"] != 1080:
        problems.append(f"分辨率不是 1920x1080：{result['width']}x{result['height']}")
    if result["avg_frame_rate"] != "30/1":
        problems.append(f"帧率不是 30fps：{result['avg_frame_rate']}")
    if not (MIN_DURATION <= result["duration"] <= MAX_DURATION):
        problems.append(f"时长不在 {MIN_DURATION:g}–{MAX_DURATION:g} 秒：{result['duration']}")
    if expect_repo_limit and result["size_bytes"] > FOOTAGE_LIMIT_BYTES:
        problems.append(f"文件超过 20 MB：{result['size_mb']} MB")
    if not result["faststart"]:
        problems.append("moov 不在 mdat 之前（未 faststart）")
    result["problems"] = problems
    return result


def extract_qc_frames(ffmpeg, final_path, qc_dir, points):
    qc_dir = Path(qc_dir)
    qc_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    for name, t in points:
        out = qc_dir / f"final-{name}.png"
        run([ffmpeg, "-y", "-ss", f"{max(0.0, t):.3f}", "-i", str(final_path), "-frames:v", "1", "-an", str(out)])
        outputs.append(str(out))
    return outputs


# ----------------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------------
def main(argv=None):
    args = parse_args(argv)
    take_dir = Path(args.take_dir)
    timeline_path = take_dir / "timeline.json"
    if not timeline_path.exists():
        raise FileNotFoundError(f"找不到 timeline：{timeline_path}")
    timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
    events = {e["event"]: float(e["relSec"]) for e in timeline.get("events", [])}
    raw_video = timeline.get("recording", {}).get("rawVideo")
    if not raw_video or not Path(raw_video).exists():
        raise FileNotFoundError(f"找不到原始录屏：{raw_video}")

    cards_dir = Path(args.cards_dir) if args.cards_dir else take_dir.parent / "cards"
    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    seg_dir = work_dir / "segments"
    if seg_dir.exists():
        shutil.rmtree(seg_dir)
    seg_dir.mkdir(parents=True)

    # 原始录屏时长 → 标定时间轴偏移（视频 0 秒对应 timeline 的相对秒）
    raw_info = ffprobe_json(args.ffprobe, raw_video)
    raw_duration = float(raw_info["format"]["duration"])
    close_start_rel = timeline.get("recording", {}).get("closeStartRelMs")
    timeline_lag = timeline.get("recording", {}).get("startLagSec")
    if args.start_lag is not None:
        start_lag = args.start_lag
        lag_source = "--start-lag"
    elif timeline_lag is not None:
        start_lag = float(timeline_lag)
        lag_source = "timeline.recording.startLagSec"
    else:
        start_lag = DEFAULT_START_LAG
        lag_source = "DEFAULT_START_LAG（take1 逐帧标定）"
    print(
        f"[calib] 原始 webm 时长={raw_duration:.3f}s  closeStartRel={close_start_rel}ms  "
        f"start_lag={start_lag:+.3f}s（来源：{lag_source}）"
    )

    clips, E, total, shell_start = build_edl(events, start_lag, args)
    to_final = make_mapper(clips)
    gaps = source_gaps(clips)

    print("\n[EDL] 片段计划：")
    for c in clips:
        if c["kind"] == "card":
            desc = f"card {c['image']}"
        else:
            desc = f"src {c['start']:.2f}→{c['end']:.2f} @ {c['speed']:g}x"
        print(f"  {c['name']:<28} {desc:<34} → 成片 {c['out_start']:6.2f}–{c['out_end']:6.2f}s ({c['out_duration']:.2f}s)")
    print(f"  {'TOTAL':<28} {'':<34}    {total:.2f}s")
    print(f"[EDL] 登录点击后跳过白屏：登录段止于 {E('login_submit_click') + args.login_tail:.2f}s，"
          f"工作台从 {shell_start:.2f}s 切入（原始 8.0s 为纯白跳转页）")
    if gaps:
        print("[EDL] 剪掉的原始区间：" + "、".join(f"{a:.2f}–{b:.2f}s" for a, b in gaps))
    for c in clips:
        if c["kind"] == "src":
            if c["start"] < 0 or c["end"] > raw_duration:
                raise ValueError(f"片段 {c['name']} 超出原始录屏范围 0–{raw_duration:.2f}s：{c['start']:.2f}→{c['end']:.2f}")
    if not (MIN_DURATION <= total <= MAX_DURATION):
        print(f"[warn] 成片预计时长 {total:.2f}s 不在 {MIN_DURATION:g}–{MAX_DURATION:g}s 区间（目标 {TARGET_DURATION}）。")

    # 1) 原始 webm → 30fps CFR 母版
    master_path = work_dir / "master.mp4"
    print("\n[1/6] 规范化原始录屏为 30fps CFR 母版 …")
    encode_master(args.ffmpeg, raw_video, master_path)

    # 2) 生成 ASS 字幕
    print("[2/6] 生成 ASS 字幕 …")
    out_ass = work_dir / "overlay.ass"
    tpl_path = HERE / "subs" / "overlay.ass.tpl"

    def evt(name):
        if name not in events:
            raise KeyError(f"timeline 缺少事件 {name!r}")
        return events[name] - start_lag

    cue_rows = build_ass(clips, evt, to_final, timeline, tpl_path, out_ass, args, shell_start)
    for start, end, style, text in cue_rows:
        print(f"  [{ass_time(start)} → {ass_time(end)}] ({style}) {text}")

    # 3) 逐段编码（同参数，保证 concat copy 无损拼接）
    print("[3/6] 逐段转码 …")
    seg_paths = []
    for idx, clip in enumerate(clips):
        seg = seg_dir / f"seg_{idx:02d}_{clip['name']}.mp4"
        render_segment(args.ffmpeg, clip, master_path, cards_dir, seg)
        seg_paths.append(seg)
        info = ffprobe_json(args.ffprobe, seg)
        d = float(info["format"]["duration"])
        if abs(d - clip["out_duration"]) > 0.12:
            print(f"  [warn] {seg.name} 时长偏差：期望 {clip['out_duration']:.3f}s，实际 {d:.3f}s")

    # 4) 拼接
    print("[4/6] 拼接片段 …")
    concat_path = work_dir / "concat.mp4"
    concat_segments(args.ffmpeg, seg_paths, concat_path, work_dir)
    concat_dur = float(ffprobe_json(args.ffprobe, concat_path)["format"]["duration"])
    print(f"  拼接后时长 {concat_dur:.3f}s（计划 {total:.3f}s）")

    # 5) 烧字幕 + 最终编码（超过 20 MB 自动提升 CRF 重编）
    repo_out = Path(args.repo_out)
    if not repo_out.is_absolute():
        repo_out = REPO_ROOT / repo_out
    repo_out.parent.mkdir(parents=True, exist_ok=True)
    preview_out = Path(args.preview_out)
    preview_out.parent.mkdir(parents=True, exist_ok=True)

    print("[5/6] 烧录字幕并编码成片 …")
    crf_attempts = [args.crf] + [c for c in (25, 26, 27) if c > args.crf]
    chosen = None
    final_tmp = work_dir / "final.mp4"
    for crf in crf_attempts:
        burn_final(args.ffmpeg, concat_path, work_dir, crf, args.preset, final_tmp)
        size = final_tmp.stat().st_size
        print(f"  CRF {crf} / preset {args.preset} → {size / 1024 / 1024:.2f} MB")
        chosen = crf
        if size <= FOOTAGE_LIMIT_BYTES:
            break
    if final_tmp.stat().st_size > FOOTAGE_LIMIT_BYTES:
        raise RuntimeError(f"即使 CRF {chosen} 仍超过 20 MB：{final_tmp.stat().st_size} bytes")

    shutil.copyfile(final_tmp, repo_out)
    shutil.copyfile(final_tmp, preview_out)
    print(f"  仓库内成片：{repo_out}")
    print(f"  预览成片：  {preview_out}")

    # 6) 校验 + 抽帧
    report = {
        "takeDir": str(take_dir),
        "edl": [
            {k: v for k, v in c.items() if k in ("name", "kind", "start", "end", "speed", "out_start", "out_duration", "image")}
            for c in clips
        ],
        "plannedDuration": round(total, 3),
        "calibration": {
            "rawDuration": raw_duration,
            "closeStartRelMs": close_start_rel,
            "startLag": start_lag,
            "source": lag_source,
            "whiteSkip": {"loginClickSource": round(E("login_submit_click"), 3), "shellStartSource": round(shell_start, 3)},
        },
        "cuts": [{"from": a, "to": b} for a, b in gaps],
        "crf": chosen,
        "preset": args.preset,
        "outputs": {"repo": str(repo_out), "preview": str(preview_out)},
        "cues": [{"start": round(s, 3), "end": round(e, 3), "style": st, "text": tx} for s, e, st, tx in cue_rows],
        "qa": [
            {
                "outcome": (r.get("final") or {}).get("outcome"),
                "code": (r.get("final") or {}).get("code") or (r.get("error") or {}).get("code"),
                "route": (r.get("final") or {}).get("route"),
                "usage": r.get("usage"),
                "llm_attempts": r.get("llm_attempts"),
                "timing": r.get("timing"),
            }
            for r in timeline.get("qa") or []
        ],
    }
    exit_code = 0
    if not args.skip_verify:
        print("[6/6] 校验成片并按关键时间点抽帧 …")
        result = verify_output(args.ffprobe, repo_out, expect_repo_limit=True)
        report["verification"] = result
        preview_check = verify_output(args.ffprobe, preview_out, expect_repo_limit=False)
        report["previewVerification"] = {
            "duration": preview_check["duration"],
            "size_mb": preview_check["size_mb"],
            "problems": preview_check["problems"],
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result["problems"]:
            print("[verify] 未通过：")
            for p in result["problems"]:
                print("  - " + p)
            exit_code = 1
        else:
            print("[verify] 全部通过：h264 / yuv420p / 1920x1080 / 30fps / 时长 / 体积 / faststart")

        # 关键时间点抽帧（成片时间轴）
        def F(name, off=0.0):
            return to_final(evt(name) + off)

        fast_clips = {
            c["meta"]["wait_source"]: c for c in clips if c["kind"] == "src" and c.get("meta", {}).get("wait_source") and c["speed"] > 1
        }
        if "q1_wait" in fast_clips:
            wait_mid = (fast_clips["q1_wait"]["out_start"] + fast_clips["q1_wait"]["out_end"]) / 2
        else:
            wait_mid = (to_final(evt("q1_send") + 0.12) + to_final(evt("q1_final") + 0.14)) / 2
        frame_points = [
            ("01-title", 1.4),
            ("02-login", F("login_submit_click", 0.06)),
            ("03-q1-typing", F("q1_type_end", -0.05)),
            ("04-q1-wait", wait_mid),
            ("05-q1-answer", F("q1_final", 0.95)),
            ("06-q1-drawer", F("q1_drawer_loaded", 1.15)),
            ("07-q3-refusal", F("q3_refusal_shown", 1.30)),
            ("08-history", F("history_loaded", 1.30)),
            ("09-library", F("library_ready", 1.50)),
            ("10-outro", total - args.outro_sec / 2),
        ]
        frames = extract_qc_frames(args.ffmpeg, repo_out, args.qc_dir, frame_points)
        report["qcDir"] = str(args.qc_dir)
        report["qcFrames"] = frames
        print("[qc] 抽帧完成：")
        for p in frames:
            print("  " + p)

    report_path = take_dir / "build-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n构建报告：{report_path}")
    return exit_code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"[build_video] 失败：{exc}", file=sys.stderr)
        sys.exit(2)

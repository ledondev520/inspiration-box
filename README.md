# 灵感盒 · Inspiration Box

[![CI](https://img.shields.io/github/actions/workflow/status/ledondev520/inspiration-box/ci.yml?branch=main&style=flat-square&label=CI&color=1f4a2c)](https://github.com/ledondev520/inspiration-box/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-MIT-1f4a2c?style=flat-square)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-2f3e34?style=flat-square)](https://www.python.org/)
[![Frontend](https://img.shields.io/badge/Frontend-Zero--Build-2f3e34?style=flat-square)](#目录结构)
[![Cloud](https://img.shields.io/badge/GCP-Vertex%20AI%20%2B%20Colab%20GPU-1f4a2c?style=flat-square)](#如何把-gcp-费用与-colab-算力权益跑起来)
[![Frame Studio](https://img.shields.io/badge/Sister-飞幕%20Frame%20Studio-556b5d?style=flat-square)](https://github.com/ledondev520/frame-studio)

24/7 云端自动化知识选题、深度撰稿、杂志封面、Colab 无头 GPU 实验室与极简亮色阅读站。

灵感盒把 **GCP Vertex AI 抵扣金、Google Colab GPU 算力、NotebookLM Ultra 与 Google Drive** 串成一条零本机压力的全自动内容管线：自动从 `aihot.news` 与一手科技信源抓取热点，结合你的「划掉 / 收藏」行为迭代品味画像，用 Vertex AI 深度成稿并绘制 16:9 杂志封面，用 Colab L4/A100 GPU 构建多模态知识星图与音视频压测，最终以零构建亮色移动端网页呈现，并双向同步至 Obsidian。

姊妹开源项目：**[飞幕 (Frame Studio)](https://github.com/ledondev520/frame-studio)** —— 商业创意发散与 AI 视频 / 图像生成一体化工作台（共享 Flow 轻缓限频池与 Colab A100/H100 视频管线）。

---

## 一条命令直接拉起

本地体验仅需 **Python 3.11+**（零第三方依赖、无需 npm 构建），首次运行自动初始化示例内容与口令：

```bash
git clone https://github.com/ledondev520/inspiration-box.git
cd inspiration-box
chmod +x start.sh
./start.sh
```

启动后浏览器打开 `http://127.0.0.1:8780`，输入默认口令 `demo1234`（可通过 `BOX_PASSCODE=你的口令 BOX_PORT=8780 ./start.sh` 覆盖）即可直接浏览完整工作台与示例期次。

---

## 全链路架构（GCP Vertex AI + Colab GPU + 飞幕联动）

```mermaid
flowchart LR
  A["多源热点雷达\n(aihot.news / 科技信源)"] --> B["品味画像过滤\n(taste_profile.py)"]
  B --> C["Vertex AI 深度撰稿\n(gemini-4-neon 双项目池)"]
  C --> D["Vertex AI 杂志封面\n(gemini-nano-banana-2.1)"]
  C --> E["NotebookLM Ultra\n(深度播客 / 概览视频)"]
  F["Google Colab 无头 GPU\n(L4 / A100 实验室)"] --> G["知识星图 / VLM 质检\n开源 TTS / 音频母带 / 视频压测"]
  D --> H["发布器 (publish_box.py)\nWebP 优化 + manifest.json"]
  E --> H
  G --> H
  H --> I["灵感盒 Web 站\n(纯 Python HTTP + 零构建亮色前端)"]
  H --> J["Google Drive (rclone)\n<-> 本机 Obsidian 知识库"]
  I -- "划掉条目负反馈" --> K["purge_dismissed.py\n自动清理 + 更新品味画像"]
  K --> B
```

---

## 如何把 GCP 费用与 Colab 算力权益跑起来

核心原则：**廉价 1C2G VPS 只做轻量编排与网页托管，所有大模型推理、生图、向量化、音视频渲染全部交给 GCP 抵扣金与 Colab GPU。**

| 权益 / 资源 | 对应模块 | 用法与作用 | 实测参考费用 / 消耗 |
| :--- | :--- | :--- | :--- |
| **GCP Developer Cloud Credit**（Google AI Ultra 含 `$100 / 月`） | `pipeline/vertex_writer.py`、`pipeline/flow_studio.py` | 直连 Vertex AI `gemini-4-neon` 写稿 + `gemini-nano-banana-2.1` 16:9 杂志封面；通过 `vertex-pool.json` 配置双项目自动切换，避免单项目 429 中断 | 写稿均价约 **`$0.169 / 期`**；1K 封面约 **`$0.0666 / 张`**；按 240 期/月估算合计约 **`$53–56 / 月`**，完整落在 `$100 / 月` 抵扣金内 |
| **Google Colab Pro+ / AI Ultra Compute Units**（L4 / A100 无头 GPU） | `colab/` 全套 10 个脚本 + `web/private/gpu-lab.html` | 按需拉起无头 Colab GPU：跑 `BAAI/bge-m3 + Qwen2.5-VL-7B` 构建多模态知识星图、VLM 封面/成片自动质检、开源 TTS/音频母带、图生视频与实测实验室压测 | 仅在批处理任务运行时按分钟计 Compute Units，跑完立即释放，零闲置扣费 |
| **NotebookLM Ultra** | `pipeline/nlm_all_in.py` | 自动创建笔记本并生成长音频播客、视频概览、信息图与幻灯片 | 走订阅内权益，无额外按量费用 |
| **Google Drive (`rclone`)** | `pipeline/publish_box.py`、`pipeline/sync_obsidian_from_drive.sh` | 云端成品与原图自动归档到 Drive，本机定时增量拉取到 Obsidian，划掉条目同步双向清除 | 走 Google One / Ultra 附带大空间 |
| **飞幕共享 Flow 池（可选）** | `pipeline/feimu_flow.py`、`pipeline/flow_studio.py` | 与姊妹项目 [飞幕 (Frame Studio)](https://github.com/ledondev520/frame-studio) 联动，作为封面与短片的双向自动兜底通道 | 内置单账号 `8 次/小时` 轻缓限频，冷却期自动回退 Vertex AI |

> 注：上述单价基于生产环境账单日志的历史实测均值，仅供成本估算参考，实际计费请以 Google Cloud 与 Colab 官方实时定价为准。

### 3 步接通你自己的 GCP + Colab 云端管线

1. **开通 Vertex AI 并配置双项目容灾池**
   - 在 GCP Console 启用 `Vertex AI API`，创建 API Key（若有备用项目可一并填入实现 429 自动故障转移）。
   - 复制配置模板并填入你自己的项目 ID 与密钥（`chmod 600`，严禁提交进 Git）：
     ```bash
     cp deploy/env.example /etc/ultra-runner/env
     cp deploy/vertex-pool.json.example /etc/h3-studio/vertex-pool.json
     ```
2. **验证 Vertex AI 撰稿与杂志封面直连**
   ```bash
   set -a && source /etc/ultra-runner/env && set +a
   python3 pipeline/fresh_radar.py
   python3 pipeline/flow_studio.py --run 1 --skip-video --publish
   ```
3. **接入 Google Colab GPU 实验室（`colab/`）**
   - `colab/colab_obsidian_starmap.py`：在 Colab L4/A100 上生成全库多模态语义向量与聚类，输出 `starmap_data.json` 供网页端 `starmap.html` 交互探索。
   - `colab/colab_gpu_factory.py` + `colab/colab_oss_lab.py`：一键批量执行开源 TTS（`colab_oss_tts.py`）、音频母带（`colab_oss_audio_master.py`）、开源图生视频（`colab_oss_i2v.py` / `colab_oss_video.py`）与 VLM 质检（`colab_vlm_judge.py`），并将横向实测结果发布到 `gpu-lab.html`。
   - `colab/colab_external_ingest.py` + `colab/colab_multimodal_vault.py`：在 Colab GPU 上批量解析 PDF / PPT / 视频 / 图片并回写知识库索引。

---

## 目录结构

```text
inspiration-box/
├── start.sh                    # 一键本地启动脚本（自动生成示例期次与默认口令）
├── web/                        # 灵感盒 Web 后端（纯 Python 标准库）+ 零构建亮色前端 + 单测
│   ├── server.py               # HTTP 服务、口令门禁、单期分享、API 路由分发
│   ├── *_routes.py             # 想法收集、RAG 知识问答、私人播客 RSS、合集与实验室路由
│   ├── test_server.py          # 服务端全量回归测试
│   ├── test_spark.py           # 想法收集、链接解析与 SSRF 拦截安全测试
│   ├── private/*.html          # 鉴权后页面模板（知识问答、合集总览、GPU 实测实验室）
│   └── web/                    # 极简亮色前端（390px 移动优先、今日热点、播客播放器、GitHub Star）
├── pipeline/                   # 24/7 云端内容与多模态生产管线
│   ├── fresh_radar.py          # 多源热点雷达（含 aihot.news）与初筛打分
│   ├── taste_profile.py        # 基于划掉/收藏反馈的自学习品味画像
│   ├── vertex_writer.py        # Vertex AI gemini-4-neon 双项目池写稿引擎
│   ├── flow_studio.py          # Vertex AI gemini-nano-banana-2.1 封面直连 + 飞幕双向兜底
│   ├── feimu_flow.py           # 飞幕共享 Flow 池客户端
│   ├── nlm_all_in.py           # NotebookLM Ultra 音频/视频/信息图自动化
│   ├── publish_box.py          # 发布器（WebP 封面压缩、manifest.json 与 Drive 同步）
│   ├── purge_dismissed.py      # 划掉条目 10 分钟撤销缓冲后自动全链路清理
│   ├── run_cloud_cycle.py      # 云端定时周期编排器
│   └── sync_obsidian_from_drive.sh # Drive <-> Obsidian 双向增量同步
├── colab/                      # Google Colab 无头 GPU 算力管线（L4 / A100）
│   ├── colab_obsidian_starmap.py   # 多模态向量化与知识星图构建
│   ├── colab_multimodal_vault.py   # PDF/PPT/图片/视频多模态知识库解析
│   ├── colab_gpu_factory.py        # 无头 Colab GPU 工厂编排器
│   ├── colab_oss_lab.py            # 实测实验室（gpu-lab）多模型压测与对比
│   ├── colab_oss_tts.py            # 开源 GPU TTS 配音
│   ├── colab_oss_audio_master.py   # 开源音频母带处理
│   ├── colab_oss_i2v.py            # 开源图生视频（I2V）
│   ├── colab_oss_video.py          # 开源视频渲染管线
│   ├── colab_vlm_judge.py          # 视觉大模型自动质检打分
│   └── colab_external_ingest.py    # 外部长内容 GPU 转写摄取
└── deploy/                     # systemd / Nginx / 环境变量 / Vertex 双项目池配置模板
```

---

## 生产部署与自动化测试

```bash
# 运行全部后端与安全单测
python3 web/test_server.py
PYTHONPATH=pipeline python3 web/test_spark.py

# 前端 JS 语法检查
for f in web/web/*.js; do node --check "$f"; done
```

生产环境可直接参考 `deploy/surprise-box.service.example`、`deploy/ultra-runner-2h.timer.example`、`deploy/box-purge-dismissed.timer.example` 与 `deploy/nginx-box.conf.example` 在任意 Ubuntu 1C2G VPS 上部署。

## 安全与脱敏说明

- 本仓库不包含任何真实 API Key、访问口令、域名、私密笔记或用户数据。
- 所有外部服务地址、GCP 项目 ID、Obsidian 路径与 rclone 远端名称均通过环境变量注入（见 `deploy/env.example`）。

## License

[MIT](./LICENSE)

# 灵感盒 · Inspiration Box

[![CI](https://img.shields.io/github/actions/workflow/status/ledondev520/inspiration-box/ci.yml?branch=main&style=flat-square&label=CI&color=1f4a2c)](https://github.com/ledondev520/inspiration-box/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-MIT-1f4a2c?style=flat-square)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-2f3e34?style=flat-square)](https://www.python.org/)
[![Zero-Build](https://img.shields.io/badge/Frontend-Zero--Build-2f3e34?style=flat-square)](#目录)
[![GCP](https://img.shields.io/badge/GCP-Vertex%20AI%20%2B%20Colab%20GPU-1f4a2c?style=flat-square)](#gcp--colab-权益用法)
[![Frame Studio](https://img.shields.io/badge/Sister-飞幕%20Frame-556b5d?style=flat-square)](https://github.com/ledondev520/frame-studio)

24/7 云端自动化知识选题、Vertex AI 撰稿、16:9 杂志封面、Colab GPU 实验室与极简亮色阅读站。零前端构建、纯 Python 标准库，把 **GCP 抵扣金 + Colab GPU + NotebookLM Ultra + Obsidian** 串成全自动信息站。

## 一条命令启动

```bash
git clone https://github.com/ledondev520/inspiration-box.git && cd inspiration-box
./start.sh
```

打开 `http://127.0.0.1:8780`，默认口令 `demo1234`（首次自动写入 2 期示例卡，支持 `BOX_PASSCODE=... ./start.sh` 覆盖）。

## 全链路架构

```mermaid
flowchart LR
  R["热点雷达\n(aihot.news / 科技源)"] --> T["品味画像过滤\n(划掉即学习)"]
  T --> W["Vertex AI 撰稿\n(gemini-4-neon 双项目池)"]
  W --> C["Vertex AI 16:9 封面\n(Nano Banana 2.1)"]
  W --> N["NotebookLM Ultra\n(播客 / 概览视频)"]
  G["Colab L4/A100 GPU\n(星图 / VLM 质检 / 开源音视频)"] --> P["publish_box.py"]
  C & N --> P --> WEB["极简亮色 Web 站"] & OBS["Drive <-> Obsidian"]
  WEB -- "划掉条目" --> T
```

## GCP & Colab 权益用法

| 权益通道 | 跑什么 | 配置入口 | 实测参考消耗 |
| :--- | :--- | :--- | :--- |
| **GCP `$100/月` 抵扣金** | Vertex AI `gemini-4-neon` 写稿 + `Nano Banana 2.1` 16:9 封面（双项目 429 自动故障转移） | `deploy/vertex-pool.json.example` | 写稿约 `$0.169/期`、封面约 `$0.067/张`；240 期/月约 **`$53–56`** |
| **Colab Pro+ / Ultra GPU** | `colab/` 10 个无头脚本：多模态知识星图（`bge-m3 + Qwen2.5-VL`）、VLM 质检、开源 TTS/音频母带/视频压测 | `colab/colab_gpu_factory.py` | 仅批处理期消耗 Compute Units |
| **NotebookLM Ultra** | 深度播客音频、视频概览、信息图自动产出 | `pipeline/nlm_all_in.py` | 订阅内权益 |
| **Drive + Obsidian** | 云端成品自动归档并双向增量同步（划掉条目 10 分钟后全链路清除） | `deploy/env.example` | 附带云盘空间 |

上线自托管：复制 `deploy/env.example` 与 `deploy/vertex-pool.json.example` 填入个人 GCP 项目后，按 `deploy/*.example` 安装 systemd 与 Nginx 即可。

## 目录

| 路径 | 职责 |
| :--- | :--- |
| `start.sh` / `web/` | 一键启动、纯 Python HTTP 后端、零构建亮色移动端前端与单测 |
| `pipeline/` | 热点雷达、品味画像、Vertex AI 撰稿与封面、NotebookLM 与发布清理管线 |
| `colab/` | 10 个 Colab L4/A100 无头 GPU 脚本（知识星图、多模态入库、VLM 质检、音视频压测） |
| `deploy/` | 脱敏环境变量、双项目 Vertex 池、Nginx 与 systemd 定时模板 |

## 验证与许可

```bash
python3 web/test_server.py && PYTHONPATH=pipeline python3 web/test_spark.py
```

姊妹开源项目：[飞幕 (Frame Studio)](https://github.com/ledondev520/frame-studio) · [MIT License](LICENSE)

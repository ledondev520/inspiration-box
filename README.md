# 灵感盒 (Inspiration Box)

24/7 云端自动化知识选题、深度改写、杂志封面、播客/视频生产与极简亮色阅读站。

灵感盒是一套围绕 **Google Cloud Platform (GCP) 与 Google AI Ultra 订阅权益** 打造的个人/小团队补充信息站与知识资产工厂：它自动从 `aihot.news`、科技社区与一手信源抓热点，结合你的「划掉 / 收藏」反馈持续学习品味，再用 **Vertex AI** 深度撰稿与生成 16:9 杂志级封面，叠加 **NotebookLM Ultra / Cloud Run** 音频与视频管线，最终发布到极简零构建的移动端优先网页，并双向同步到 Google Drive 与 Obsidian。

姊妹开源项目：**[飞幕 (Frame Studio)](https://github.com/ledondev520/frame-studio)** —— 商业创意发散与 AI 视频/图像生成一体化工作台（可作为灵感盒的可选短片与视觉回退池）。

---

## 核心特性

- **多源热点雷达 + 今日热点面板 (`pipeline/fresh_radar.py`)**：自动抓取 `aihot.news`、科技社区与一手研究动态，网页端支持直接浏览、勾选和按兴趣筛选。
- **自学习品味画像 (`pipeline/taste_profile.py` + `pipeline/purge_dismissed.py`)**：在网页上「划掉」不感兴趣的条目后，经过 10 分钟误触撤销缓冲期自动全链路清理（站点、清单、Drive、Obsidian），并永久沉淀为负向过滤词与正向加权，越用越懂你。
- **Vertex AI 编辑部写稿引擎 (`pipeline/vertex_writer.py`)**：直连 Google Vertex AI `gemini-4-neon`（Medium thinking），支持双项目池故障转移与自动重试，输出「直觉问题标题 + 核心判断 + 拆解 + 落地动作 + 专属 16:9 英文封面提示词」。
- **Vertex AI 杂志封面直连 API (`pipeline/flow_studio.py`)**：直连 Vertex AI `gemini-nano-banana-2.1`（16:9 / 1K）约 16 秒出图，自带双项目池故障转移，并支持与飞幕（Frame Studio）双向兜底。
- **零构建极简亮色前端 (`web/web/`)**：纯原生 HTML / CSS / JS，无 npm / Webpack 打包，白天亮色、390px 手机端优先，内置口令门禁、私人播客 RSS、单期分享卡片、知识星图、全文检索与 AI 伴读。
- **云端到本机 Obsidian 闭环 (`pipeline/publish_box.py` + `pipeline/sync_obsidian_from_drive.sh`)**：云端生成即自动归档至 Google Drive（`rclone`）并增量同步至本机 Obsidian 知识库。

---

## GCP / Google AI Ultra 权益实战架构与成本玩法

灵感盒的核心设计理念是：**重算力与大模型调用全部上云，充分利用 Google AI Ultra 与 GCP 开发者权益，避免本机硬跑。**

```mermaid
flowchart LR
  A["多源热点雷达\n(aihot.news / 科技信源)"] --> B["品味画像过滤\n(taste_profile.py)"]
  B --> C["Vertex AI 写稿\n(gemini-4-neon 双项目池)"]
  C --> D["Vertex AI 杂志封面\n(gemini-nano-banana-2.1)"]
  C --> E["NotebookLM Ultra / Cloud Run\n(播客音频 / 概览视频)"]
  D --> F["发布器 (publish_box.py)\nWebP 优化 + manifest.json"]
  E --> F
  F --> G["灵感盒 Web 站\n(纯 Python HTTP + 零构建前端)"]
  F --> H["Google Drive (rclone)\n<-> Obsidian 知识库"]
  G -- "划掉条目反馈" --> I["purge_dismissed.py\n自动清理 + 更新品味画像"]
  I --> B
```

### 如何用好 GCP / Google AI Ultra 权益（实测参考）

1. **Google AI Ultra 自带的 `$100 / 月` GCP Developer Cloud Credit**
   - 在 GCP Console 开通 Vertex AI API，创建 API Key（或配置多项目池 `vertex-pool.json` 做主备 429 自动切换）。
   - **参考实测单价**（基于生产环境 `vertex_writer_usage.jsonl` 与 `vertex_image_usage.jsonl` 历史实跑统计，实际价格以 Google Cloud 官方实时价目表为准）：
     - `Vertex AI · gemini-4-neon`（Medium thinking 深度成稿）：均价约 **`$0.169 / 期`**
     - `Vertex AI · gemini-nano-banana-2.1`（16:9 1K 杂志封面）：约 **`$0.0666 / 张`**
   - 按每 3 小时 1 期（约 240 期/月）估算：写稿约 `$37–40 / 月` + 封面约 `$16 / 月` ≈ **`$53–56 / 月`**，可完整落在 `$100 / 月` 开发者抵扣金范围内。
2. **双项目 Vertex AI 故障转移池 (`deploy/vertex-pool.json.example`)**
   - 单个 GCP 项目在集中批量改写时偶发 HTTP 429；通过 `vertex-pool.json` 配置 2 个 GCP 项目（或主项目 + ADC 兜底），遇到 429/5xx 自动切换下一个项目并指数退避，实现批处理零中断。
3. **重媒体任务交给 NotebookLM Ultra / Colab GPU / Cloud Run**
   - 深度播客音频、视频概览由 `pipeline/nlm_all_in.py` 调度 NotebookLM Ultra 生成；需要额外视觉短片时可选对接开源姊妹项目 [飞幕 (Frame Studio)](https://github.com/ledondev520/frame-studio)（含单账号轻缓限频与冷却自动切 API 溢出）。

---

## 目录结构

```text
inspiration-box/
├── web/                  # 灵感盒 Web 后端（纯 Python 标准库）+ 零构建亮色前端 + 单测
│   ├── server.py         # HTTP 服务、口令登录、分享页、API 路由分发
│   ├── *_routes.py       # 想法收集、RAG 检索、播客 RSS、合集、实验页路由
│   ├── test_server.py    # 服务端与接口回归测试
│   ├── test_spark.py     # 想法收集与链接解析安全测试（含 SSRF 拦截）
│   └── web/              # index.html / styles.css / app.js / radar.js 等静态资源
├── pipeline/             # 24/7 云端生产管线
│   ├── fresh_radar.py    # 热点雷达与初筛打分
│   ├── taste_profile.py  # 划掉/保留偏好自学习引擎
│   ├── vertex_writer.py  # Vertex AI gemini-4-neon 撰稿引擎
│   ├── flow_studio.py    # Vertex AI gemini-nano-banana-2.1 封面 + 飞幕兜底
│   ├── feimu_flow.py     # 飞幕共享池客户端
│   ├── publish_box.py    # 站点发布与 WebP 媒体打包
│   ├── purge_dismissed.py# 已划掉条目自动清理与画像回灌
│   ├── run_cloud_cycle.py# 云端定时周期编排脚本
│   └── sync_obsidian_from_drive.sh # Google Drive -> 本机 Obsidian 同步
└── deploy/               # systemd / Nginx / 环境变量 / Vertex 池配置模板
```

---

## 5 分钟快速开始

### 1. 本地启动 Web 站预览

需要 Python 3.11+（Web 服务零第三方强依赖，仅使用 Python 标准库）：

```bash
git clone https://github.com/ledondev520/inspiration-box.git
cd inspiration-box

# 跑通全部后端单测
python3 web/test_server.py
python3 web/test_spark.py

# 启动本地开发服务（默认监听 127.0.0.1:8780）
mkdir -p /tmp/ibox-data/published
echo '{"meta":{"updated_at":"2026-01-01T00:00:00+08:00"},"items":[]}' > /tmp/ibox-data/published/manifest.json
BOX_DATA_DIR=/tmp/ibox-data BOX_PASSCODE=demo1234 python3 web/server.py
```

浏览器打开 `http://127.0.0.1:8780`，输入口令 `demo1234` 即可体验完整界面。

### 2. 配置 GCP Vertex AI 与云端定时生产

1. 复制环境变量与双项目池模板并填入你自己的 GCP 项目与密钥（**切勿提交真实密钥进 Git**）：
   ```bash
   cp deploy/env.example /etc/ultra-runner/env
   cp deploy/vertex-pool.json.example /etc/h3-studio/vertex-pool.json
   ```
2. 测试 Vertex AI 封面直连生成：
   ```bash
   set -a && source /etc/ultra-runner/env && set +a
   python3 pipeline/flow_studio.py --run 1 --skip-video --publish
   ```
3. 按需安装 `deploy/` 下的 `surprise-box.service.example`、`ultra-runner-2h.timer.example`、`box-purge-dismissed.timer.example` 和 `nginx-box.conf.example` 即可在任意一台 1C2G Ubuntu VPS 上 24/7 自动运行。

---

## 安全与脱敏说明

- 本开源仓库不包含任何真实 API Key、访问口令、域名、私密笔记或用户数据。
- 所有外部服务地址、GCP 项目 ID、Obsidian 路径和 rclone 远端名称均通过环境变量注入（详见 `deploy/env.example`）。
- 建议将 `server.py` 置于 Nginx HTTPS 反向代理后，并设置强口令与独立的 `BOX_SYNC_TOKEN`。

## License

[MIT](./LICENSE)

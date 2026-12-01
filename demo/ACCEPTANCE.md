# 验收证据 · feedlens 求职作品集「一键演示 + 公网可访问」

日期：2026-12-01。任务来源：总幕僚作品集演示单（五项验收）。
口径：不真发布公网、不 push（交守器）；容器均为本地实测。

- 在线演示：https://star-nebula.github.io/FeedLens_Agent/

## 五项验收

1. 干净环境一条命令起：`demo.cmd`（`FEEDLENS_OFFLINE=1`）实测 exit 0、不联网、约 21s 生成 `demo_out` 简报。
2. 主流程可点通：UI（端口 8501）跑通 采集 33 → 去重 → 排序 → 离线简报，质量分 0.92。（2026-11-30 当时记录的采集 33 条；该数随当日 RSS 浮动，2026-12-01 复验为 collected=30、ranked=10、quality=0.92。）
3. 失败路径不静默：LLM 不可用时打印「⚠ 未取得可用 AI 输出，改用离线确定性简报」；`mcp_servers/push_server.py`、`search_server.py` 补 `sys.path` 后不再 `ModuleNotFoundError`。
4. 物料：`demo/media/` 4 张截图 + `feedlens-demo.mp4`(2:15)；README Quick Start（UI/容器/10 行内发布步骤）。
5. 容器：

```bash
docker build --build-arg BASE_IMAGE=docker.1ms.run/library/python:3.12-slim -t feedlens-demo .
docker run -d --name fl-test -p 18501:8501 feedlens-demo
# docker inspect 显示 healthy；curl 127.0.0.1:18501/_stcore/health -> 200
```

构建源：torch 走 `mirrors.aliyun.com/pytorch-wheels/cpu`（cp312 cpu 轮），其余依赖走 tuna；HF 模型经 `hf-mirror.com` 预下载。

## 复验（2026-12-01 12:26–12:45，被验提交 `688c517`，验收官 L2 真机）

干净副本：`git clone E:\Projects\personal\feedlens` → `%TEMP%\acc4\fl`（HEAD `688c517`、`git status --porcelain` 空、无 `data/*.db`、无 `.venv-demo`）。
解释器：`C:\Users\stars\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe`（3.12.13）建 venv，`pip install -r requirements.txt` exit 0，装得 numpy 2.5.5 / pandas 3.1.2 —— README 新写的 3.12 下限属实。

1. **干净副本按 README 能起 UI：通过。** `.\ui.cmd` → `Uvicorn server started on :::8501`，`GET /` 200、`GET /_stcore/health` 200 `ok`；stderr 只有 Uvicorn 一行，`server.fileWatcherBlacklist` 那条非法配置警告已消失。首页在 Goal 设置里存 `AI Agent、LLM 应用与知识管理` 后点「🚀 立即运行」→ 提示「管线已后台启动」，`data/pipeline.log` 记 `[pipeline] 完成: collected=30, ranked=10, quality=0.92`、总耗时 5.43s；回首页出现 `2026-12-01 12:37:01 | 离线简报：…| 质量分：0.92`。`ui.cmd` 启动前已幂等建库（12 张表，含 `briefs`/`users`）。
2. **8501 被占时给人话：通过。** 8501 被外部实例占用时 `.\ui.cmd` → `EXITCODE=3`，stdout 五行 `[ui] port 8501 is already in use.` + 换端口的完整示例命令 + `netstat -ano | findstr :8501`，stderr 为空，不再出现 Streamlit 原话 `Port 8501 is not available`。
3. **页面数字与实际跑不一致：通过。** 线上 `https://star-nebula.github.io/FeedLens_Agent/` 正文已无 `采集 N 条` / `质量分 0.xx` 写死，改为「采集/排序条数与质量分会随源站当日内容浮动……实际条数以当次运行显示为准」。附注：本次实跑 5.43s，页面写「通常 20–60 秒内出简报」，偏保守但不矛盾。
4. **Python 版本三种说法矛盾：通过（有遗留）。** README 徽章 `3.12+`、README「环境要求」`3.12+`、`requirements.txt` 注释 `3.12+`、`docs/index.html` 页脚 `Python 3.12+`、`Dockerfile` `python:3.12-slim` 已一致。**遗留**：`docs/FeedLens_Showcase.html` 页脚仍写 `Python 3.13+`，该页公网仍可达（`/FeedLens_Showcase.html` 200），但首页已不再链接它。

证据文件（本目录）：`ui8501.log`、`ui8501.err.log`（判据 1）、`uicmd-busy.log`、`uicmd-busy.err.log`（判据 2）、`pipeline.log`（判据 1 的管线原文）、`ui-home-8501.png`（判据 1 截图：首页含 12:37:01 简报与质量分 0.92）。

## 其它

- 单元/集成验证：`verify.cmd` 24 通过 / 0 失败。
- 相关提交：`b1f9943`（离线三处静默修复）、`ea2e0fc`（文档+容器）、`7a89469`（物料）、`abc1dc1`/`dc0e6a4`/`b91e83b`（容器构建源修正）、`637f651`（Pages 入口）、`889a866`（.nojekyll + README 链接）。
- 页面：`docs/index.html`（以 `docs/FeedLens_Showcase.html` 为底，补运行演示段）。

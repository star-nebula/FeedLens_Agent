# 验收证据 · feedlens 求职作品集「一键演示 + 公网可访问」

日期：2026-12-01。任务来源：总幕僚作品集演示单（五项验收）。
口径：不真发布公网、不 push（交守器）；容器均为本地实测。

- 在线演示：https://star-nebula.github.io/FeedLens_Agent/

## 五项验收

1. 干净环境一条命令起：`demo.cmd`（`FEEDLENS_OFFLINE=1`）实测 exit 0、不联网、约 21s 生成 `demo_out` 简报。
2. 主流程可点通：UI（端口 8511）跑通 采集 33 → 去重 → 排序 → 离线简报，质量分 0.92。
3. 失败路径不静默：LLM 不可用时打印「⚠ 未取得可用 AI 输出，改用离线确定性简报」；`mcp_servers/push_server.py`、`search_server.py` 补 `sys.path` 后不再 `ModuleNotFoundError`。
4. 物料：`demo/media/` 4 张截图 + `feedlens-demo.mp4`(2:15)；README Quick Start（UI/容器/10 行内发布步骤）。
5. 容器：

```bash
docker build --build-arg BASE_IMAGE=docker.1ms.run/library/python:3.12-slim -t feedlens-demo .
docker run -d --name fl-test -p 18501:8501 feedlens-demo
# docker inspect 显示 healthy；curl 127.0.0.1:18501/_stcore/health -> 200
```

构建源：torch 走 `mirrors.aliyun.com/pytorch-wheels/cpu`（cp312 cpu 轮），其余依赖走 tuna；HF 模型经 `hf-mirror.com` 预下载。

## 其它

- 单元/集成验证：`verify.cmd` 24 通过 / 0 失败。
- 相关提交：`b1f9943`（离线三处静默修复）、`ea2e0fc`（文档+容器）、`7a89469`（物料）、`abc1dc1`/`dc0e6a4`/`b91e83b`（容器构建源修正）、`637f651`（Pages 入口）、`889a866`（.nojekyll + README 链接）。
- 页面：`docs/index.html`（以 `docs/FeedLens_Showcase.html` 为底，补运行演示段）。

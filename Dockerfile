# FeedLens 离线演示容器：一条命令起 Streamlit，确定性 LLM（无需 API Key）。
# 构建: docker build -t feedlens-demo .
# 运行: docker run --rm -p 8501:8501 feedlens-demo
# 基底可用 --build-arg 覆盖（国内拉不到 docker.io 时可换镜像站或本地已有 tag）
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    FEEDLENS_OFFLINE=1 \
    HF_HUB_DISABLE_PROGRESS_BARS=1 \
    HF_HOME=/opt/hf-cache \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app

COPY requirements.txt .
# 先单独装 CPU 版 torch：从阿里云 pytorch-wheels 镜像找 cp312 cpu 轮（快且非 CUDA），
# 依赖项从国内 pypi 镜像装；requirements 里的 torch 已满足会自动跳过。
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG TORCH_FIND_LINKS=https://mirrors.aliyun.com/pytorch-wheels/cpu
RUN pip install --find-links ${TORCH_FIND_LINKS} --index-url ${PIP_INDEX_URL} \
    --retries 10 --timeout 120 "torch>=2.12,<3"
# 其余依赖走国内镜像（可用 --build-arg PIP_INDEX_URL 覆盖），下载重试扛住间歇断连
RUN pip install --index-url ${PIP_INDEX_URL} \
    --retries 10 --timeout 120 -r requirements.txt

# 预下载中文向量模型，运行期不再联网（embedding.py 默认 HF_HUB_OFFLINE=1）
# 缓存落在 HF_HOME=/opt/hf-cache 并放开读权限：运行用户 feedlens 非 root，
# 若留在 /root/.cache 会读不到，管线会退化成 collected=0/ranked=0。
# 国内可用镜像拉 HF：--build-arg HF_ENDPOINT=https://hf-mirror.com（默认即此）
ARG HF_ENDPOINT=https://hf-mirror.com
ENV HF_ENDPOINT=${HF_ENDPOINT}
RUN mkdir -p "${HF_HOME}" \
    && python -c "import os; os.environ.pop('HF_HUB_OFFLINE', None); from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-zh-v1.5')" \
    && chmod -R a+rX "${HF_HOME}"

COPY . .

RUN useradd --create-home --shell /usr/sbin/nologin feedlens \
    && mkdir -p /app/data /app/demo_out \
    && chmod +x /app/docker-entrypoint.sh \
    && chown -R feedlens:feedlens /app
USER feedlens

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3).read()"

# 入口先幂等建库（data/*.db 不进 git），再起 Streamlit
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["python", "-m", "streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]

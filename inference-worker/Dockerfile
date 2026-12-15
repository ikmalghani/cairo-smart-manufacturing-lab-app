# syntax=docker/dockerfile:1
FROM python:3.11-slim-bookworm

# uv installs packages in parallel and uses a cache that BuildKit keeps between builds.
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy \
    UV_CACHE_DIR=/root/.cache/uv

# 1. System packages
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 2. torch and torchvision only. This layer depends only on TORCH_INDEX, so editing requirements.txt, the assets
#    script or the app code does not download torch again.
#
#    torch comes first, from TORCH_INDEX, so that installing Ultralytics afterwards keeps it.
#    The default is CUDA 12.8. Blackwell GPUs (RTX 50 series, sm_120) need CUDA 12.8 wheels, which start with PyTorch 2.7;
#    the CUDA 12.4 index ends at 2.6.0 and has no sm_120 kernels.
#    CPU only:  --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cpu
#    Plain PyPI torch: --build-arg TORCH_INDEX=
#
#    The first build after this change downloads torch once more, because the cache is new. Later builds reuse it.
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu128
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    if [ -n "$TORCH_INDEX" ]; then uv pip install --system torch torchvision --index-url "$TORCH_INDEX"; \
    else uv pip install --system torch torchvision; fi

# 3. The other Python packages and Ultralytics. The torch index is added as an extra index, so a dependency of
#    Ultralytics never swaps the CUDA torch for the PyPI build.
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    if [ -n "$TORCH_INDEX" ]; then \
        uv pip install --system -r requirements.txt ultralytics==8.3.49 --extra-index-url "$TORCH_INDEX" --index-strategy unsafe-best-match; \
    else \
        uv pip install --system -r requirements.txt ultralytics==8.3.49; \
    fi

# 4. Weights and the font that Ultralytics would otherwise download during a run.
COPY fetch_assets.py /tmp/fetch_assets.py
RUN python /tmp/fetch_assets.py && rm /tmp/fetch_assets.py

# 5. App code
COPY app /app/app
LABEL torch.index=$TORCH_INDEX
ENV DATA_DIR=/data \
    MODEL_PATH=/data/models/detector.pt \
    WEIGHTS_DIR=/opt/weights \
    YOLO_CONFIG_DIR=/opt/yolo \
    TRAIN_STALL_SECONDS=300
EXPOSE 8095
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8095"]

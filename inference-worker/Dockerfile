FROM python:3.11-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .

# torch comes first, from TORCH_INDEX, so that installing Ultralytics afterwards keeps it. Installing torch after
# Ultralytics would do nothing, because pip treats the PyPI build that Ultralytics pulled in as already satisfying it.
#
# The default is CUDA 12.8. Blackwell GPUs (RTX 50 series, sm_120) need CUDA 12.8 wheels, which start with PyTorch 2.7;
# the CUDA 12.4 index ends at 2.6.0 and has no sm_120 kernels.
# CPU only:  --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cpu
# Plain PyPI torch: --build-arg TORCH_INDEX=
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu128
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ -n "$TORCH_INDEX" ]; then pip install --no-cache-dir torch torchvision --index-url "$TORCH_INDEX"; \
       else pip install --no-cache-dir torch torchvision; fi \
    && pip install --no-cache-dir ultralytics==8.3.49

# Weights and the font that Ultralytics would otherwise download during a run.
COPY fetch_assets.py /tmp/fetch_assets.py
RUN python /tmp/fetch_assets.py && rm /tmp/fetch_assets.py

COPY app /app/app
ENV DATA_DIR=/data \
    MODEL_PATH=/data/models/detector.pt \
    WEIGHTS_DIR=/opt/weights \
    YOLO_CONFIG_DIR=/opt/yolo \
    TRAIN_STALL_SECONDS=300
EXPOSE 8095
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8095"]

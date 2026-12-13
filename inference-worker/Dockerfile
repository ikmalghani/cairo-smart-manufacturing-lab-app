FROM python:3.11-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .

# CPU image installs Ultralytics and the default CPU torch wheel.
# GPU image: pass a CUDA wheel index so torch is installed first.
#   docker compose build --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu124
ARG TORCH_INDEX=
ARG INSTALL_VISION=1
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$INSTALL_VISION" = "1" ]; then pip install --no-cache-dir ultralytics==8.3.49; fi \
    && if [ -n "$TORCH_INDEX" ]; then pip install --no-cache-dir torch torchvision --index-url "$TORCH_INDEX"; fi

COPY app /app/app
ENV DATA_DIR=/data \
    MODEL_PATH=/data/models/detector.pt
EXPOSE 8095
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8095"]

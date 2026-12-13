FROM python:3.11-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements-vision.txt ./

# INSTALL_VISION=1 adds Ultralytics so the Pi can score frames locally.
# INSTALL_VISION=0 keeps the image to the camera, GPIO, and MQTT agent.
ARG INSTALL_VISION=1
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir opencv-python-headless==4.10.0.84 \
    && if [ "$INSTALL_VISION" = "1" ]; then pip install --no-cache-dir -r requirements-vision.txt; fi

COPY app /app/app
ENV PI_DATA=/data
EXPOSE 8090
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]

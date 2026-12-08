FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    CONFIG_DIR=/config

# Pin the library versions. uptime-kuma-api 1.2.1 supports Uptime Kuma 1.23.x.
RUN pip install --no-cache-dir \
    uptime-kuma-api==1.2.1 \
    docker==7.1.0 \
    flask==3.0.3 \
    waitress==3.0.0

WORKDIR /app
COPY sync.py webui.py kuma-sync.png /app/

EXPOSE 8585
CMD ["python", "/app/webui.py"]

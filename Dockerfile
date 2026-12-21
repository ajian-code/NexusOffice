ARG IMAGE_REGISTRY=docker.m.daocloud.io
FROM ${IMAGE_REGISTRY}/library/python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS python-base

FROM python-base AS web
WORKDIR /service
RUN sed -i 's|http://deb.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends libnfs14 smbclient \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --index-url https://pypi.tuna.tsinghua.edu.cn/simple --timeout 60 \
    --no-cache-dir --disable-pip-version-check --require-hashes -r requirements.txt
COPY app.py .
COPY nexus ./nexus
COPY templates ./templates
COPY static ./static
RUN useradd --uid 10001 --create-home presentation && mkdir /data && chown presentation:presentation /data
USER presentation
ENV DATA_DIR=/data
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--forwarded-allow-ips=*", "--no-access-log"]

FROM node:22-bookworm-slim AS ui-build
WORKDIR /src
COPY front/dhu-Journal-app/package*.json ./
RUN npm ci --no-audit --no-fund
COPY front/dhu-Journal-app/ ./
RUN npm run build

FROM nginx:stable-alpine AS web
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=ui-build /src/dist/ /usr/share/nginx/html/

FROM python:3.11-slim-bookworm AS core
WORKDIR /app/backend
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN pip install --no-cache-dir 'openjiuwen[sqlite]==0.1.10' python-docx flask && python -c "from openjiuwen.core.runner.runner import Runner"
COPY backend/ ./
CMD ["python","agent_core_service.py"]

FROM python:3.11-slim-bookworm AS backend
WORKDIR /app/backend
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TOKENIZERS_PARALLELISM=false
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libmagic1 fonts-noto-cjk && rm -rf /var/lib/apt/lists/*
COPY deploy/requirements-linux.txt /tmp/requirements-linux.txt
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.8.0 && pip install --no-cache-dir -r /tmp/requirements-linux.txt && pip check
COPY backend/ ./
COPY quinex-tester/ /app/quinex-tester/
COPY deploy/bootstrap.py /app/backend/deploy_bootstrap.py
CMD ["gunicorn","--bind","0.0.0.0:5000","--workers","1","--threads","4","--timeout","1800","--access-logfile","-","app:app"]

FROM node:22-alpine AS frontend
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EVENTRELAY_FRONTEND_DIST=/app/frontend/dist
WORKDIR /app
COPY backend/ /app/backend/
RUN pip install --no-cache-dir /app/backend \
    && useradd --system --uid 10001 --create-home eventrelay \
    && chown eventrelay:eventrelay /app
COPY --from=frontend --chown=eventrelay:eventrelay /build/frontend/dist/ /app/frontend/dist/
USER eventrelay
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=4)"
CMD ["uvicorn", "eventrelay.main:app", "--host", "0.0.0.0", "--port", "8000"]

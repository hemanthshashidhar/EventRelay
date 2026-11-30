FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt && python -m pip check
COPY . .
USER 65532:65532
CMD ["uvicorn","eventrelay.api:app","--host","0.0.0.0","--port","8000","--no-access-log"]

FROM runtime AS checks
USER root
RUN python -m pip install --no-cache-dir -r requirements-dev.txt && python -m pip check
USER 65532:65532

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src:/app

WORKDIR /app

RUN pip install --no-cache-dir \
    google-genai \
    fastapi \
    "uvicorn[standard]" \
    pydantic \
    pydantic-settings \
    httpx

COPY src/nexus/ai ./src/nexus/ai
COPY web_backend ./web_backend
COPY web_frontend ./web_frontend

EXPOSE 8000

CMD ["uvicorn", "web_backend.main:app", "--host", "0.0.0.0", "--port", "8000"]

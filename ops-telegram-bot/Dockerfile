FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    SALES_DB_PATH=/app/data/sales.sqlite3

WORKDIR /app

COPY ops-telegram-bot/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

COPY ops-telegram-bot ./ops-telegram-bot
COPY bongo ./bongo
COPY nexora_agents.py ./nexora_agents.py
COPY nexora_model_adapter.py ./nexora_model_adapter.py

USER appuser
WORKDIR /app/ops-telegram-bot
VOLUME ["/app/data"]
CMD ["python", "bot.py"]

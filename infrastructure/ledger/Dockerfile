FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && useradd --uid 10001 --create-home ledger

COPY adapter.py /app/adapter.py
USER 10001:10001

ENTRYPOINT ["python", "/app/adapter.py"]

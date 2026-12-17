FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y \
    libpq-dev gcc libgeos-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip setuptools wheel
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Hebrew sentiment model, built by the deploy workflow into backend/models (missing: word lists)
ENV STATEMENTS_SENTIMENT_MODEL_DIR=/app/models/sentiment-he

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

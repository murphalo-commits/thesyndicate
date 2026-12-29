FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py odds_tracker.py novig_v3_fetcher.py ./
COPY index.html mobile_odds_hub.html parlay_calculator_mobile.html ./
COPY manifest.json icon.png icon-512.png apple-touch-icon.png mobile_data.json ./

ENV PORT=8080
ENV PYTHONUNBUFFERED=1

CMD exec gunicorn --bind :$PORT --workers 1 --threads 8 --timeout 180 server:app

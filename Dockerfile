FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /app/data && chmod -R 777 /app/data

ENV PORT=8080
ENV DB_PATH=/app/data/dota_sud.db
EXPOSE 8080

CMD ["python", "bot.py"]

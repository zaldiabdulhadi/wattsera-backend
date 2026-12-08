FROM python:3.10-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 5000

ENV PORT=5000
ENV DB_PATH=/app/data.db
ENV DATASET_CSV=auto

CMD ["./run.sh"]

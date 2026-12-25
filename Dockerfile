FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static
COPY data ./data
COPY scripts ./scripts
COPY README.md ARCHITECTURE.md WALKTHROUGH.md eval_results.json ./
ENV PORT=8000 HOST=0.0.0.0 TWIGGY_DB_PATH=/app/data/twiggy.db
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]

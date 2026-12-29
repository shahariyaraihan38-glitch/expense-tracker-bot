FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
ENV BOT_MODE=webhook PORT=8000
EXPOSE 8000
CMD ["python", "-m", "app.main"]

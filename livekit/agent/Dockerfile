# Jarvis agent image for LiveKit Cloud (built by `lk agent create` / `lk agent deploy`)
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
RUN useradd --create-home appuser && chown -R appuser /app
USER appuser
CMD ["python", "agent.py", "start"]

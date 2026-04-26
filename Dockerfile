FROM python:3.12-slim

# Install ffmpeg + ffprobe
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot.py processor.py ./

# Temp files directory
RUN mkdir -p /tmp/gluevidbot

ENV PYTHONUNBUFFERED=1

CMD ["python", "bot.py"]

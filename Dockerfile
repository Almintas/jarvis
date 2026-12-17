# Jarvis serveris debesyje (JARVIS_ROLE=cloud): veikia ir išjungus kompiuterį.
# Paleidimas ir nustatymai: README.md skyrius „Serveris debesyje“.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Europe/Vilnius \
    JARVIS_ROLE=cloud \
    JARVIS_DATA_DIR=/data \
    JARVIS_LOG_FILE=/data/logs/actions.jsonl \
    JARVIS_LOG_DIR=/data/logs \
    HOME=/data

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY jarvis ./jarvis
COPY config ./config

# Ne root vartotojas; /data – nuolatinis diskas (atmintis, užrašai, priminimai, žurnalas)
RUN useradd --create-home jarvis && mkdir -p /data && chown jarvis /data
USER jarvis
VOLUME ["/data"]

EXPOSE 8080
ENV PORT=8080
CMD ["python", "-m", "jarvis.server"]

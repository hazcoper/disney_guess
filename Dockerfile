FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1
# The HTTPS proxy reaches us through Docker's network, not from 127.0.0.1. Without
# this its headers are ignored, and live connections over HTTPS are refused.
ENV FORWARDED_ALLOW_IPS=*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./
COPY data/catalog.json data/
COPY static static
COPY templates templates

# The app only writes to the frame cache.
RUN useradd --system --create-home --uid 10001 app && mkdir data/frames && chown app data/frames
USER app

EXPOSE 5050
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:5050/', timeout=4)"]

# One worker, because rooms live in its memory. Each player holds a thread.
CMD ["gunicorn", "-w", "1", "--threads", "100", "-b", "0.0.0.0:5050", "app:app"]

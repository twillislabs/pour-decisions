# Some dependencies (cffi, httptools, uvloop) ship no wheels for 32-bit ARM
# (Raspberry Pi armv7l), so pip compiles them: do that in a build stage that
# has a compiler and copy only the installed packages into the runtime image.
FROM python:3.15-slim AS build
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libffi-dev \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.15-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 BARSYS_DATA=/data
WORKDIR /app
COPY --from=build /install /usr/local
COPY app.py .
COPY barsys ./barsys
COPY static ./static
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]

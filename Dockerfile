# EmploymentMaxxing in a container (optional; the launchers in scripts/ are the normal way to run it).
#
#   docker build -t employmentmaxxing .
#   docker run --rm -p 127.0.0.1:8765:8765 -v employmentmaxxing-data:/data employmentmaxxing
#
# Then open http://127.0.0.1:8765. Publish the port on 127.0.0.1 only, as above: inside the
# container the app has to listen on every interface, so it shows its "reachable from other
# computers" warning; publishing on 127.0.0.1 is what keeps it private to this computer.
# Your data lives in the "employmentmaxxing-data" volume; keys go in /data/.env as usual.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 EMPLOYMENTMAXXING_DATA_DIR=/data PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY config ./config
COPY src ./src
RUN uv sync --locked --no-dev

RUN useradd --create-home --uid 1000 app && mkdir -p /data && chown app /data
USER app
VOLUME ["/data"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health')"
CMD ["uv", "run", "--no-sync", "employmentmaxxing", "serve", "--host", "0.0.0.0", "--port", "8765", "--i-understand-this-exposes-my-data"]

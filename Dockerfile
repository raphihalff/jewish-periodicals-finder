# Jewish Periodicals Finder (beta) -- web tool container.
# Python 3.12 + YAZ (zoomsh, for the Z39.50 catalogs: Columbia, Cornell, Library of Congress).
FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends yaz \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY holdings_search ./holdings_search
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
# One worker: search jobs run on an in-process queue.
# Runs on the host's network (the server's firewall blocks Docker's bridge), so listen on
# localhost only: reachable through the web server's proxy, not from outside.
CMD ["uvicorn", "holdings_search.web.app:app", "--host", "127.0.0.1", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1"]

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APPLICANT_DATA_DIR=/private
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libnss3 libnspr4 libdbus-1-3 libatk1.0-0 libatk-bridge2.0-0 libatspi2.0-0 libx11-6 libxcomposite1 libxdamage1 libxext6 libxfixes3 libxrandr2 libgbm1 libxcb1 libxkbcommon0 libasound2 && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . 'playwright>=1.50,<2' && python -m playwright install chromium
RUN useradd --create-home --uid 10001 scout && mkdir /private && chown scout:scout /private
USER scout
CMD ["scout-applicant", "worker"]

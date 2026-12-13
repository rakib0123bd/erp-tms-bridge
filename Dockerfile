# NOTE: this image has NOT been built or run in the development environment (Docker was not
# available there). It is built and smoke-tested only by the CI workflow.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ERPTMS_BRIDGE_HOME=/app
WORKDIR /app

COPY pyproject.toml requirements.txt README.md LICENSE ./
COPY src ./src
COPY schemas ./schemas
COPY mappings ./mappings
COPY templates ./templates
COPY data/sample ./data/sample
RUN pip install --no-cache-dir -e .

RUN useradd --create-home bridge && chown -R bridge /app
USER bridge
EXPOSE 8000
# DATABASE_URL selects the database (PostgreSQL in docker-compose.yml; SQLite file if unset).
CMD ["uvicorn", "erptmsbridge.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]

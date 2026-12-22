FROM python:3.13-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY lead_intake ./lead_intake
RUN pip install --no-cache-dir .

# Mount a volume at /app/data: it holds the database and the CSV file.
RUN useradd --create-home app && mkdir data && chown app data
USER app

EXPOSE 8000
CMD ["python", "-m", "lead_intake", "serve", "--host", "0.0.0.0"]

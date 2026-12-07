FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[api]" && useradd --create-home brainhub
USER brainhub
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "brainhub.api.app:app", "--host", "0.0.0.0", "--port", "8000"]

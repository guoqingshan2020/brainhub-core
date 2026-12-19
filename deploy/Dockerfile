ARG BRAINHUB_PYTHON_BASE_IMAGE
FROM ${BRAINHUB_PYTHON_BASE_IMAGE}
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[platform,parsers,object-storage]" && useradd --uid 1000 --create-home brainhub && mkdir /objects && chown brainhub:brainhub /objects
USER brainhub
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "brainhub.api.app:app", "--host", "0.0.0.0", "--port", "8000"]

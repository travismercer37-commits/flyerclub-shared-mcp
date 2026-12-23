FROM python:3.12-slim
WORKDIR /app
COPY server.py .
ENV PORT=8000 DATABASE_PATH=/data/shared.db
CMD ["python","server.py"]

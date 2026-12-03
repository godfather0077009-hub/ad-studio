FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir pillow
COPY server.py ./
COPY static ./static
RUN mkdir -p jobs uploads
ENV PORT=8090
EXPOSE 8090
CMD ["python3", "server.py"]

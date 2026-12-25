FROM python:3.12-slim
WORKDIR /app
COPY app.py planner.py ./
COPY static static
USER 1000:1000
CMD ["python3", "app.py"]

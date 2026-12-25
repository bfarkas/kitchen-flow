FROM python:3.12-slim
WORKDIR /app
COPY app.py week.py shop.py delivery.py planner.py names.py seed_names.py food_names.json ./
COPY static static
USER 1000:1000
CMD ["python3", "app.py"]

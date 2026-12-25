FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
RUN mkdir -p app/static
COPY index.html app/static/index.html
COPY data data
ENV DB_PATH=/tmp/twiggy.db PORT=8000
CMD ["sh", "-c", "uvicorn app.main:create_app --factory --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips='*'"]

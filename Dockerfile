FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
# psycopg too: on Fly.io the captures go to Postgres (DATABASE_URL).
RUN pip install --no-cache-dir -r requirements.txt "psycopg[binary]>=3.2"
COPY tracker.py chart.py chart_template.html ./
# The event to track comes from TRACK_EVENT, set in fly.toml or as a secret.
CMD ["python", "-u", "tracker.py", "--serve", "8080"]

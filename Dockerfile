FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN SECRET_KEY=build python manage.py collectstatic --noinput
RUN useradd --create-home app
USER app
CMD ["sh", "-c", "python manage.py migrate || exit 1; if [ \"$RUN_WORKER\" = 1 ]; then python manage.py run_jobs --loop & fi; exec gunicorn config.wsgi --bind 0.0.0.0:${PORT:-8000}"]

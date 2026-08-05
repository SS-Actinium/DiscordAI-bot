FROM python:3.11-slim

WORKDIR /app

# Non-root user (security baseline)
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin botuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY helpers.py main.py ./

ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

USER botuser

CMD ["python", "main.py"]

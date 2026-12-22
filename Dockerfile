FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --system ana
USER ana
EXPOSE 8000
# Un seul processus : le blocage anti-force-brute est tenu en mémoire.
CMD ["sh", "-c", "alembic upgrade head && python -m app.cli ensure-admin && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]

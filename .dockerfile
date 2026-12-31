FROM python:3.12-slim
 
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
 
WORKDIR /app
 
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
 
COPY . .
 
# o servidor não precisa de root
RUN useradd --create-home appuser && chown -R appuser /app
USER appuser
 
# o Render injeta a porta em PORT (o padrão dele é 10000)
EXPOSE 10000
CMD ["sh", "-c", "gunicorn --bind 0.0.0.0:${PORT:-10000} --workers 2 --threads 4 --timeout 60 'app:create_app()'"]
 
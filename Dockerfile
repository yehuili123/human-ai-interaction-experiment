FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home study
COPY app.py system_prompt.txt consent.txt ./
COPY index.html app.js style.css ./
RUN mkdir /app/data && chown -R study:study /app/data
USER study
EXPOSE 8000
CMD ["sh", "-c", "exec python -m uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]

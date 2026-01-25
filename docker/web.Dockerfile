FROM python:3.11-slim

ENV PYTHONPATH=/app
WORKDIR /app

COPY infra/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# (Optional) bake the reranker weights; uncomment to pre-cache
# ARG PRECACHE_MODELS=0
# RUN if [ "$PRECACHE_MODELS" = "1" ]; then \
#       python -c "from sentence_transformers import CrossEncoder; CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2'); print('Reranker cached OK')" ; \
#     fi

COPY . .
EXPOSE 8000

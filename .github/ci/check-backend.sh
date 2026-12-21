#!/usr/bin/env bash
# The app shares only PostgreSQL's loopback interface with Redis.
set -euo pipefail
image=${1:?Supply the local CI image with cached tokenizers}
postgres=pgvector/pgvector:pg16@sha256:7b822b0aac60967beb1ea5e576b8602c94c300a157d187f385ae3e0da199b90a
redis=redis:7-alpine@sha256:858f009f9709ce576febc734aa78b8f6d624b82571f9ddb6bda4377c833b3499
db=''
cache=''
cleanup() {
  if [[ -n $cache ]]; then docker stop --time 2 "$cache" >/dev/null; fi
  if [[ -n $db ]]; then docker stop --time 2 "$db" >/dev/null; fi
}
trap cleanup EXIT

db=$(docker run -d --rm --network none --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_DB=gt_test -e POSTGRES_PASSWORD=ci-only \
  "$postgres" postgres -c listen_addresses=127.0.0.1)
cache=$(docker run -d --rm --network "container:$db" --tmpfs /data \
  "$redis" redis-server --bind 127.0.0.1 --save '' --appendonly no)
for attempt in {1..30}; do
  if docker exec "$db" pg_isready -q -h 127.0.0.1 -U postgres -d gt_test &&
     [[ $(docker exec "$cache" redis-cli ping) == PONG ]]; then
    break
  fi
  if [[ $attempt == 30 ]]; then echo 'Test services did not start.' >&2; exit 1; fi
  sleep 1
done

docker run --rm --pull=never --network "container:$db" --read-only \
  --tmpfs /tmp:mode=1777 --tmpfs /app/static:mode=1777 --tmpfs /app/media:mode=1777 \
  -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/app/.github/ci \
  -e DJANGO_SETTINGS_MODULE=gt_test_settings -e DJANGO_SECRET_KEY=ci-only \
  -e SSO_JWT_KEY=isolated-gt-backend-tests-only-not-a-signing-key -e DARE_INTERNAL_KEY=ci-only \
  -e USE_POSTGRES=True -e DB_USER=postgres -e DB_PASSWORD=ci-only -e DB_NAME=gt_test \
  -e DB_HOST=127.0.0.1 -e DB_PORT=5432 -e REDIS_HOST=127.0.0.1 -e REDIS_PORT=6379 -e REDIS_DB=0 \
  -e EMAIL_BACKEND=django.core.mail.backends.locmem.EmailBackend -e EMAIL_FROM=ci@example.invalid \
  -e EMAIL_HOST=127.0.0.1 -e EMAIL_PORT=5999 -e SYFTBOX_ENABLED=False \
  -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 \
  -e PINECONE_API_KEY=ci-only -e PINECONE_INDEX_NAME=ci-only -e OPENAI_API_KEY=ci-only \
  --entrypoint /bin/sh "$image" -ec '
    python manage.py check
    python manage.py makemigrations --check --dry-run --noinput
    python manage.py migrate --noinput --verbosity 0
    python manage.py migrate --check
    python manage.py test --noinput
  '

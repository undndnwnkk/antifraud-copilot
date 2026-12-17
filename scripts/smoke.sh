#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

ENV_FILE="${ENV_FILE:-.env}"
COMPOSE_FILE="${COMPOSE_FILE:-deploy/compose/docker-compose.yml}"
GO="${GO:-go}"
GATEWAY_PORT="${SMOKE_GATEWAY_PORT:-18080}"
TIMEOUT="${SMOKE_TIMEOUT:-30}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "error: $ENV_FILE not found; create it: cp .env.example $ENV_FILE" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

KAFKA_PORT="${KAFKA_PORT:-9092}"
KEYCLOAK_PORT="${KEYCLOAK_PORT:-8180}"
POSTGRES_USER="${POSTGRES_USER:-antifraud}"
POSTGRES_DB="${POSTGRES_DB:-cases}"
CLICKHOUSE_USER="${CLICKHOUSE_USER:-default}"
: "${CLICKHOUSE_PASSWORD:?set CLICKHOUSE_PASSWORD in $ENV_FILE}"
: "${REDIS_PASSWORD:?set REDIS_PASSWORD in $ENV_FILE}"
: "${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in $ENV_FILE}"
: "${AGENT_CLIENT_SECRET:?set AGENT_CLIENT_SECRET in $ENV_FILE}"
REALM_URL="http://127.0.0.1:$KEYCLOAK_PORT/realms/antifraud"
AGENT_TOKEN=""

RUN_ID="$(date +%s)-$$"
TOPIC="smoke-$RUN_ID"
GROUP="smoke-$RUN_ID"
MESSAGE="smoke-message-$RUN_ID"
REDIS_KEY="smoke:$RUN_ID"
WORK_DIR="$(mktemp -d)"
TOPIC_CREATED=0
GROUP_CREATED=0
REDIS_KEY_SET=0
GATEWAY_PID=""
FAILED=0
COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")
KAFKA_IMAGE="$("${COMPOSE[@]}" config --images kafka)"

if [[ -t 1 ]]; then
  GREEN=$'\e[32m' RED=$'\e[31m' RESET=$'\e[0m'
else
  GREEN="" RED="" RESET=""
fi

kafka_host() {
  local tool="$1"
  shift
  timeout "$TIMEOUT" docker run --rm -i --network host --label "smoke-run=$RUN_ID" "$KAFKA_IMAGE" \
    "/opt/kafka/bin/$tool" --bootstrap-server "localhost:$KAFKA_PORT" "$@"
}

kafka_internal() {
  local tool="$1"
  shift
  timeout "$TIMEOUT" "${COMPOSE[@]}" exec -T kafka \
    "/opt/kafka/bin/$tool" --bootstrap-server "localhost:29092" "$@"
}

redis_cli() {
  timeout "$TIMEOUT" "${COMPOSE[@]}" exec -T \
    -e REDISCLI_AUTH="$REDIS_PASSWORD" redis redis-cli "$@"
}

stop_gateway() {
  if [[ -n "$GATEWAY_PID" ]] && kill -0 "$GATEWAY_PID" 2>/dev/null; then
    kill "$GATEWAY_PID" 2>/dev/null || true
    wait "$GATEWAY_PID" 2>/dev/null || true
  fi
  GATEWAY_PID=""
}

cleanup() {
  stop_gateway
  docker ps -aq --filter "label=smoke-run=$RUN_ID" | xargs -r docker rm -f >/dev/null 2>&1 || true
  if ((GROUP_CREATED)); then
    kafka_internal kafka-consumer-groups.sh --delete --group "$GROUP" >/dev/null 2>&1 || true
  fi
  if ((TOPIC_CREATED)); then
    kafka_internal kafka-topics.sh --delete --if-exists --topic "$TOPIC" >/dev/null 2>&1 || true
  fi
  if ((REDIS_KEY_SET)); then
    redis_cli DEL "$REDIS_KEY" >/dev/null 2>&1 || true
  fi
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

check() {
  local name="$1"
  shift
  local log="$WORK_DIR/check.log"
  if "$@" >"$log" 2>&1; then
    printf '%s✓%s %s\n' "$GREEN" "$RESET" "$name"
  else
    printf '%s✗%s %s\n' "$RED" "$RESET" "$name"
    sed 's/^/    /' "$log" | tail -n 15
    FAILED=1
  fi
}

check_kafka() {
  local got
  kafka_host kafka-topics.sh --create --topic "$TOPIC" --partitions 1 --replication-factor 1 || return 1
  TOPIC_CREATED=1
  printf '%s\n' "$MESSAGE" | kafka_host kafka-console-producer.sh --topic "$TOPIC" || return 1
  GROUP_CREATED=1
  got="$(kafka_host kafka-console-consumer.sh --topic "$TOPIC" --group "$GROUP" --from-beginning \
    --max-messages 1 --timeout-ms 15000)" || return 1
  if [[ "$got" != "$MESSAGE" ]]; then
    echo "consumed '$got', expected '$MESSAGE'"
    return 1
  fi
  kafka_host kafka-consumer-groups.sh --delete --group "$GROUP" || return 1
  GROUP_CREATED=0
  kafka_host kafka-topics.sh --delete --topic "$TOPIC" || return 1
  TOPIC_CREATED=0
}

check_clickhouse() {
  local got
  got="$(timeout "$TIMEOUT" "${COMPOSE[@]}" exec -T clickhouse \
    clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --query 'SELECT 1')" || return 1
  [[ "$got" == "1" ]] || { echo "got '$got', expected '1'"; return 1; }
}

check_redis() {
  local got ttl
  got="$(redis_cli SET "$REDIS_KEY" "$MESSAGE" EX 60)" || return 1
  [[ "$got" == "OK" ]] || { echo "SET returned '$got'"; return 1; }
  REDIS_KEY_SET=1
  got="$(redis_cli GET "$REDIS_KEY")" || return 1
  [[ "$got" == "$MESSAGE" ]] || { echo "GET returned '$got', expected '$MESSAGE'"; return 1; }
  ttl="$(redis_cli TTL "$REDIS_KEY")" || return 1
  ((ttl > 0)) || { echo "TTL is '$ttl', expected > 0"; return 1; }
  redis_cli DEL "$REDIS_KEY" >/dev/null || return 1
  REDIS_KEY_SET=0
}

check_postgres() {
  local got
  got="$(timeout "$TIMEOUT" "${COMPOSE[@]}" exec -T \
    -e PGPASSWORD="$POSTGRES_PASSWORD" postgres \
    psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -XAtc 'SELECT 1')" || return 1
  [[ "$got" == "1" ]] || { echo "got '$got', expected '1'"; return 1; }
}

check_keycloak() {
  local code body
  code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time "$TIMEOUT" \
    "$REALM_URL/.well-known/openid-configuration")" || return 1
  [[ "$code" == "200" ]] || { echo "realm antifraud: HTTP $code, expected 200"; return 1; }
  body="$(printf '%s' "$AGENT_CLIENT_SECRET" | curl -sS --max-time "$TIMEOUT" -d grant_type=client_credentials \
    -d client_id=antifraud-agent --data-urlencode "client_secret@-" "$REALM_URL/protocol/openid-connect/token")" || return 1
  AGENT_TOKEN="$(sed -n 's/.*"access_token":"\([^"]*\)".*/\1/p' <<<"$body")"
  [[ -n "$AGENT_TOKEN" ]] || { echo "no token for antifraud-agent: ${body:0:200}"; return 1; }
}

check_gateway() {
  local url="http://127.0.0.1:$GATEWAY_PORT/healthz" code="" i
  "$GO" build -o "$WORK_DIR/gateway" ./cmd/gateway || return 1
  PORT="$GATEWAY_PORT" "$WORK_DIR/gateway" >"$WORK_DIR/gateway.log" 2>&1 &
  GATEWAY_PID=$!
  for ((i = 0; i < TIMEOUT * 5; i++)); do
    if ! kill -0 "$GATEWAY_PID" 2>/dev/null; then
      echo "gateway exited early:"
      cat "$WORK_DIR/gateway.log"
      return 1
    fi
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 1 "$url")" || true
    [[ "$code" == "200" ]] && break
    sleep 0.2
  done
  [[ "$code" == "200" ]] || { stop_gateway; echo "GET $url: HTTP ${code:-none}, expected 200"; return 1; }
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://127.0.0.1:$GATEWAY_PORT/api/cases")" || true
  [[ "$code" == "401" ]] || { stop_gateway; echo "GET /api/cases without a token: HTTP $code, expected 401"; return 1; }
  if [[ -n "$AGENT_TOKEN" ]]; then
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 -H "Authorization: Bearer $AGENT_TOKEN" \
      "http://127.0.0.1:$GATEWAY_PORT/api/cases")" || true
    [[ "$code" == "403" ]] || { stop_gateway; echo "GET /api/cases as the agent: HTTP $code, expected 403"; return 1; }
  fi
  stop_gateway
}

check "Kafka" check_kafka
check "ClickHouse" check_clickhouse
check "Redis" check_redis
check "Postgres" check_postgres
check "Keycloak realm antifraud" check_keycloak
check "Go gateway (JWT)" check_gateway

if ((FAILED)); then
  echo "smoke: FAILED"
  exit 1
fi
echo "smoke: OK"

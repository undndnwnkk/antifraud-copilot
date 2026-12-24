#!/usr/bin/env bash
# shellcheck disable=SC2329
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
HELM="${HELM:-helm}"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
FAILED=0

check() {
  local name="$1"
  shift
  if "$@" >"$WORK_DIR/out" 2>&1; then
    echo "ok    $name"
  else
    echo "FAIL  $name"
    sed 's/^/      /' "$WORK_DIR/out"
    FAILED=1
  fi
}

stub() {
  printf '#!/usr/bin/env bash\necho "$*" >>"%s/calls"\n%s\n' "$WORK_DIR" "$2" >"$WORK_DIR/$1"
  chmod +x "$WORK_DIR/$1"
  : >"$WORK_DIR/calls"
}

touch "$WORK_DIR/env"

load_images() {
  make --no-print-directory kind-load KIND="$WORK_DIR/kind"
}

create_topics() {
  make --no-print-directory topics ENV_FILE="$WORK_DIR/env" COMPOSE="$WORK_DIR/compose"
}

fails() {
  ! "$@"
}

stub kind '[[ "$*" != *gateway* ]]'
check "kind-load fails when one image does not load" fails load_images
stub kind 'true'
check "kind-load loads every image" load_images
check "kind-load called kind six times" test "$(wc -l <"$WORK_DIR/calls")" -eq 6

stub compose '[[ "$*" != *"--topic payments.dlq "* ]]'
check "topics fails when one topic is not created" fails create_topics
stub compose 'true'
check "topics creates every topic" create_topics
check "topics called compose five times" test "$(wc -l <"$WORK_DIR/calls")" -eq 5

steps_run_in_order() {
  make --no-print-directory -n -j8 kind-deploy MAKE="$WORK_DIR/make" >/dev/null
  diff <(printf '%s\n' images kind-up kind-load k8s-secrets helm-deploy) <(awk '{ print $NF }' "$WORK_DIR/calls")
}
stub make 'true'
check "kind-deploy runs its steps in order under make -j" steps_run_in_order

worker_outlives_an_investigation() {
  local manifest grace
  manifest="$("$HELM" template antifraud deploy/helm/antifraud --set services.agent.env.AGENT_MAX_SECONDS=700 \
    --show-only templates/deployments.yaml)"
  grace="$(awk '/^  name: / { name = $2 } /terminationGracePeriodSeconds/ && name ~ /agent/ { print $2 }' <<<"$manifest")"
  echo "grace period of the agent: ${grace:-none}"
  [[ "$grace" -gt 700 ]]
}
check "the worker gets time to finish an investigation on shutdown" worker_outlives_an_investigation

exit "$FAILED"

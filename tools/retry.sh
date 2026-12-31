# Shell helpers for the workflow steps: source this file.

# retry <command> [args...]
# Run a command that uses the network. If it fails, wait and run it again, up to four tries.
retry() {
  local delay
  for delay in 5 15 30; do
    "$@" && return
    echo "::warning::'$1 ${2:-}' failed, trying again in ${delay}s" >&2
    sleep "$delay"
  done
  "$@"
}

# clone <git clone args...> <folder>
# git clone into an emptied folder, so a clone that stopped part-way can be tried again.
clone() {
  rm -rf "${!#}"
  git clone -q "$@"
}

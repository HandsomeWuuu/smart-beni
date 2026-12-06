#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
if ! command -v codex >/dev/null; then
  beni_node_directories=("$HOME"/.nvm/versions/node/*/bin(N))
  for beni_node_bin in "${(@Oa)beni_node_directories}"; do
    if [[ -x "$beni_node_bin/codex" ]]; then
      export PATH="$beni_node_bin:$PATH"
      break
    fi
  done
fi
if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8766/api/status 2>/dev/null | /usr/bin/grep -q '"app": "beni-navigation"'; then
  exec open http://127.0.0.1:8766/
fi
exec uv run --no-project --python 3.13 --with-requirements requirements.txt python server.py --open

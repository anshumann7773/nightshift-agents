#!/bin/bash
# Sets up everything on a Colab machine with a GPU: Postgres, Redis, llama.cpp and an open model.
# Usage: bash tools/colab.sh [model file on Hugging Face]
set -e
MODEL=${1:-unsloth/Qwen3.5-9B-GGUF/Qwen3.5-9B-UD-Q4_K_XL.gguf}
HERE=$(cd "$(dirname "$0")/.." && pwd)
WORK=${WORK:-/content/work}
mkdir -p "$WORK"

apt-get -qq update > /dev/null
apt-get -qq install -y postgresql redis-server > /dev/null 2>&1
service redis-server start
CONF=$(ls -d /etc/postgresql/*/main)
sed -i 's/^port = .*/port = 5433/; s/^max_connections = .*/max_connections = 300/; s/^#fsync = on/fsync = off/' "$CONF/postgresql.conf"
echo "host all all 127.0.0.1/32 trust" > "$CONF/pg_hba.conf"
echo "host all all ::1/128 trust" >> "$CONF/pg_hba.conf"
echo "local all all trust" >> "$CONF/pg_hba.conf"
service postgresql restart

pip install -q uv
uv venv -q --clear "$WORK/venv"
uv pip install -q --python "$WORK/venv/bin/python" -r "$HERE/requirements.txt"

curl -s https://conda.anaconda.org/conda-forge/linux-64/micromamba-2.10.0-1.tar.bz2 | tar xj -C "$WORK" bin/micromamba
export MAMBA_ROOT_PREFIX="$WORK/mamba" CONDA_OVERRIDE_CUDA=12.9
"$WORK/bin/micromamba" create -y -q -n llama -c conda-forge --override-channels 'llama.cpp=13636=cuda129*' > "$WORK/mamba.log" 2>&1
[ -f "$WORK/$(basename "$MODEL")" ] || curl -sL -o "$WORK/$(basename "$MODEL")" \
    "https://huggingface.co/$(dirname "$MODEL")/resolve/main/$(basename "$MODEL")"

# not port 8080, Colab uses that itself
nohup "$WORK/mamba/envs/llama/bin/llama-server" -m "$WORK/$(basename "$MODEL")" --port 8090 --jinja \
    -ngl 99 -fa on -c 163840 -np 5 --reasoning-budget 0 > "$WORK/llama.log" 2>&1 &
for _ in $(seq 120); do curl -sf localhost:8090/health > /dev/null && break; sleep 1; done
curl -s localhost:8090/health
echo " ready. Use NIGHTSHIFT_LEAD_MODEL=local:$(basename "$MODEL" .gguf)@http://localhost:8090/v1"

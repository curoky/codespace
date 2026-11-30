#!/usr/bin/env bash

set -euo pipefail

env_file=""
lock_file=""
conda_root="$HOME/.local/opt/conda"
add_tf_env=false
cuda_version=""
cudnn_version=""
delete_before_create=false
clean_cache=false

if ! options=$(getopt -o c:de:t:v:xn: \
  --long conda_root:,delete_before_create,env_file:,add_tf_env,cuda_version:,clean_cache,cudnn_version: \
  -- "$@"); then
  echo "usage: install-conda-environment [-c conda-root] -e env.yaml [-dtx] [-v cuda-version] [-n cudnn-version]" >&2
  exit 2
fi

eval set -- "$options"

while true; do
  case "$1" in
    -c | --conda_root)
      conda_root="$2"
      shift 2
      ;;
    -e | --env_file)
      env_file="$2"
      lock_file="${env_file%.yaml}-lock.yaml"
      shift 2
      ;;
    -d | --delete_before_create)
      delete_before_create=true
      shift
      ;;
    -t | --add_tf_env)
      add_tf_env=true
      shift
      ;;
    -x | --clean_cache)
      clean_cache=true
      shift
      ;;
    -v | --cuda_version)
      cuda_version="$2"
      shift 2
      ;;
    -n | --cudnn_version)
      cudnn_version="$2"
      shift 2
      ;;
    --)
      shift
      break
      ;;
    *)
      echo "Invalid option: $1" 1>&2
      exit 1
      ;;
  esac
done

if [[ -z $env_file ]]; then
  echo "an environment file is required" >&2
  exit 2
fi

echo "conda_root: $conda_root"
echo "env_file: $env_file"
echo "add_tf_env: $add_tf_env"
echo "cuda_version: $cuda_version"
echo "cudnn_version: $cudnn_version"
echo "lock_file: $lock_file"
echo "clean_cache: $clean_cache"

env_name=$(yq -er '.name' "$env_file")
python_version=$(yq -er '.dependencies[] | select(tag == "!!str") | select(test("^python=")) | sub("^python=", "")' "$env_file")
python_short_version=$(printf '%s' "$python_version" | cut -d '.' -f1,2)

echo "create $env_name($env_file) on $conda_root with python_version=$python_version, python_short_version=$python_short_version"

export CONDA_ROOT="$conda_root"
export PATH="$CONDA_ROOT/bin:$PATH"
export PIP_CACHE_DIR=/tmp/pip-cache
export PKG_CONFIG_PATH="$CONDA_ROOT/envs/$env_name/lib/pkgconfig"
export CFLAGS="-I$CONDA_ROOT/envs/$env_name/include"
export LDFLAGS="-I$CONDA_ROOT/envs/$env_name/lib"

if [[ $delete_before_create == "true" ]]; then
  conda env remove -n "$env_name" -y || echo "environment does not exist"
fi
conda create -n "$env_name" "python=$python_version" -y --no-default-packages
rm -rf "$CONDA_ROOT/envs/$env_name/compiler_compat/"
conda env update -f "$env_file"

if [[ $add_tf_env == "true" ]]; then
  cuda_short_version=${cuda_version%%.*}
  echo "add tf env with cuda_version=${cuda_version}, cudnn_version=${cudnn_version}, cuda_short_version=${cuda_short_version}"
  mkdir -p "$CONDA_ROOT/envs/$env_name/etc/conda/activate.d"
  target_env_file="$CONDA_ROOT/envs/$env_name/etc/conda/activate.d/env_vars.sh"
  {
    echo
    echo "export LD_LIBRARY_PATH=/opt/nvidia/cuda-${cuda_version}/lib64:/opt/nvidia/cuda-${cuda_version}/extras/CUPTI/lib64/:\$LD_LIBRARY_PATH"
    echo "export LD_LIBRARY_PATH=/opt/nvidia/cudnn${cudnn_version}-cu${cuda_short_version}/lib64:/opt/nvidia/cudnn${cudnn_version}-cu${cuda_short_version}/lib:\$LD_LIBRARY_PATH"
    echo "export CUDNN_INSTALL_PATH=/opt/nvidia/cudnn${cudnn_version}-cu${cuda_short_version}"
  } >"$target_env_file"
fi

conda env export -n "$env_name" >"$lock_file" || echo "conda failed to export lock file"

if [[ $clean_cache == "true" ]]; then
  conda clean -y -a
  rm -rf /tmp/pip-cache
fi

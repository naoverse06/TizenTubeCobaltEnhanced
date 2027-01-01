#!/usr/bin/env bash
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# Only for fresh GitHub-hosted Linux VMs. Do not use a release worker.
set -euo pipefail

cpu=${1:?expected arm or arm64}
part=${2:?expected a partition number or link}
[[ "$cpu" == arm || "$cpu" == arm64 ]]
[[ "$part" == link || "$part" =~ ^[0-5]$ ]]
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]]
[[ "$PWD" == "$GITHUB_WORKSPACE" && "$RUNNER_OS" == Linux && -d cobalt/src/.git ]]

# Cobalt brings its own Android SDK and clang. Reclaim space on this disposable VM.
sudo rm -rf -- /usr/local/lib/android /usr/share/dotnet /usr/local/.ghcup /opt/ghc \
  /usr/share/swift /opt/hostedtoolcache/CodeQL
sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends ccache libc6-i386 lib32gcc-s1 lib32stdc++6 gperf
df -h .

export DEPOT_TOOLS_UPDATE=0 DEPOT_TOOLS_METRICS=0 DEPOT_TOOLS_COLLECT_METRICS=0
export GIT_TERMINAL_PROMPT=0
export CCACHE_DIR="$PWD/compiler-cache" CCACHE_MAXSIZE=6G
export PATH="$PWD/cobalt/depot_tools:$PATH"
cd cobalt
git init -q depot_tools
git -C depot_tools fetch --depth=1 https://chromium.googlesource.com/chromium/tools/depot_tools.git \
  4a978d8f1f3567d5bd729aec018bfc345a14e1cd
git -C depot_tools checkout -q --detach FETCH_HEAD
# shellcheck disable=SC1091
source depot_tools/bootstrap_python3
bootstrap_python3
cat > .gclient <<'EOF'
solutions = [{
    "name": "src",
    "url": "https://github.com/naoverse06/TizenTubeCobaltEnhanced.git",
    "managed": False,
    "deps_file": "DEPS",
    "custom_vars": {"checkout_configuration": "small"},
    "custom_deps": {},
}]
target_os = ["android"]
EOF
rev=$(git -C src rev-parse HEAD)
gclient sync -j 5 --no-history --shallow --nohooks
gclient runhooks
cd src
[[ $(git rev-parse HEAD) == "$rev" ]]
# Hash the compiler once. VMs unpack the same clang with different mtimes.
clang_hash=$(sha256sum third_party/llvm-build/Release+Asserts/bin/clang)
export CCACHE_COMPILERCHECK="string:${clang_hash%% *}"
export JAVA_HOME="$PWD/third_party/jdk/current"
export PATH="$JAVA_HOME/bin:$PATH"

# The base never leaves the build cache. Only the final job supplies PR assets.
mkdir -p cobalt/android/tce-assets "$GITHUB_WORKSPACE/.android"
touch cobalt/android/tce-assets/{userScript.js,manifest.json,LICENSE.txt}
keytool -genkeypair -keystore "$GITHUB_WORKSPACE/.android/debug.keystore" \
  -alias androiddebugkey -storepass android -keypass android -keyalg RSA \
  -keysize 2048 -validity 365 -dname "CN=Android Debug,O=Android,C=US"

out="out/android-${cpu}_devel"
target=cobalt/android:tce_alpha_apk
gn gen "$out" --threads=4 --args="
  build_type = \"devel\"
  is_debug = false
  symbol_level = 0
  use_siso = false
  use_remoteexec = false
  concurrent_links = 1
  android_static_analysis = \"off\"
  cc_wrapper = \"ccache\"
  import(\"//cobalt/build/configs/android-$cpu/args.gn\")"

if [[ "$part" == link ]]; then
  autoninja -C "$out" -j 4 "$target"
  mkdir -p "$GITHUB_WORKSPACE/base"
  cp "$out/apks/TceAlpha.apk" "$GITHUB_WORKSPACE/base/$cpu.apk"
else
  # Use the complete target's dry run. Sorting prevents Ninja's traversal order
  # from assigning the same object to two parts or skipping a translation unit.
  NINJA_STATUS='STEP ' ninja -C "$out" -n "$target" |
    awk '$1 == "STEP" && ($2 == "CC" || $2 == "CXX") && $3 ~ /^obj\/.*\.o$/ { print $3 }' |
    LC_ALL=C sort -u | awk -v part="$part" '(NR - 1) % 6 == part' > "$RUNNER_TEMP/objects"
  test -s "$RUNNER_TEMP/objects"
  mapfile -t objects < "$RUNNER_TEMP/objects"
  echo "Compiling ${#objects[@]} Android objects plus their dependencies"
  autoninja -C "$out" -j 4 "${objects[@]}"
fi
ccache --show-stats

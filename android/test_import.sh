#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
compiler=(javac --release 11)
if ! command -v javac >/dev/null; then
    compiler=(java -m jdk.compiler/com.sun.tools.javac.Main -source 11 -target 11 -Xlint:-options)
fi
"${compiler[@]}" -encoding UTF-8 -d "$tmp" \
    java/io/github/dannnn6/proxyterm/{SubscriptionParser,Journal,RouteStats,Controller,CoreConfig}.java \
    tests/{SubscriptionParser,Journal,RouteStats,Controller,CoreConfig}Test.java
for name in SubscriptionParser Journal RouteStats CoreConfig; do
    java -cp "$tmp" "io.github.dannnn6.proxyterm.${name}Test"
done
if [[ -n ${1:-} ]]; then
    java -cp "$tmp" io.github.dannnn6.proxyterm.CoreConfigTest "$1" "$tmp"
    java -cp "$tmp" io.github.dannnn6.proxyterm.ControllerTest "$1" "$tmp"
fi

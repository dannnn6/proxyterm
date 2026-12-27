#!/usr/bin/env bash
# Build with the standard Android SDK, without a remote Gradle plugin or Maven dependencies.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
version=0.7.7
core=1.19.34
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
: "${sdk:?Set ANDROID_HOME to the Android SDK root}"
bt="$sdk/build-tools/35.0.0"
platform="$sdk/platforms/android-35/android.jar"
cc="$sdk/ndk/27.2.12479018/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
[[ -f "$platform" && -x "$bt/d8" && -x "$cc" ]] || {
    echo 'Required SDK packages: platforms;android-35 build-tools;35.0.0 ndk;27.2.12479018' >&2
    exit 1
}
for command in git go tar java javac jar keytool zip sha256sum gzip; do
    command -v "$command" >/dev/null || { echo "Missing: $command" >&2; exit 1; }
done
mkdir -p dist
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp"/{classes,dex,gen,lib/arm64-v8a,assets}
# The stock Android CLI tries to read /data/system/packages.xml on TUN startup.
# Android VpnService already selected the apps for our externally supplied fd.
upstream=0455d0d28c4526937380505153e65a843d8612e8
sources="$tmp/mihomo-$core"
git clone --branch "v$core" --depth 1 --single-branch https://github.com/MetaCubeX/mihomo.git "$sources"
(
    cd "$sources"
    [[ $(git rev-parse HEAD) == "$upstream" ]] || { echo "Unexpected upstream commit" >&2; exit 1; }
    cp LICENSE "$tmp/assets/MIHOMO-LICENSE.txt"
    git apply "$OLDPWD/vpn-fd.patch"
    cp "$OLDPWD/native/proxyterm.go" hub/route/proxyterm.go
    cp "$OLDPWD/native/proxyterm_dns.go" "$OLDPWD/native/proxyterm_dns_test.go" hub/executor/
    go test -mod=readonly -tags with_gvisor -v hub/executor/proxyterm_dns{,_test}.go
    CGO_ENABLED=0 go build -mod=readonly -tags with_gvisor -trimpath -buildvcs=false -o "$tmp/mihomo" .
    bash "$OLDPWD/test_import.sh" "$tmp/mihomo"
    # Android DNS uses bionic getaddrinfo. Use the same NDK and page alignment as the launcher.
    CC="$cc" CGO_ENABLED=1 GOOS=android GOARCH=arm64 go build -mod=readonly -tags with_gvisor \
        -trimpath -buildvcs=false -ldflags "-s -w -extldflags=-Wl,-z,max-page-size=16384 -X github.com/metacubex/mihomo/constant.Version=v$core-proxyterm" \
        -o "$tmp/lib/arm64-v8a/libmihomo.so" .
    # Fail the build if a change silently drops the platform resolver.
    "${cc%/*}/llvm-readelf" --dyn-syms --wide "$tmp/lib/arm64-v8a/libmihomo.so" > "$tmp/core-symbols"
    grep -E '[[:space:]]UND[[:space:]]+getaddrinfo(@|[[:space:]]|$)' "$tmp/core-symbols"
)
cp vpn-fd.patch "$sources/PROXYTERM.patch"
tar -C "$tmp" --exclude=.git -czf "$tmp/source.tar.gz" "mihomo-$core"
cp THIRD_PARTY.md "$tmp/assets/"
"$cc" -std=c17 -O2 -Wall -Wextra -Werror -fPIE -pie -Wl,-z,max-page-size=16384 \
    -o "$tmp/lib/arm64-v8a/liblaunch.so" native/launch.c
chmod 0755 "$tmp"/lib/arm64-v8a/*.so
namespace=io.github.dannnn6.proxyterm
package=$namespace
if [[ -n "${ANDROID_KEYSTORE_BASE64:-}${ANDROID_KEYSTORE_PASSWORD:-}${ANDROID_KEY_ALIAS:-}${ANDROID_KEY_PASSWORD:-}" ]]; then
    : "${ANDROID_KEYSTORE_BASE64:?Missing signing keystore}" "${ANDROID_KEYSTORE_PASSWORD:?Missing store password}"
    : "${ANDROID_KEY_ALIAS:?Missing key alias}" "${ANDROID_KEY_PASSWORD:?Missing key password}"
    printf '%s' "$ANDROID_KEYSTORE_BASE64" | base64 --decode > "$tmp/signing.keystore"
    unset ANDROID_KEYSTORE_BASE64
else
    echo 'Preview build. A temporary signing key prevents in-place upgrades to later builds.' >&2
    package="$package.preview"
    export ANDROID_KEYSTORE_PASSWORD="$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
    export ANDROID_KEY_PASSWORD="$ANDROID_KEYSTORE_PASSWORD"
    export ANDROID_KEY_ALIAS=preview
    keytool -genkeypair -alias preview -keystore "$tmp/signing.keystore" \
        -storepass:env ANDROID_KEYSTORE_PASSWORD -keypass:env ANDROID_KEY_PASSWORD \
        -dname 'CN=ProxyTerm Preview' -keyalg RSA -keysize 3072 -validity 3650 -noprompt
fi
"$bt/aapt2" compile --dir res -o "$tmp/res.zip"
"$bt/aapt2" link -I "$platform" -o "$tmp/base.apk" --manifest AndroidManifest.xml \
    --java "$tmp/gen" --custom-package "$namespace" --rename-manifest-package "$package" \
    -A "$tmp/assets" "$tmp/res.zip"
javac --release 11 -encoding UTF-8 -classpath "$platform" -d "$tmp/classes" \
    "$tmp/gen/io/github/dannnn6/proxyterm/R.java" java/io/github/dannnn6/proxyterm/*.java
jar cf "$tmp/classes.jar" -C "$tmp/classes" .
"$bt/d8" --min-api 28 --release --lib "$platform" --output "$tmp/dex" "$tmp/classes.jar"
(
    cd "$tmp"
    cp dex/classes.dex .
    zip -q base.apk classes.dex lib/arm64-v8a/*.so
)
"$bt/zipalign" -f -P 16 4 "$tmp/base.apk" "$tmp/aligned.apk"
out="dist/ProxyTerm-$version-android-arm64.apk"
"$bt/apksigner" sign --ks "$tmp/signing.keystore" --ks-key-alias "$ANDROID_KEY_ALIAS" \
    --ks-pass env:ANDROID_KEYSTORE_PASSWORD --key-pass env:ANDROID_KEY_PASSWORD \
    --v4-signing-enabled false --out "$tmp/signed.apk" "$tmp/aligned.apk"
"$bt/apksigner" verify --verbose --print-certs "$tmp/signed.apk"
"$bt/zipalign" -c -P 16 4 "$tmp/signed.apk"
install -m 0644 "$tmp/source.tar.gz" "dist/mihomo-$core-source.tar.gz"
install -m 0644 "$tmp/signed.apk" "$out"
sha256sum "$out"

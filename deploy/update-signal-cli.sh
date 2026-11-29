#!/bin/sh
# Install or update signal-cli on the Pi, with the ARM native library added.
#   deploy/update-signal-cli.sh            the latest release
#   deploy/update-signal-cli.sh 0.14.10    a given version
# Run every month or two: signal-cli releases older than three months may
# stop working with Signal's servers. Safe to run again.

set -eu

VERSION="${1:-$(curl -Ls -o /dev/null -w '%{url_effective}' https://github.com/AsamK/signal-cli/releases/latest | sed -e 's/^.*\/v//')}"
case "$VERSION" in
    ''|*[!0-9.]*) echo "could not tell the signal-cli version (got: $VERSION)"; exit 1 ;;
esac
# signal-cli 0.14 and later need Java 25. Raspberry Pi OS may not carry it;
# Eclipse Temurin (Adoptium) does, for the Pi's ARM processor.
JAVA_NEEDED=25
java_major() { java -version 2>&1 | sed -n 's/.*version "\([0-9]*\).*/\1/p' | head -1; }
if [ "$(java_major || echo 0)" -lt "$JAVA_NEEDED" ] 2>/dev/null || ! command -v java >/dev/null; then
    echo "installing Java $JAVA_NEEDED"
    sudo apt-get update -q
    if apt-cache show "openjdk-$JAVA_NEEDED-jre-headless" >/dev/null 2>&1; then
        sudo apt-get install -y "openjdk-$JAVA_NEEDED-jre-headless"
    else
        sudo apt-get install -y wget gpg
        wget -qO - https://packages.adoptium.net/artifactory/api/gpg/key/public | gpg --dearmor | sudo tee /etc/apt/trusted.gpg.d/adoptium.gpg >/dev/null
        echo "deb https://packages.adoptium.net/artifactory/deb $(. /etc/os-release && echo "$VERSION_CODENAME") main" | sudo tee /etc/apt/sources.list.d/adoptium.list >/dev/null
        sudo apt-get update -q
        sudo apt-get install -y "temurin-$JAVA_NEEDED-jre" || sudo apt-get install -y "temurin-$JAVA_NEEDED-jdk"
    fi
    # More than one Java: point the default at the new one.
    NEW_JAVA="$(ls -d /usr/lib/jvm/*"$JAVA_NEEDED"*/bin/java 2>/dev/null | head -1)"
    [ -n "$NEW_JAVA" ] && sudo update-alternatives --set java "$NEW_JAVA" 2>/dev/null || true
fi
echo "Java: $(java -version 2>&1 | head -1)"

DEST="/opt/signal-cli-$VERSION"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cd "$WORK"

if [ ! -d "$DEST" ]; then
    echo "downloading signal-cli $VERSION"
    curl -fsSL -O "https://github.com/AsamK/signal-cli/releases/download/v$VERSION/signal-cli-$VERSION.tar.gz"
    sudo tar xf "signal-cli-$VERSION.tar.gz" -C /opt
fi

# The release bundles the native library for PCs (amd64) only. Add the ARM
# build of the same libsignal version, under the name signal-cli looks for.
set -- "$DEST"/lib/libsignal-client-*.jar
[ "$#" -eq 1 ] && [ -f "$1" ] || { echo "expected one libsignal-client jar in $DEST/lib"; exit 1; }
JAR="$1"
LIB="$(basename "$JAR" .jar | sed 's/^libsignal-client-//')"
if python3 -m zipfile -l "$JAR" | grep -q 'libsignal_jni_aarch64\.so'; then
    echo "ARM library for libsignal $LIB already in place"
else
    NAME="libsignal_jni.so-v$LIB-aarch64-unknown-linux-gnu.tar.gz"
    echo "adding the ARM library for libsignal $LIB"
    curl -fsSL -O "https://github.com/exquo/signal-libs-build/releases/download/libsignal_v$LIB/$NAME"
    tar -xzf "$NAME"
    sudo python3 -c "import sys, zipfile; z = zipfile.ZipFile(sys.argv[1], 'a'); z.write('libsignal_jni.so', 'libsignal_jni_aarch64.so'); z.close()" "$JAR"
fi

sudo ln -sf "$DEST/bin/signal-cli" /usr/local/bin/signal-cli
signal-cli --version

if systemctl is-active --quiet munshi-signal; then
    sudo systemctl restart munshi-signal
    echo "restarted munshi-signal"
fi
